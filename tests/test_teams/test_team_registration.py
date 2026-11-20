from datetime import timedelta
from uuid import uuid4
import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlmodel import select
from app.exceptions import CAMSException, ConflictError, ValidationError, AuthorizationError, NotFoundError
from app.models import ActivityRegistration
from app.models.team_registration import ActivityTeamMembership, ActivityTeam, TeamRegistrationEvent, TeamRegistrationRequest
from app.models.enums import RegistrationStatus
from app.schemas.team_registration import (TeamCreate, TeamVersion, TeamAddMembers, AdminRemove,
    AdminReinstate, AdminReplaceLeader, AdminCancel)
from app.services.team_registration_service import TeamRegistrationService as Service, ensure_team_registration_current
from app.services.registration_service import RegistrationService
from app.services.activity_service import ActivityService
from app.services.registration_policy import withdrawal_deadline


async def create(session, activity, students, *, clock=None, key=None):
    service = Service(session, students[0].user, clock=clock)
    return await service.command(activity.id, 'create',
        TeamCreate(name='  Team One  ', member_student_ids=[s.id for s in students]),
        key or str(uuid4()), path=f'/api/activities/{activity.id}/teams')


async def mutate(session, activity, actor, team, action, body, *, clock=None, key=None, target=None):
    return await Service(session, actor, clock=clock).command(activity.id, action, body,
        key or str(uuid4()), path=f'/api/activities/{activity.id}/teams/{team.team_id}/{action}/{target or ""}',
        team_id=team.team_id, target_id=target)


async def test_atomic_creation_and_projection(db_session, team_activity, roster):
    team = await create(db_session, team_activity, roster[:2])
    assert (team.status, team.name, team.member_count, team.version) == ('CONFIRMED', 'Team One', 2, 1)
    assert team.leader_student_id == roster[0].id
    assert all(r.team_id == team.team_id for r in (await db_session.exec(select(ActivityRegistration))).all())
    assert len((await db_session.exec(select(TeamRegistrationEvent))).all()) == 1
    assert len((await db_session.exec(select(TeamRegistrationRequest))).all()) == 1


@pytest.mark.parametrize('selection', ['duplicate', 'unknown', 'too_small', 'missing_leader', 'too_large'])
async def test_invalid_roster_writes_nothing(db_session, team_activity, roster, selection):
    ids = {'duplicate':[roster[0].id]*2, 'unknown':[roster[0].id, 9999999],
           'too_small':[roster[0].id], 'missing_leader':[roster[1].id,roster[2].id],
           'too_large':[s.id for s in roster[:5]]}[selection]
    await db_session.commit()
    with pytest.raises(CAMSException):
        await Service(db_session, roster[0].user).command(team_activity.id, 'create',
            TeamCreate(name='X', member_student_ids=ids), 'invalid', path='/teams')
    assert not (await db_session.exec(select(ActivityTeam))).all()
    assert not (await db_session.exec(select(ActivityTeamMembership))).all()
    assert not (await db_session.exec(select(TeamRegistrationRequest))).all()


async def test_fifo_whole_team_capacity(db_session, team_activity, roster):
    first = await create(db_session, team_activity, roster[:2])
    second = await create(db_session, team_activity, roster[2:5])
    third = await create(db_session, team_activity, roster[5:7])
    assert (second.status, second.queue_position, third.queue_position) == ('WAITLISTED', 1, 2)
    await mutate(db_session, team_activity, roster[0].user, first, 'withdraw', TeamVersion(expected_version=first.version))
    promoted = await Service(db_session, roster[2].user).me(team_activity.id)
    assert promoted.team.status == 'CONFIRMED'
    assert promoted.team.member_count == 3
    assert (await Service(db_session, roster[5].user).me(team_activity.id)).team.queue_position == 1


