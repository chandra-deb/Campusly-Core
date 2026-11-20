"""Regression cases for the pre-release correctness review."""
from datetime import datetime,timedelta,timezone
from uuid import uuid4
import pytest
from pydantic import ValidationError as SchemaError
from redis.exceptions import ConnectionError as RedisConnectionError
from sqlmodel import select
from app.core.security import create_access_token
from app.core.config import settings
from app.exceptions import ValidationError,NotFoundError,ConflictError,RateLimitError,ServiceUnavailableError
from app.models import Activity,ActivityRegistration,User
from app.models.enums import ActivityStatus, ActivityType, RegistrationStatus
from app.models.team_registration import ActivityTeam,ActivityTeamMembership,TeamRegistrationEvent,TeamRegistrationRequest
from app.schemas.team_registration import AdminRemove,TeamVersion,TeamScheduleCorrection,TeamAddMembers
from app.services.team_registration_service import TeamRegistrationService as Service,ensure_team_registration_current
from app.services.team_activity_commands import TeamActivityCommandService
from app.services.member_invite_service import MemberInviteService
from app.services.registration_policy import withdrawal_deadline
from app.services.team_search_rate_limit import limit_candidate_search
from tests.test_teams.test_team_registration import create,mutate
from tests.test_teams.test_schedule_and_release import seed_session


def auth(user):
    return {'Authorization':'Bearer '+create_access_token({'sub':user.id})}


async def test_team_member_invite_paths_reject_without_writes(db_session,team_activity,roster):
    before=team_activity.model_dump()
    calls=[MemberInviteService.generate_invite_token(db_session,team_activity),
           MemberInviteService.get_invite_info(db_session,team_activity),
           MemberInviteService.revoke_invite(db_session,team_activity),
           MemberInviteService.validate_invite_for_registration(db_session,team_activity,roster[0].id,'forged')]
    for call in calls:
        with pytest.raises(ValidationError) as caught: await call
        assert caught.value.details['code']=='TEAM_REGISTRATION_REQUIRED'
    assert team_activity.model_dump()==before


async def test_individual_member_invite_still_generates(db_session,published_activity):
    result=await MemberInviteService.generate_invite_token(db_session,published_activity)
    assert result.invite_token==published_activity.member_invite_token


async def test_pre_cutoff_explicit_cancel_ends_team_and_promotes_fifo(db_session,team_activity,roster,admin_user):
    confirmed=await create(db_session,team_activity,roster[:2])
    waiting=await create(db_session,team_activity,roster[2:4])
    response=await mutate(db_session,team_activity,admin_user,confirmed,'admin',AdminRemove(action='remove_member',
        student_id=roster[1].id,expected_version=confirmed.version,reason='Cancel if incomplete',cancel_if_under_minimum=True))
    assert response.status=='CANCELLED' and response.grace_expires_at is None
    assert (await db_session.get(ActivityTeam,waiting.team_id)).status=='CONFIRMED'
    event=(await db_session.exec(select(TeamRegistrationEvent).where(TeamRegistrationEvent.team_id==confirmed.team_id,
        TeamRegistrationEvent.event_type=='ADMIN_REMOVE_MEMBER'))).one()
    assert event.after_state['status']=='CANCELLED' and event.is_administrative_override


async def test_pre_cutoff_retention_waiver_rejected_atomically(db_session,team_activity,roster,admin_user):
    team=await create(db_session,team_activity,roster[:2])
    with pytest.raises(ValidationError) as caught:
        await mutate(db_session,team_activity,admin_user,team,'admin',AdminRemove(action='remove_member',student_id=roster[1].id,
            expected_version=team.version,reason='Waive before cutoff',retain_confirmed_under_minimum=True))
    assert caught.value.details['code']=='TEAM_MINIMUM_WAIVER_NOT_AVAILABLE'
    current=(await Service(db_session,roster[0].user).me(team_activity.id)).team
    assert current.version==team.version and current.member_count==2
    assert len((await db_session.exec(select(TeamRegistrationRequest))).all())==1


