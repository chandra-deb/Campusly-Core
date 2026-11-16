from datetime import datetime, timedelta, timezone
from uuid import uuid4
import pytest
from sqlmodel import select
from app.models import ActivitySession
from app.models.enums import ActivityStatus
from app.models.team_registration import ActivityTeam, TeamRegistrationEvent
from app.schemas.activity import ActivityCreateRequest, ActivitySessionUpdateRequest
from app.schemas.team_registration import TeamVersion, TeamScheduleCorrection, TeamActivityCancellation
from app.services.activity_service import ActivityService
from app.services.team_activity_commands import TeamActivityCommandService
from app.services.team_registration_service import TeamRegistrationService as Service, ensure_team_registration_current
from app.services.registration_policy import withdrawal_deadline
from app.core.config import settings
from app.exceptions import ValidationError
from tests.test_teams.test_team_registration import create, mutate


async def seed_session(session, activity):
    first = ActivitySession(activity_id=activity.id, session_number=1,
        session_date=activity.start_date.date(), start_time=activity.start_date,
        end_time=activity.end_date)
    session.add(first)
    await session.commit()
    return first


def request(start, end):
    return ActivitySessionUpdateRequest(session_date=start.date(), start_time=start, end_time=end)


async def test_schedule_changes_cap_grace_without_extension(db_session, team_activity, roster):
    now = datetime.now(timezone.utc)
    team_activity.registration_close = now+timedelta(minutes=5)
    db_session.add(team_activity)
    first = await seed_session(db_session, team_activity)
    team = await create(db_session, team_activity, roster[:2])
    team = await mutate(db_session, team_activity, roster[0].user, team, 'remove', TeamVersion(expected_version=team.version), target=roster[1].id)
    earlier = now+timedelta(hours=1, minutes=15)
    await ActivityService.update_session(db_session,team_activity.id,first.id,request(earlier,earlier+timedelta(hours=1)))
    grace = await db_session.get(ActivityTeam,team.team_id)
    assert grace.grace_expires_at == earlier-timedelta(hours=1)
    saved_expiry = grace.grace_expires_at
    later = earlier+timedelta(hours=2)
    await ActivityService.update_session(db_session,team_activity.id,first.id,request(later,later+timedelta(hours=1)))
    assert (await db_session.get(ActivityTeam,team.team_id)).grace_expires_at == saved_expiry
    with pytest.raises(ValidationError,match='retain'):
        await ActivityService.delete_session(db_session,team_activity.id,first.id)
    await db_session.rollback()


async def test_boundary_blocks_ordinary_reschedule_and_admin_correction_does_not_reopen(db_session, team_activity, roster, admin_user):
    first = await seed_session(db_session,team_activity)
    team = await create(db_session,team_activity,roster[:2])
    deadline = withdrawal_deadline(team_activity.start_date)
    await ensure_team_registration_current(db_session,team_activity.id,clock=lambda:deadline)
    sid, aid = first.id, team_activity.id
    leader_user_id = roster[0].user_id
    start = team_activity.start_date+timedelta(hours=1)
    with pytest.raises(ValidationError,match='audited schedule correction'):
        await ActivityService.update_session(db_session,aid,sid,request(start,start+timedelta(hours=1)))
    await db_session.rollback()
    await db_session.refresh(admin_user)
    result = await TeamActivityCommandService(db_session,admin_user).command(aid,'schedule_correction',
        TeamScheduleCorrection(reason='Venue change after finalization',operation='update',session_id=sid,
            session_date=start.date(),start_time=start,end_time=start+timedelta(hours=1)),str(uuid4()),path='/corrections')
    assert result.team_boundary_effective_at == deadline
    from app.models import User
    state = await Service(db_session, await db_session.get(User,leader_user_id)).me(aid)
    assert state.membership_locked and not state.team.actions.can_add_members


async def test_retrospective_correction_finalizes_immediately_with_reason(db_session, team_activity, roster, admin_user):
    first = await seed_session(db_session,team_activity)
    team = await create(db_session,team_activity,roster[:2])
    await mutate(db_session,team_activity,roster[0].user,team,'remove',TeamVersion(expected_version=team.version),target=roster[1].id)
    now = datetime.now(timezone.utc)
    start = now+timedelta(minutes=30)
    result = await TeamActivityCommandService(db_session,admin_user).command(team_activity.id,'schedule_correction',
        TeamScheduleCorrection(reason='Correct incorrectly entered start',operation='update',session_id=first.id,
            session_date=start.date(),start_time=start,end_time=start+timedelta(hours=1),
            registration_open=now-timedelta(days=1),registration_close=now-timedelta(hours=1)),str(uuid4()),path='/correction')
    assert result.team_boundary_effective_at == start-timedelta(hours=1)
    assert (await db_session.get(ActivityTeam,team.team_id)).status == 'CANCELLED'
    audit = (await db_session.exec(select(TeamRegistrationEvent).where(TeamRegistrationEvent.event_type=='ADMIN_SCHEDULE_CORRECTION'))).one()
    assert audit.reason == 'Correct incorrectly entered start'


async def test_activity_cancellation_ends_all_teams_without_promotion(db_session, team_activity, roster, admin_user):
    first = await create(db_session,team_activity,roster[:2])
    second = await create(db_session,team_activity,roster[2:4])
    result = await TeamActivityCommandService(db_session,admin_user).command(team_activity.id,'cancel_activity',
        TeamActivityCancellation(reason='Event cancelled by organizer'),'cancel-event',path='/cancel-event')
    assert result.status == ActivityStatus.CANCELLED
    assert (await db_session.get(ActivityTeam,first.team_id)).status == 'CANCELLED'
    assert (await db_session.get(ActivityTeam,second.team_id)).status == 'CANCELLED'
    assert result.registered_member_count == 0


async def test_release_flag_and_grace_snapshot(db_session, test_organization, admin_user, monkeypatch, fake_redis):
    body = ActivityCreateRequest(org_id=test_organization.id,title='Team draft',type='GENERAL',registration_mode='TEAM',team_size_min=2,team_size_max=4)
    activity = await ActivityService.create_activity(db_session,body,admin_user.id)
    assert activity.team_grace_seconds == 1800
    monkeypatch.setattr(settings,'TEAM_MEMBERSHIP_GRACE_MINUTES',45)
    assert activity.team_grace_seconds == 1800
    monkeypatch.setattr(settings,'TEAM_REGISTRATION_ENABLED',False)
    with pytest.raises(ValidationError) as caught:
        await ActivityService.create_activity(db_session,body,admin_user.id)
    assert caught.value.details['code']=='TEAM_REGISTRATION_DISABLED'
    # Disabling new admission does not disable existing member withdrawals.


@pytest.mark.parametrize('extra',[{'requires_approval':True},{'questionnaire_schema':{'questions':[]}},{'priority_departments':['CST']},{'max_participants':10}])
async def test_incompatible_combinations_rejected(db_session,test_organization,admin_user,extra):
    now = datetime.now(timezone.utc)
    body = ActivityCreateRequest(org_id=test_organization.id,title='Invalid teams',type='GENERAL',registration_mode='TEAM',team_size_min=2,team_size_max=4,
        registration_open=now,registration_close=now+timedelta(hours=1),**extra)
    with pytest.raises(ValidationError):
        await ActivityService.create_activity(db_session,body,admin_user.id)