async def test_grace_not_reset_and_exact_expiry_repair_fails(db_session, team_activity, roster):
    now = team_activity.start_date-timedelta(hours=2)
    first = await create(db_session, team_activity, roster[:3], clock=lambda: now)
    await mutate(db_session, team_activity, roster[0].user, first, 'remove', TeamVersion(expected_version=first.version), target=roster[1].id, clock=lambda:now)
    first = (await Service(db_session, roster[0].user, clock=lambda:now).me(team_activity.id)).team
    first = await mutate(db_session, team_activity, roster[0].user, first, 'remove', TeamVersion(expected_version=first.version), target=roster[2].id, clock=lambda:now)
    assert first.status == 'GRACE'
    expires = first.grace_expires_at
    with pytest.raises(NotFoundError) as caught:
        await mutate(db_session, team_activity, roster[0].user, first, 'add', TeamAddMembers(expected_version=first.version, student_ids=[roster[3].id]), clock=lambda:expires)
    assert caught.value.details['code'] == 'TEAM_NOT_FOUND'
    assert (await db_session.get(ActivityTeam, first.team_id)).status == 'CANCELLED'
    assert not (await db_session.exec(select(ActivityRegistration).where(ActivityRegistration.status == RegistrationStatus.REGISTERED))).all()


async def test_repair_capped_at_boundary_and_stale_timer_harmless(db_session, team_activity, roster):
    deadline = withdrawal_deadline(team_activity.start_date)
    now = deadline-timedelta(minutes=10)
    first = await create(db_session, team_activity, roster[:2], clock=lambda:now)
    grace = await mutate(db_session, team_activity, roster[0].user, first, 'remove', TeamVersion(expected_version=first.version), target=roster[1].id, clock=lambda:now)
    assert grace.grace_expires_at == deadline
    repaired = await mutate(db_session, team_activity, roster[0].user, grace, 'add', TeamAddMembers(expected_version=grace.version, student_ids=[roster[2].id]), clock=lambda:deadline-timedelta(microseconds=1))
    assert repaired.status == 'CONFIRMED' and repaired.grace_expires_at is None
    await ensure_team_registration_current(db_session, team_activity.id, clock=lambda:deadline)
    await ensure_team_registration_current(db_session, team_activity.id, clock=lambda:deadline+timedelta(minutes=20))
    assert (await db_session.get(ActivityTeam, first.team_id)).status == 'CONFIRMED'
    activity = await db_session.get(type(team_activity), team_activity.id)
    assert activity.team_boundary_effective_at == deadline


async def test_boundary_final_fill_and_expire_queue(db_session, team_activity, roster):
    first = await create(db_session, team_activity, roster[:2])
    second = await create(db_session, team_activity, roster[2:4])
    third = await create(db_session, team_activity, roster[4:6])
    await mutate(db_session, team_activity, roster[0].user, first, 'remove', TeamVersion(expected_version=first.version), target=roster[1].id)
    deadline = withdrawal_deadline(team_activity.start_date)
    await ensure_team_registration_current(db_session, team_activity.id, clock=lambda:deadline+timedelta(hours=3))
    assert (await db_session.get(ActivityTeam, first.team_id)).status == 'CANCELLED'
    assert (await db_session.get(ActivityTeam, second.team_id)).status == 'CONFIRMED'
    assert (await db_session.get(ActivityTeam, third.team_id)).status == 'EXPIRED'
    events = (await db_session.exec(select(TeamRegistrationEvent).where(TeamRegistrationEvent.team_id == third.team_id, TeamRegistrationEvent.event_type == 'WAITLIST_EXPIRED'))).all()
    assert events[0].effective_at == deadline and events[0].recorded_at > deadline
    service = Service(db_session)
    await service._lock(team_activity.id)
    assert await service.consistency() == {}


@pytest.mark.parametrize('offset,allowed', [(-1,True),(0,False),(1,False)])
async def test_exact_lock_boundary(db_session, team_activity, roster, offset, allowed):
    first = await create(db_session, team_activity, roster[:2])
    command = mutate(db_session, team_activity, roster[0].user, first, 'withdraw', TeamVersion(expected_version=first.version),
        clock=lambda:withdrawal_deadline(team_activity.start_date)+timedelta(microseconds=offset))
    if allowed:
        assert (await command).status == 'WITHDRAWN'
    else:
        with pytest.raises(ConflictError):
            await command
        assert (await db_session.get(type(team_activity), team_activity.id)).team_boundary_resolved_at is not None