async def test_recovered_grace_promotion_uses_logical_release_time(db_session,team_activity,roster):
    now=datetime.now(timezone.utc)
    early=now-timedelta(minutes=50)
    confirmed=await create(db_session,team_activity,roster[:2],clock=lambda:early)
    waiting=await create(db_session,team_activity,roster[2:4],clock=lambda:early)
    grace=await mutate(db_session,team_activity,roster[0].user,confirmed,'remove',TeamVersion(expected_version=confirmed.version),
        target=roster[1].id,clock=lambda:early+timedelta(minutes=5))
    await ensure_team_registration_current(db_session,team_activity.id,clock=lambda:now)
    event=(await db_session.exec(select(TeamRegistrationEvent).where(TeamRegistrationEvent.team_id==waiting.team_id,
        TeamRegistrationEvent.event_type=='PROMOTED'))).one()
    assert event.effective_at==grace.grace_expires_at and event.recorded_at==now
    promoted=await db_session.get(ActivityTeam,waiting.team_id)
    assert promoted.confirmed_at==grace.grace_expires_at
    regs=(await db_session.exec(select(ActivityRegistration).where(ActivityRegistration.team_id==waiting.team_id))).all()
    assert all(r.registered_at==grace.grace_expires_at for r in regs)


async def test_publish_and_startup_both_schedule_team_block_count(db_session,team_activity,fake_redis,monkeypatch):
    from app.services.activity_service import ActivityService
    from app.services import activity_service,scheduler_service
    from app.services.block_service import BlockService
    await seed_session(db_session,team_activity)
    team_activity.status='DRAFT'
    db_session.add(team_activity)
    await db_session.commit()
    calls=[]
    monkeypatch.setattr(activity_service,'schedule_block_consumption',lambda *args,**kwargs:calls.append('publish'))
    await ActivityService.publish_activity(db_session,fake_redis,team_activity.id)
    assert calls==['publish']
    monkeypatch.setattr(scheduler_service,'schedule_block_consumption',lambda *args,**kwargs:calls.append('startup'))
    monkeypatch.setattr(scheduler_service,'schedule_block_sweeper',lambda:None)
    async def no_sweep():return 0
    monkeypatch.setattr(BlockService,'run_sweep',no_sweep)
    await scheduler_service.reschedule_all_pending_expirations(db_session)
    assert calls==['publish','startup']


async def test_activity_audit_is_accessible_and_causally_paginated(client,db_session,team_activity,roster,admin_user):
    team=await create(db_session,team_activity,roster[:2])
    deadline=withdrawal_deadline(team_activity.start_date)
    await ensure_team_registration_current(db_session,team_activity.id,clock=lambda:deadline)
    url=f'/api/activities/{team_activity.id}/team-events'
    first=await client.get(url,params={'limit':1},headers=auth(admin_user))
    assert first.status_code==200,first.text
    events=first.json()['events']
    cursor=first.json()['next_cursor']
    while cursor:
        page=await client.get(url,params={'limit':1,'cursor':cursor},headers=auth(admin_user))
        assert page.status_code==200,page.text
        events.extend(page.json()['events'])
        cursor=page.json()['next_cursor']
    assert [e['event_type'] for e in events]==['CREATED','BOUNDARY_RETAINED','BOUNDARY_FINALIZED']
    assert events[-1]['team_id'] is None
    assert [e['event_sequence'] for e in events]==sorted({e['event_sequence'] for e in events})
    assert (await client.get(url,headers=auth(roster[1].user))).status_code==403
    scoped=await client.get(f'/api/activities/{team_activity.id}/teams/{team.team_id}/events',headers=auth(admin_user))
    assert all(e['team_id']==team.team_id for e in scoped.json()['events'])


async def test_audit_available_even_with_projection_incident(db_session,team_activity,roster,admin_user):
    await create(db_session,team_activity,roster[:2])
    reg=(await db_session.exec(select(ActivityRegistration).where(ActivityRegistration.student_id==roster[0].id))).one()
    reg.status='CANCELLED'
    db_session.add(reg)
    await db_session.commit()
    events=await Service(db_session,admin_user).events(team_activity.id)
    assert events.events[0].event_type=='CREATED'


async def test_candidate_search_masks_operational_codes(db_session,team_activity,roster,monkeypatch):
    async def projection_conflict(self,ids):
        raise ConflictError('Internal details',details={'code':'TEAM_PROJECTION_CONFLICT','student_ids':ids})
    monkeypatch.setattr(Service,'_selection',projection_conflict)
    # Admin search needs no student-creation eligibility assertion.
    from app.models.enums import UserType
    admin=(await db_session.exec(select(User).where(User.user_type==UserType.ADMIN))).first()
    matches=await Service(db_session,admin).candidates(team_activity.id,'Test',20)
    assert matches.candidates
    assert {c.unavailability_code for c in matches.candidates}=={'MEMBER_INELIGIBLE'}
    assert 'TEAM_PROJECTION_CONFLICT' not in matches.model_dump_json()


async def test_candidate_limits_shared_across_activities_and_workers(client,db_session,team_activity,test_organization,admin_user,roster,monkeypatch,fake_redis):
    monkeypatch.setattr(settings,'TEAM_CANDIDATE_SEARCH_PER_MINUTE',2)
    monkeypatch.setattr(settings,'TEAM_CANDIDATE_SEARCH_PER_HOUR',3)
    url=f'/api/activities/{team_activity.id}/team-candidates?q=Test'
    assert (await client.get(url,headers=auth(roster[0].user))).status_code==200
    assert (await client.get(url,headers=auth(roster[0].user))).status_code==200
    # A different but otherwise valid activity cannot bypass an account-wide
    # budget. Authorization preflight runs before the limiter, so use a real
    # second team activity instead of a nonexistent id (which would return 404).
    now=datetime.now(timezone.utc)
    other=Activity(org_id=test_organization.id,created_by=admin_user.id,title='Second team competition',
        type=ActivityType.GENERAL,registration_mode='TEAM',team_size_min=2,team_size_max=4,
        max_teams=1,max_waitlisted_teams=3,team_grace_seconds=1800,has_waitlist=True,
        registration_open=now-timedelta(days=1),registration_close=now+timedelta(hours=1),
        start_date=now+timedelta(hours=2),end_date=now+timedelta(hours=3),status=ActivityStatus.PUBLISHED)
    db_session.add(other)
    await db_session.commit()
    response=await client.get(f'/api/activities/{other.id}/team-candidates?q=Test',headers=auth(roster[0].user))
    assert response.status_code==429
    # Sliding windows report the actual seconds until a slot frees.
    retry_after=int(response.headers['Retry-After'])
    assert 1 <= retry_after <= 60
    assert response.json()['details']['code']=='TEAM_SEARCH_RATE_LIMITED'
    assert (await client.get(url,headers=auth(roster[1].user))).status_code==200


async def test_hourly_budget_and_redis_outage_fail_closed(fake_redis,monkeypatch):
    monkeypatch.setattr(settings,'TEAM_CANDIDATE_SEARCH_PER_MINUTE',10)
    monkeypatch.setattr(settings,'TEAM_CANDIDATE_SEARCH_PER_HOUR',2)
    await limit_candidate_search(fake_redis,'actor',clock=lambda:3600)
    await limit_candidate_search(fake_redis,'actor',clock=lambda:3660)
    with pytest.raises(RateLimitError) as caught:
        await limit_candidate_search(fake_redis,'actor',clock=lambda:3720)
    # Sliding windows report seconds until the oldest slot expires, not a fixed
    # window length (the two hour-budget hits are at 3600 and 3660).
    assert caught.value.details['code']=='TEAM_SEARCH_RATE_LIMITED'
    retry_after = caught.value.details['retry_after']
    assert isinstance(retry_after,int) and 1 <= retry_after <= 3600
    async def unavailable(*args):raise RedisConnectionError('private Redis diagnostic')
    monkeypatch.setattr(fake_redis,'eval',unavailable)
    with pytest.raises(ServiceUnavailableError) as caught:
        await limit_candidate_search(fake_redis,'actor')
    assert caught.value.details['code']=='TEAM_SEARCH_UNAVAILABLE'
    assert 'private Redis diagnostic' not in caught.value.message