async def test_waiting_incomplete_skipped_without_losing_sequence(db_session, team_activity, roster):
    first = await create(db_session, team_activity, roster[:2])
    second = await create(db_session, team_activity, roster[2:4])
    third = await create(db_session, team_activity, roster[4:6])
    second = await mutate(db_session, team_activity, roster[2].user, second, 'remove', TeamVersion(expected_version=second.version), target=roster[3].id)
    assert not second.promotion_eligible
    sequence = (await db_session.get(ActivityTeam, second.team_id)).waitlist_sequence
    await mutate(db_session, team_activity, roster[0].user, first, 'withdraw', TeamVersion(expected_version=first.version))
    assert (await db_session.get(ActivityTeam, third.team_id)).status == 'CONFIRMED'
    assert (await db_session.get(ActivityTeam, second.team_id)).waitlist_sequence == sequence


async def test_idempotency_replay_mismatch_and_stale_version(db_session, team_activity, roster):
    key = 'same-request'
    first = await create(db_session, team_activity, roster[:2], key=key)
    replay = await create(db_session, team_activity, roster[:2], key=key)
    assert replay.model_dump() == first.model_dump()
    with pytest.raises(ConflictError) as caught:
        await create(db_session, team_activity, [roster[0],roster[2]], key=key)
    assert caught.value.details['code'] == 'IDEMPOTENCY_KEY_REUSED'
    updated = await mutate(db_session, team_activity, roster[0].user, first, 'add', TeamAddMembers(expected_version=first.version, student_ids=[roster[2].id]))
    with pytest.raises(ConflictError) as caught:
        await mutate(db_session, team_activity, roster[0].user, first, 'withdraw', TeamVersion(expected_version=first.version))
    assert caught.value.details['code'] == 'TEAM_VERSION_CONFLICT'
    assert caught.value.details['current_version'] == updated.version
    assert caught.value.details['refetch'] is True


async def test_rejoin_reuses_registration_history(db_session, team_activity, roster):
    team = await create(db_session, team_activity, roster[:3])
    reg = (await db_session.exec(select(ActivityRegistration).where(ActivityRegistration.student_id == roster[1].id))).one()
    reg_id = reg.id
    team = await mutate(db_session, team_activity, roster[0].user, team, 'remove', TeamVersion(expected_version=team.version), target=roster[1].id)
    team = await mutate(db_session, team_activity, roster[0].user, team, 'add', TeamAddMembers(expected_version=team.version, student_ids=[roster[1].id]))
    reg = await db_session.get(ActivityRegistration, reg_id)
    assert reg.status == RegistrationStatus.REGISTERED and reg.cancelled_at is None
    assert len((await db_session.exec(select(ActivityTeamMembership).where(ActivityTeamMembership.student_id == roster[1].id))).all()) == 2


async def test_admin_after_lock_waiver_and_audit(db_session, team_activity, roster, admin_user):
    team = await create(db_session, team_activity, roster[:2])
    deadline = withdrawal_deadline(team_activity.start_date)
    await ensure_team_registration_current(db_session, team_activity.id, clock=lambda:deadline)
    team = (await Service(db_session, roster[0].user, clock=lambda:deadline).me(team_activity.id)).team
    with pytest.raises(ValidationError) as caught:
        await mutate(db_session, team_activity, admin_user, team, 'admin', AdminRemove(action='remove_member', reason='Correction', expected_version=team.version, student_id=roster[1].id), clock=lambda:deadline)
    assert caught.value.details['code'] == 'TEAM_MINIMUM_WAIVER_REQUIRED'
    team = await mutate(db_session, team_activity, admin_user, team, 'admin', AdminRemove(action='remove_member', reason='Approved exception', expected_version=team.version, student_id=roster[1].id, retain_confirmed_under_minimum=True), clock=lambda:deadline)
    assert team.member_count == 1 and team.minimum_size_waiver_event_id
    event = await db_session.get(TeamRegistrationEvent, team.minimum_size_waiver_event_id)
    assert event.is_administrative_override and event.reason == 'Approved exception'
    assert event.after_state['minimum_size_waiver_event_id'] == event.id
    with pytest.raises(IntegrityError):
        async with db_session.begin_nested():
            await db_session.execute(text("DELETE FROM team_registration_events WHERE id=:id"), {'id':event.id})


async def test_historical_member_cannot_see_replacements(db_session, team_activity, roster):
    team = await create(db_session, team_activity, roster[:3])
    team = await mutate(db_session, team_activity, roster[0].user, team, 'remove', TeamVersion(expected_version=team.version), target=roster[1].id)
    await mutate(db_session, team_activity, roster[0].user, team, 'add', TeamAddMembers(expected_version=team.version, student_ids=[roster[3].id]))
    history = await Service(db_session, roster[1].user).detail(team_activity.id, team.team_id)
    assert history.historical_view
    assert [m.student_id for m in history.members] == [roster[1].id]


async def test_no_individual_bypass(db_session, fake_redis, team_activity, roster):
    await ActivityService.warm_activity_cache(db_session, fake_redis, team_activity.id)
    with pytest.raises(ValidationError) as caught:
        await RegistrationService.register_atomic(fake_redis, team_activity.id, roster[0].id, session=db_session)
    assert caught.value.details['code'] == 'TEAM_REGISTRATION_REQUIRED'
    assert not await fake_redis.exists(f'activity:{team_activity.id}:count')
    for method in [RegistrationService.withdraw_registration, RegistrationService.leave_waitlist]:
        with pytest.raises(ValidationError) as caught:
            await method(db_session, fake_redis, team_activity.id, roster[0].id)
        assert caught.value.details['code'] == 'TEAM_REGISTRATION_REQUIRED'
    assert not await RegistrationService.save_atomic_registration(db_session, {
        'status':'REGISTERED', 'activity_id':team_activity.id, 'student_id':roster[0].id, 'registered_at_sec':0})


async def test_http_create_status_search_and_private_fields(client, db_session, team_activity, roster):
    from app.core.security import create_access_token
    token = create_access_token({'sub':roster[0].user.id, 'student_id':roster[0].id})
    headers={'Authorization':f'Bearer {token}', 'Idempotency-Key':'http-create'}
    response = await client.post(f'/api/activities/{team_activity.id}/teams', json={'name':'HTTP', 'member_student_ids':[s.id for s in roster[:2]]}, headers=headers)
    assert response.status_code == 201, response.text
    detail = await client.get(f'/api/activities/{team_activity.id}/for-student', headers=headers)
    assert detail.status_code == 200, detail.text
    data = detail.json()
    assert data['registration_mode'] == 'TEAM' and data['confirmed_team_count'] == 1
    assert data['registration_status']['team_registration']['team']['status'] == 'CONFIRMED'
    assert not data['registration_status']['actions']['can_withdraw']
    search = await client.get(f'/api/activities/{team_activity.id}/team-candidates', params={'q':'Test'}, headers=headers)
    assert search.status_code == 200, search.text
    assert all('email' not in s and 'phone' not in s for s in search.json()['candidates'])


async def test_administration_permissions_reinstatement_and_leader_replacement(db_session, team_activity, roster, admin_user):
    team = await create(db_session, team_activity, roster[:2])
    with pytest.raises(AuthorizationError):
        await mutate(db_session, team_activity, roster[3].user, team, 'admin', AdminCancel(action='cancel_team', reason='Forged authority', expected_version=team.version))
    team = await mutate(db_session, team_activity, admin_user, team, 'admin', AdminReplaceLeader(action='replace_leader', reason='Leader unavailable', expected_version=team.version, leader_student_id=roster[2].id, remove_old_leader=True))
    assert team.leader_student_id == roster[2].id and team.member_count == 2
    team = await mutate(db_session, team_activity, admin_user, team, 'admin', AdminCancel(action='cancel_team', reason='Roster correction', expected_version=team.version))
    assert team.status == 'CANCELLED'
    team = await mutate(db_session, team_activity, admin_user, team, 'admin', AdminReinstate(action='reinstate_team', reason='Restore corrected roster', expected_version=team.version, member_student_ids=[roster[0].id,roster[3].id], leader_student_id=roster[0].id))
    assert team.status == 'CONFIRMED' and team.member_count == 2
    assert len((await db_session.exec(select(ActivityTeamMembership).where(ActivityTeamMembership.team_id==team.team_id))).all()) == 5