async def test_current_commits_only_its_owned_session(db_session,test_engine,team_activity,roster):
    from sqlalchemy.ext.asyncio import async_sessionmaker
    from sqlmodel.ext.asyncio.session import AsyncSession
    team=await create(db_session,team_activity,roster[:2])
    aid=team_activity.id
    deadline=withdrawal_deadline(team_activity.start_date)
    actor=roster[0].user
    actor_id,original_name=actor.id,actor.name
    actor.name='Uncommitted unrelated name'
    db_session.add(actor)
    await db_session.flush()
    maker=async_sessionmaker(test_engine,class_=AsyncSession,expire_on_commit=False)
    await Service.current(aid,clock=lambda:deadline,session_factory=maker)
    async with maker() as observer:
        assert (await observer.get(User,actor_id)).name==original_name
        assert (await observer.get(Activity,aid)).team_boundary_resolved_at
    await db_session.rollback()
    async with maker() as observer:
        assert (await observer.get(Activity,aid)).team_boundary_resolved_at
        assert (await observer.get(ActivityTeam,team.team_id)).status=='CONFIRMED'


async def test_read_preflight_does_not_flush_or_discard_pending_changes(db_session,team_activity,roster):
    await create(db_session,team_activity,roster[:2])
    user=roster[0].user
    user.name='Keep this pending edit'
    await ensure_team_registration_current(db_session,team_activity.id)
    assert user in db_session.dirty and user.name=='Keep this pending edit'
    await db_session.rollback()


async def test_former_member_and_stranger_both_get_404_without_current_version(db_session,team_activity,roster):
    team=await create(db_session,team_activity,roster[:3])
    current=await mutate(db_session,team_activity,roster[0].user,team,'remove',TeamVersion(expected_version=team.version),target=roster[1].id)
    for student in [roster[1],roster[4]]:
        with pytest.raises(NotFoundError) as caught:
            await mutate(db_session,team_activity,student.user,team,'leave',TeamVersion(expected_version=team.version))
        assert caught.value.details=={'code':'TEAM_NOT_FOUND'}
    assert current.version>team.version


@pytest.mark.parametrize('body',[
    {'operation':'create'}, {'operation':'delete'}, {'operation':'update','session_id':1},
    {'operation':'delete','session_id':1,'location':'ignored'},
    {'operation':'create','session_id':None,'session_date':'2030-01-01','start_time':'2030-01-01T10:00:00Z','end_time':'2030-01-01T11:00:00Z'},
    {'operation':'create','session_date':'2030-01-01','start_time':'2030-01-01T12:00:00Z','end_time':'2030-01-01T11:00:00Z'},
])
def test_schedule_correction_rejects_missing_and_irrelevant_fields(body):
    with pytest.raises(SchemaError):TeamScheduleCorrection.model_validate({'reason':'Correction',**body})


async def test_activity_command_urls_and_malformed_body(client,db_session,team_activity,admin_user):
    sid=(await seed_session(db_session,team_activity)).id
    headers={**auth(admin_user),'Idempotency-Key':'activity-command'}
    malformed=await client.post(f'/api/activities/{team_activity.id}/correct-team-schedule',json={'reason':'Incomplete request','operation':'update','session_id':sid},headers=headers)
    assert malformed.status_code==422
    cancelled=await client.post(f'/api/activities/{team_activity.id}/cancel',json={'reason':'Cancel activity'},headers=headers)
    assert cancelled.status_code==200,cancelled.text
    assert cancelled.json()['status']=='CANCELLED'
    events=await client.get(f'/api/activities/{team_activity.id}/team-events',headers=auth(admin_user))
    assert events.json()['events'][-1]['event_type']=='ADMIN_CANCEL_ACTIVITY'
    assert events.json()['events'][-1]['team_id'] is None


async def test_registration_close_edit_does_not_nest_read_owner_under_activity_lock(client,db_session,team_activity,admin_user):
    # A preflight on an independent connection must run before acquiring the
    # command lock, otherwise the request waits on its own uncommitted lock.
    team_activity.status='DRAFT'
    db_session.add(team_activity)
    await db_session.commit()
    url=f'/api/activities/{team_activity.id}/registration-close'
    closing=team_activity.registration_close-timedelta(minutes=10)
    response=await client.patch(url,json={'registration_close':closing.isoformat()},headers=auth(admin_user))
    assert response.status_code==200,response.text
    team_activity.status='PUBLISHED'
    db_session.add(team_activity)
    await db_session.commit()
    response=await client.patch(url,json={'registration_close':closing.isoformat()},headers=auth(admin_user))
    assert response.status_code==400,response.text
    assert 'frozen' in response.json()['message']


async def test_two_late_grace_releases_preserve_each_promotion_time(db_session,team_activity,roster):
    team_activity.max_teams=2
    db_session.add(team_activity)
    await db_session.commit()
    now=datetime.now(timezone.utc)
    early=now-timedelta(minutes=55)
    first=await create(db_session,team_activity,roster[:2],clock=lambda:early)
    second=await create(db_session,team_activity,roster[2:4],clock=lambda:early)
    waiting1=await create(db_session,team_activity,roster[4:6],clock=lambda:early)
    waiting2=await create(db_session,team_activity,roster[6:8],clock=lambda:early)
    grace1=await mutate(db_session,team_activity,roster[0].user,first,'remove',TeamVersion(expected_version=first.version),target=roster[1].id,clock=lambda:early+timedelta(minutes=1))
    grace2=await mutate(db_session,team_activity,roster[2].user,second,'remove',TeamVersion(expected_version=second.version),target=roster[3].id,clock=lambda:early+timedelta(minutes=10))
    await ensure_team_registration_current(db_session,team_activity.id,clock=lambda:now)
    events=(await db_session.exec(select(TeamRegistrationEvent).where(TeamRegistrationEvent.event_type=='PROMOTED').order_by(TeamRegistrationEvent.event_sequence))).all()
    assert [(e.team_id,e.effective_at) for e in events]==[(waiting1.team_id,grace1.grace_expires_at),(waiting2.team_id,grace2.grace_expires_at)]


async def test_boundary_complete_grace_normalized_once_at_effective_time(db_session,team_activity,roster):
    """A complete GRACE team is finalized once, at L, not twice with a post-L event."""
    team=await create(db_session,team_activity,roster[:2])
    team=await mutate(db_session,team_activity,roster[0].user,team,'remove',TeamVersion(expected_version=team.version),target=roster[1].id)
    assert team.status=='GRACE'
    grace_version=team.version
    # Model a race where a replacement member arrived but reconciliation has not
    # run yet: a GRACE team whose live roster is already complete. Inserting the
    # rows directly avoids the add command clearing grace before the boundary.
    now=datetime.now(timezone.utc)
    db_session.add(ActivityTeamMembership(activity_id=team_activity.id,team_id=team.team_id,
        student_id=roster[2].id,joined_at=now,added_by_user_id=roster[0].user_id))
    db_session.add(ActivityRegistration(activity_id=team_activity.id,student_id=roster[2].id,
        team_id=team.team_id,status=RegistrationStatus.REGISTERED,registered_at=now))
    await db_session.commit()
    deadline=withdrawal_deadline(team_activity.start_date)
    await ensure_team_registration_current(db_session,team_activity.id,clock=lambda:deadline)
    saved=await db_session.get(ActivityTeam,team.team_id)
    assert saved.status=='CONFIRMED' and saved.version==grace_version+1
    events=(await db_session.exec(select(TeamRegistrationEvent).where(TeamRegistrationEvent.team_id==team.team_id))).all()
    assert not any(e.event_type=='GRACE_CLEARED' for e in events)
    retained=[e for e in events if e.event_type=='BOUNDARY_RETAINED']
    assert len(retained)==1 and retained[0].effective_at==deadline