async def test_audit_failure_rolls_back_command_and_receipt(db_session, team_activity, roster, monkeypatch):
    team = await create(db_session, team_activity, roster[:2])
    async def broken(*args, **kwargs):
        raise RuntimeError('Audit unavailable')
    monkeypatch.setattr(Service, '_event', broken)
    with pytest.raises(RuntimeError, match='Audit unavailable'):
        await mutate(db_session, team_activity, roster[0].user, team, 'withdraw', TeamVersion(expected_version=team.version))
    persisted = await db_session.get(ActivityTeam, team.team_id)
    assert persisted.status == 'CONFIRMED' and persisted.version == team.version
    assert len((await db_session.exec(select(TeamRegistrationRequest))).all()) == 1


async def test_due_public_and_attendance_reads_reconcile_without_scheduler(db_session, team_activity, roster):
    from app.services.attendance_service import AttendanceService
    team = await create(db_session, team_activity, roster[:2])
    team = await mutate(db_session, team_activity, roster[0].user, team, 'remove', TeamVersion(expected_version=team.version), target=roster[1].id)
    persisted = await db_session.get(ActivityTeam, team.team_id)
    from datetime import datetime, timezone
    persisted.grace_started_at = datetime.now(timezone.utc)-timedelta(minutes=31)
    persisted.grace_expires_at = datetime.now(timezone.utc)-timedelta(minutes=1)
    db_session.add(persisted)
    await db_session.commit()
    assert not await AttendanceService.check_student_registration(db_session,roster[0].id,team_activity.id)
    participants = await RegistrationService.get_activity_participants(db_session,team_activity.id)
    assert participants.participant_count == 0 and participants.confirmed_team_count == 0
    assert (await db_session.get(ActivityTeam,team.team_id)).status == 'CANCELLED'


async def test_literal_candidate_search_and_ineligible_batch(db_session, team_activity, roster):
    roster[1].user.name = 'Literal_% Person'
    roster[2].user.name = 'LiteralAA Person'
    roster[3].user.is_active = False
    db_session.add_all([roster[1].user,roster[2].user,roster[3].user])
    await db_session.commit()
    matches = await Service(db_session,roster[0].user).candidates(team_activity.id,'_%',20)
    assert [s.student_id for s in matches.candidates] == [roster[1].id]
    team = await create(db_session,team_activity,roster[:2])
    with pytest.raises(ValidationError) as caught:
        await mutate(db_session,team_activity,roster[0].user,team,'add',TeamAddMembers(expected_version=team.version,student_ids=[roster[2].id,roster[3].id]))
    assert caught.value.details['code'] == 'MEMBER_INELIGIBLE'
    current = (await Service(db_session,roster[0].user).me(team_activity.id)).team
    assert current.member_count == 2


async def test_projection_mismatch_fails_closed(db_session, team_activity, roster):
    team = await create(db_session,team_activity,roster[:2])
    registration = (await db_session.exec(select(ActivityRegistration).where(ActivityRegistration.student_id==roster[0].id))).one()
    registration.status = RegistrationStatus.CANCELLED
    db_session.add(registration)
    await db_session.commit()
    with pytest.raises(ConflictError) as caught:
        await ensure_team_registration_current(db_session,team_activity.id)
    assert caught.value.details['code'] == 'TEAM_PROJECTION_CONFLICT'


async def test_further_removals_do_not_reset_open_grace_episode(db_session,team_activity,roster):
    team_activity.team_size_min = 3
    db_session.add(team_activity)
    await db_session.commit()
    now = team_activity.start_date-timedelta(hours=2)
    team = await create(db_session,team_activity,roster[:3],clock=lambda:now)
    team = await mutate(db_session,team_activity,roster[0].user,team,'remove',TeamVersion(expected_version=team.version),target=roster[1].id,clock=lambda:now)
    expiry = team.grace_expires_at
    started = team.grace_started_at
    team = await mutate(db_session,team_activity,roster[0].user,team,'remove',TeamVersion(expected_version=team.version),target=roster[2].id,clock=lambda:now+timedelta(minutes=5))
    assert team.grace_expires_at == expiry and team.grace_started_at == started


async def test_recovery_sweep_and_duplicate_jobs_finalize_completed_activity(db_session,team_activity,roster):
    from datetime import datetime,timezone
    from app.models.enums import ActivityStatus
    from app.services.team_scheduler import recover_team_jobs,reconcile_team_job,sweep_team_registrations
    now = datetime.now(timezone.utc)
    team_activity.start_date = now-timedelta(hours=1)
    team_activity.registration_close = now-timedelta(hours=2)
    db_session.add(team_activity)
    await db_session.commit()
    early = now-timedelta(hours=3)
    first = await create(db_session,team_activity,roster[:2],clock=lambda:early)
    second = await create(db_session,team_activity,roster[2:4],clock=lambda:early)
    first = await mutate(db_session,team_activity,roster[0].user,first,'remove',TeamVersion(expected_version=first.version),target=roster[1].id,clock=lambda:early+timedelta(minutes=10))
    team_activity.status = ActivityStatus.COMPLETED
    db_session.add(team_activity)
    await db_session.commit()
    aid = team_activity.id
    await recover_team_jobs(db_session)
    await db_session.refresh(team_activity)
    assert team_activity.team_boundary_resolved_at
    # Fresh reads matter when another session reconciled the same identity map.
    state = (await db_session.exec(select(ActivityTeam).where(ActivityTeam.id==second.team_id).execution_options(populate_existing=True))).one()
    assert state.status=='CONFIRMED'
    await reconcile_team_job(aid)
    assert await sweep_team_registrations()==0
    assert len((await db_session.exec(select(TeamRegistrationEvent).where(TeamRegistrationEvent.event_type=='BOUNDARY_FINALIZED'))).all())==1


async def test_required_platform_applies_to_every_selected_member(db_session,team_activity,roster):
    from app.models.competition import CompetitionProfile
    from app.models.enums import PlatformType
    team_activity.required_platform_for_competition = PlatformType.HACKERRANK
    db_session.add(team_activity)
    await db_session.commit()
    with pytest.raises(ValidationError) as caught:
        await create(db_session,team_activity,roster[:2])
    assert caught.value.details['code']=='MEMBER_INELIGIBLE'
    for student in roster[:2]:
        db_session.add(CompetitionProfile(student_id=student.id,platform=PlatformType.HACKERRANK,handle=f'team-test-{student.id}'))
    await db_session.commit()
    assert (await create(db_session,team_activity,roster[:2])).status=='CONFIRMED'


async def test_blocks_checked_on_selection_not_retroactively_on_promotion(db_session,team_activity,roster):
    from app.models.block import BlockBatch,StudentBlock
    from datetime import datetime,timezone
    first = await create(db_session,team_activity,roster[:2])
    waiting = await create(db_session,team_activity,roster[2:4])
    batch = BlockBatch(organization_id=team_activity.org_id,reason='Private administrative reason',expires_at=datetime.now(timezone.utc)+timedelta(days=1))
    db_session.add(batch)
    await db_session.flush()
    for student in [roster[2],roster[4]]:
        db_session.add(StudentBlock(batch_id=batch.id,organization_id=team_activity.org_id,student_id=student.id))
    await db_session.commit()
    matches = await Service(db_session,roster[0].user).candidates(team_activity.id,roster[4].student_id,20)
    assert not matches.candidates[0].selectable
    assert 'Private administrative reason' not in matches.model_dump_json()
    with pytest.raises(ValidationError) as caught:
        await mutate(db_session,team_activity,roster[0].user,first,'add',TeamAddMembers(expected_version=first.version,student_ids=[roster[4].id]))
    assert caught.value.details['code']=='MEMBER_INELIGIBLE'
    assert 'Private administrative reason' not in caught.value.message
    await mutate(db_session,team_activity,roster[0].user,first,'withdraw',TeamVersion(expected_version=first.version))
    assert (await db_session.get(ActivityTeam,waiting.team_id)).status=='CONFIRMED'