async def test_membership_locked_returns_conflict_status(client,db_session,team_activity,roster):
    team=await create(db_session,team_activity,roster[:2])
    deadline=withdrawal_deadline(team_activity.start_date)
    await ensure_team_registration_current(db_session,team_activity.id,clock=lambda:deadline)
    # Boundary finalization bumps the version; use the live value so the lock,
    # not a stale version, is the reason the ordinary mutation is rejected.
    current=await db_session.get(ActivityTeam,team.team_id)
    response=await client.post(f'/api/activities/{team_activity.id}/teams/{team.team_id}/withdraw',
        json={'expected_version':current.version},headers={**auth(roster[0].user),'Idempotency-Key':'locked-withdraw'})
    assert response.status_code==409,response.text
    assert response.json()['details']['code']=='MEMBERSHIP_LOCKED'


async def test_projection_mismatch_does_not_discard_committed_boundary(db_session,team_activity,roster):
    """Housekeeping commits before a projection mismatch is surfaced to the caller."""
    await create(db_session,team_activity,roster[:2])
    reg=(await db_session.exec(select(ActivityRegistration).where(ActivityRegistration.student_id==roster[1].id))).one()
    reg.team_id=None
    await db_session.commit()
    deadline=withdrawal_deadline(team_activity.start_date)
    with pytest.raises(ConflictError) as caught:
        await Service.current(team_activity.id,clock=lambda:deadline)
    assert caught.value.details['code']=='TEAM_PROJECTION_CONFLICT'
    boundary=(await db_session.exec(select(Activity.team_boundary_resolved_at).where(Activity.id==team_activity.id))).one()
    assert boundary is not None


async def test_catch_up_promotion_never_predates_member_join(db_session,team_activity,roster):
    """A slot released earlier cannot register members before they joined the team."""
    now=datetime.now(timezone.utc)
    team_activity.start_date=now
    team_activity.registration_close=now+timedelta(hours=1)
    db_session.add(team_activity)
    await db_session.commit()
    early=now-timedelta(hours=2)
    first=await create(db_session,team_activity,roster[:2],clock=lambda:early)
    waiting=await create(db_session,team_activity,roster[2:4],clock=lambda:early)
    first=await mutate(db_session,team_activity,roster[0].user,first,'remove',
        TeamVersion(expected_version=first.version),target=roster[1].id,clock=lambda:early+timedelta(minutes=1))
    waiting=await mutate(db_session,team_activity,roster[2].user,waiting,'remove',
        TeamVersion(expected_version=waiting.version),target=roster[3].id,clock=lambda:early+timedelta(minutes=2))
    grace_expires=first.grace_expires_at
    repair=grace_expires+timedelta(minutes=10)
    waiting=await mutate(db_session,team_activity,roster[2].user,waiting,'add',
        TeamAddMembers(expected_version=waiting.version,student_ids=[roster[3].id]),clock=lambda:repair)
    reconcile_at=repair+timedelta(minutes=5)
    assert reconcile_at<withdrawal_deadline(team_activity.start_date)
    await ensure_team_registration_current(db_session,team_activity.id,clock=lambda:reconcile_at)
    saved=await db_session.get(ActivityTeam,waiting.team_id)
    assert saved.status=='CONFIRMED'
    members=(await db_session.exec(select(ActivityTeamMembership).where(
        ActivityTeamMembership.team_id==waiting.team_id,ActivityTeamMembership.left_at.is_(None)))).all()
    assert saved.confirmed_at>=max(m.joined_at for m in members)
    promoted=(await db_session.exec(select(TeamRegistrationEvent).where(
        TeamRegistrationEvent.team_id==waiting.team_id,TeamRegistrationEvent.event_type=='PROMOTED'))).one()
    assert promoted.effective_at==saved.confirmed_at