@pytest.mark.parametrize('size',[2,4])
async def test_exact_size_bounds_include_leader_once(db_session,team_activity,roster,size):
    assert (await create(db_session,team_activity,roster[:size])).member_count==size


async def test_complete_waiting_repair_claims_free_slot_and_unlimited_capacity(db_session,team_activity,roster):
    first = await create(db_session,team_activity,roster[:2])
    waiting = await create(db_session,team_activity,roster[2:4])
    waiting = await mutate(db_session,team_activity,roster[2].user,waiting,'remove',TeamVersion(expected_version=waiting.version),target=roster[3].id)
    await mutate(db_session,team_activity,roster[0].user,first,'withdraw',TeamVersion(expected_version=first.version))
    repaired = await mutate(db_session,team_activity,roster[2].user,waiting,'add',TeamAddMembers(expected_version=waiting.version,student_ids=[roster[4].id]))
    assert repaired.status=='CONFIRMED'
    team_activity.max_teams=None
    team_activity.max_waitlisted_teams=None
    db_session.add(team_activity)
    await db_session.commit()
    other = await create(db_session,team_activity,[roster[0],roster[1]])
    assert other.status=='CONFIRMED'


async def test_http_errors_authority_and_typed_receipts(client,db_session,team_activity,roster,admin_user):
    from app.core.security import create_access_token
    from app.schemas.team_registration import TeamErrorResponse
    def headers(student,key):
        return {'Authorization':'Bearer '+create_access_token({'sub':student.user.id,'student_id':student.id}),'Idempotency-Key':key}
    url=f'/api/activities/{team_activity.id}/teams'
    body={'name':'Typed','member_student_ids':[s.id for s in roster[:2]]}
    malformed=await client.post(url,json={**body,'leader_student_id':roster[1].id},headers=headers(roster[0],'forged'))
    assert malformed.status_code==422
    missing_key=await client.post(url,json=body,headers={'Authorization':headers(roster[0],'unused')['Authorization']})
    assert missing_key.status_code==422
    first=await client.post(url,json=body,headers=headers(roster[0],'http-receipt'))
    assert first.status_code==201
    assert (await client.post(url,json=body,headers=headers(roster[0],'http-receipt'))).json()==first.json()
    mismatch=await client.post(url,json={**body,'name':'Different'},headers=headers(roster[0],'http-receipt'))
    assert mismatch.status_code==409
    assert TeamErrorResponse.model_validate(mismatch.json()).details['code']=='IDEMPOTENCY_KEY_REUSED'
    tid=first.json()['team_id']
    denied=await client.post(f'{url}/{tid}/admin-actions',json={'action':'cancel_team','reason':'Forged authority','expected_version':1},headers=headers(roster[1],'deny'))
    assert denied.status_code==403
    assert TeamErrorResponse.model_validate(denied.json()).details['code']=='TEAM_AUTHORITY_REQUIRED'
    hidden=await client.get(f'{url}/{tid}',headers=headers(roster[3],'read'))
    assert hidden.status_code==404
    assert TeamErrorResponse.model_validate(hidden.json()).details['code']=='TEAM_NOT_FOUND'
    # Students cannot enumerate administrative rosters or private audit reasons.
    assert (await client.get(url,headers=headers(roster[1],'list'))).status_code==403
    assert (await client.get(f'{url}/{tid}/events',headers=headers(roster[1],'events'))).status_code==403


async def test_reviewer_volunteer_and_other_president_cannot_override(db_session,team_activity,roster,admin_user):
    from app.models import Organization,OrganizationRole,SessionVolunteer
    from app.models.enums import OrgRole
    from tests.test_teams.test_schedule_and_release import seed_session
    first_session=await seed_session(db_session,team_activity)
    team_activity.reviewer_emails=[roster[2].user.email]
    org=Organization(name='Unrelated organization',created_by=admin_user.id)
    db_session.add(org)
    await db_session.flush()
    db_session.add(OrganizationRole(student_id=roster[3].id,org_id=org.id,role=OrgRole.PRESIDENT,is_active=True))
    db_session.add(SessionVolunteer(session_id=first_session.id,student_id=roster[4].id,assigned_by_user_id=admin_user.id))
    db_session.add(team_activity)
    await db_session.commit()
    team=await create(db_session,team_activity,roster[:2])
    for student in roster[2:5]:
        with pytest.raises(AuthorizationError):
            await mutate(db_session,team_activity,student.user,team,'admin',AdminCancel(action='cancel_team',reason='Not authorized',expected_version=team.version))
    db_session.add(OrganizationRole(student_id=roster[5].id,org_id=team_activity.org_id,role=OrgRole.PRESIDENT,is_active=True))
    await db_session.commit()
    result=await mutate(db_session,team_activity,roster[5].user,team,'admin',AdminCancel(action='cancel_team',reason='Owner intervention',expected_version=team.version))
    assert result.status=='CANCELLED'


async def test_disabled_flag_preserves_existing_membership_actions(db_session,team_activity,roster,monkeypatch):
    from app.core.config import settings
    team=await create(db_session,team_activity,roster[:2])
    monkeypatch.setattr(settings,'TEAM_REGISTRATION_ENABLED',False)
    result=await mutate(db_session,team_activity,roster[0].user,team,'withdraw',TeamVersion(expected_version=team.version))
    assert result.status=='WITHDRAWN'
    with pytest.raises(ValidationError) as caught:
        await create(db_session,team_activity,roster[2:4])
    assert caught.value.details['code']=='TEAM_REGISTRATION_DISABLED'


async def test_response_validation_failure_rolls_back_all_writes(db_session,team_activity,roster,monkeypatch):
    from pydantic import ValidationError as SchemaError
    from app.schemas.team_registration import TeamResponse
    async def invalid_response(*args,**kwargs):
        return TeamResponse.model_validate({})
    monkeypatch.setattr(Service,'command_response',invalid_response)
    with pytest.raises(SchemaError):
        await create(db_session,team_activity,roster[:2])
    assert not (await db_session.exec(select(ActivityTeam))).all()
    assert not (await db_session.exec(select(TeamRegistrationEvent))).all()
    assert not (await db_session.exec(select(TeamRegistrationRequest))).all()


async def test_http_infrastructure_errors_are_typed_and_redacted(client,db_session,team_activity,roster,monkeypatch):
    from app.core.security import create_access_token
    from sqlalchemy.exc import DBAPIError
    from app.schemas.team_registration import TeamErrorResponse
    async def unavailable(*args,**kwargs):
        raise DBAPIError('private_sql_marker',{},RuntimeError('private_sql_marker'),False)
    monkeypatch.setattr(Service,'_identity',unavailable)
    response=await client.get(f'/api/activities/{team_activity.id}/teams/me',headers={
        'Authorization':'Bearer '+create_access_token({'sub':roster[0].user.id,'student_id':roster[0].id})})
    assert response.status_code==503
    assert 'private_sql_marker' not in response.text
    details = TeamErrorResponse.model_validate(response.json()).details
    assert details['retriable'] and details['code'] == 'TEAM_SERVICE_UNAVAILABLE'


async def test_serialization_retry_refreshes_identity_and_clock(db_session,team_activity,roster):
    from sqlalchemy.exc import DBAPIError
    team=await create(db_session,team_activity,roster[:2])
    deadline=withdrawal_deadline(team_activity.start_date)
    times=iter([deadline-timedelta(microseconds=1),deadline+timedelta(microseconds=1)])
    service=Service(db_session,roster[0].user,clock=lambda:next(times))
    original=service._lock
    attempts=0
    class SerializationFailure(Exception):
        sqlstate='40001'
    async def transient(activity_id):
        nonlocal attempts
        attempts+=1
        await original(activity_id)
        if attempts==1:
            raise DBAPIError(None,None,SerializationFailure('serialization failure'),False)
    service._lock=transient
    aid=team_activity.id
    with pytest.raises(ConflictError) as caught:
        await service.command(aid,'withdraw',TeamVersion(expected_version=team.version),'retry-clock',path='/withdraw',team_id=team.team_id)
    assert caught.value.details['code']=='TEAM_VERSION_CONFLICT'
    assert attempts==2
    assert (await db_session.get(type(team_activity),aid)).team_boundary_effective_at==deadline
