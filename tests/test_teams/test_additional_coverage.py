"""Coverage for backlog 8.3 error branches, additive read hooks, and dispatch order."""
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlmodel import select

from app.exceptions import ConflictError, ServiceUnavailableError, ValidationError
from app.models import Activity, ActivityRegistration, User
from app.models.enums import ActivityStatus, RegistrationStatus
from app.models.team_registration import ActivityTeam, TeamRegistrationRequest
from app.schemas.team_registration import (AdminReinstate, AdminReplaceLeader,
    TeamCreate, TeamVersion)
from app.services.team_registration_service import (TeamRegistrationService as Service,
    ensure_team_registration_current)
from tests.test_teams.test_team_registration import create, mutate


async def test_capacity_full_when_waitlist_disabled(db_session, team_activity, roster):
    team_activity.has_waitlist = False
    team_activity.max_waitlisted_teams = None
    db_session.add(team_activity)
    await db_session.commit()
    await create(db_session, team_activity, roster[:2])
    with pytest.raises(ConflictError) as caught:
        await Service(db_session, roster[2].user).command(team_activity.id, 'create',
            TeamCreate(name='Second', member_student_ids=[roster[2].id, roster[3].id]),
            'no-waitlist-key', path=f'/api/activities/{team_activity.id}/teams')
    assert caught.value.details['code'] == 'TEAM_CAPACITY_FULL'
    assert len((await db_session.exec(select(ActivityTeam))).all()) == 1


async def test_leader_ordinary_leave_is_rejected(db_session, team_activity, roster):
    team = await create(db_session, team_activity, roster[:2])
    with pytest.raises(ValidationError) as caught:
        await mutate(db_session, team_activity, roster[0].user, team, 'leave',
                     TeamVersion(expected_version=team.version))
    assert caught.value.details['code'] == 'LEADER_MUST_WITHDRAW_TEAM'
    assert (await db_session.get(ActivityTeam, team.team_id)).status == 'CONFIRMED'


async def test_mutation_on_ended_team_is_not_active(db_session, team_activity, roster, admin_user):
    team = await create(db_session, team_activity, roster[:2])
    ended = await mutate(db_session, team_activity, roster[0].user, team, 'withdraw',
                         TeamVersion(expected_version=team.version))
    # A former member cannot reach the team at all; an administrator can, and
    # their correction must be rejected as TEAM_NOT_ACTIVE.
    with pytest.raises(ConflictError) as caught:
        await mutate(db_session, team_activity, admin_user, ended, 'admin',
            AdminReplaceLeader(action='replace_leader', reason='Correct ended team',
                expected_version=ended.version, leader_student_id=roster[0].id))
    assert caught.value.details['code'] == 'TEAM_NOT_ACTIVE'


async def test_reinstate_of_active_team_is_rejected(db_session, team_activity, roster, admin_user):
    team = await create(db_session, team_activity, roster[:2])
    with pytest.raises(ConflictError) as caught:
        await mutate(db_session, team_activity, admin_user, team, 'admin',
            AdminReinstate(action='reinstate_team', reason='Already active',
                expected_version=team.version,
                member_student_ids=[roster[0].id, roster[1].id], leader_student_id=roster[0].id))
    assert caught.value.details['code'] == 'TEAM_ALREADY_ACTIVE'


async def test_replace_leader_with_same_student_is_no_change(db_session, team_activity, roster, admin_user):
    team = await create(db_session, team_activity, roster[:2])
    with pytest.raises(ValidationError) as caught:
        await mutate(db_session, team_activity, admin_user, team, 'admin',
            AdminReplaceLeader(action='replace_leader', reason='No-op correction',
                expected_version=team.version, leader_student_id=roster[0].id,
                remove_old_leader=False))
    assert caught.value.details['code'] == 'TEAM_NO_CHANGE'


async def test_blank_idempotency_key_is_rejected(db_session, team_activity, roster):
    with pytest.raises(ValidationError) as caught:
        await create(db_session, team_activity, roster[:2], key='   ')
    assert caught.value.details['code'] == 'IDEMPOTENCY_KEY_REQUIRED'
    assert not (await db_session.exec(select(ActivityTeam))).all()


async def test_team_command_on_individual_activity_requires_team_mode(db_session, published_activity, roster):
    with pytest.raises(ValidationError) as caught:
        await Service(db_session, roster[0].user).command(published_activity.id, 'create',
            TeamCreate(name='Nope', member_student_ids=[roster[0].id, roster[1].id]),
            'wrong-mode', path=f'/api/activities/{published_activity.id}/teams')
    assert caught.value.details['code'] == 'TEAM_MODE_REQUIRED'


@pytest.mark.parametrize('sqlstate', ['55P03', '57014'])
async def test_lock_timeout_and_query_cancel_are_retriable(db_session, team_activity, roster,
                                                           monkeypatch, sqlstate):
    class Interrupted(Exception):
        pass
    Interrupted.sqlstate = sqlstate

    async def locked(*args, **kwargs):
        raise DBAPIError('SELECT ... FOR UPDATE', {}, Interrupted('lock unavailable'), False)
    monkeypatch.setattr(Service, '_lock', locked)
    with pytest.raises(ConflictError) as caught:
        await Service(db_session, roster[0].user).command(team_activity.id, 'create',
            TeamCreate(name='Retry', member_student_ids=[roster[0].id, roster[1].id]),
            'retry-key', path=f'/api/activities/{team_activity.id}/teams')
    assert caught.value.details == {'code': 'TEAM_RETRY_REQUIRED', 'retriable': True}


async def test_integrity_error_becomes_membership_conflict(db_session, team_activity, roster, monkeypatch):
    async def broken_add(*args, **kwargs):
        raise IntegrityError('INSERT INTO activity_team_memberships', {}, Exception('duplicate key'))
    monkeypatch.setattr(Service, '_add', broken_add)
    with pytest.raises(ConflictError) as caught:
        await create(db_session, team_activity, roster[:2])
    assert caught.value.details['code'] == 'TEAM_MEMBERSHIP_CONFLICT'
    assert caught.value.details['refetch'] is True
    assert not (await db_session.exec(select(ActivityTeam))).all()


async def test_reconciliation_database_failure_is_retriable(db_session, team_activity, monkeypatch):
    # A cancelled activity guarantees the read hook has reconciliation work,
    # so it reaches reconcile() rather than returning from the fast pre-check.
    team_activity.status = ActivityStatus.CANCELLED
    db_session.add(team_activity)
    await db_session.commit()

    async def broken(*args, **kwargs):
        raise DBAPIError('reconcile', {}, RuntimeError('database unavailable'), False)
    monkeypatch.setattr(Service, 'reconcile', broken)
    with pytest.raises(ServiceUnavailableError) as caught:
        await ensure_team_registration_current(db_session, team_activity.id)
    assert caught.value.details == {'code': 'TEAM_RECONCILIATION_UNAVAILABLE', 'retriable': True}


async def test_attendance_read_reconciles_and_refreshes_caller_projection(db_session, team_activity, roster):
    from app.services.attendance_service import AttendanceService
    now = datetime.now(timezone.utc)
    early = now - timedelta(minutes=40)
    confirmed = await create(db_session, team_activity, roster[:2], clock=lambda: early)
    waiting = await create(db_session, team_activity, roster[2:4], clock=lambda: early)
    team = await mutate(db_session, team_activity, roster[0].user, confirmed, 'remove',
        TeamVersion(expected_version=confirmed.version), target=roster[1].id,
        clock=lambda: early + timedelta(minutes=1))
    assert team.status == 'GRACE'
    persisted = await db_session.get(ActivityTeam, team.team_id)
    persisted.grace_expires_at = now - timedelta(minutes=1)
    db_session.add(persisted)
    await db_session.commit()
    # The attendance read calls the additive hook and must observe its commit.
    assert await AttendanceService.check_student_registration(db_session, roster[2].id, team_activity.id)
    assert not await AttendanceService.check_student_registration(db_session, roster[1].id, team_activity.id)
    promoted = (await db_session.exec(select(ActivityTeam).where(ActivityTeam.id == waiting.team_id)
        .execution_options(populate_existing=True))).one()
    assert promoted.status == 'CONFIRMED'
    registrations = (await db_session.exec(select(ActivityRegistration).where(
        ActivityRegistration.team_id == waiting.team_id,
        ActivityRegistration.status == RegistrationStatus.REGISTERED))).all()
    assert {r.student_id for r in registrations} == {roster[2].id, roster[3].id}


async def test_team_listing_pagination_by_cursor(client, db_session, team_activity, roster, admin_user):
    from app.core.security import create_access_token
    for start in (0, 2, 4, 6):
        await create(db_session, team_activity, roster[start:start + 2])
    headers = {'Authorization': 'Bearer ' + create_access_token({'sub': admin_user.id})}
    url = f'/api/activities/{team_activity.id}/teams'
    seen, cursor = [], 0
    for page in range(4):
        response = await client.get(url, params={'limit': 1, 'cursor': cursor}, headers=headers)
        assert response.status_code == 200, response.text
        body = response.json()
        assert len(body['teams']) == 1
        seen.append(body['teams'][0]['team_id'])
        cursor = body['next_cursor']
        assert (cursor is not None) == (page < 3)
    assert len(set(seen)) == 4
    filtered = await client.get(url, params={'status': 'CONFIRMED'}, headers=headers)
    assert filtered.status_code == 200, filtered.text
    assert [t['status'] for t in filtered.json()['teams']] == ['CONFIRMED']


async def test_promotion_notification_dispatched_only_after_commit(db_session, team_activity, roster,
                                                                   monkeypatch):
    from app.services import notification_service
    dispatched = []

    def spy(student_id, activity_id):
        dispatched.append((student_id, activity_id, db_session.in_transaction()))
    monkeypatch.setattr(notification_service, 'notify_waitlist_promoted_background', spy)
    confirmed = await create(db_session, team_activity, roster[:2])
    await create(db_session, team_activity, roster[2:4])
    await mutate(db_session, team_activity, roster[0].user, confirmed, 'withdraw',
                 TeamVersion(expected_version=confirmed.version))
    assert {(sid, aid) for sid, aid, _ in dispatched} == {
        (roster[2].id, team_activity.id), (roster[3].id, team_activity.id)}
    assert dispatched and all(not in_transaction for _, _, in_transaction in dispatched)


async def test_read_hook_cannot_run_under_callers_row_lock(db_session, team_activity, roster):
    now = datetime.now(timezone.utc)
    early = now - timedelta(minutes=45)
    aid = team_activity.id
    team = await create(db_session, team_activity, roster[:2], clock=lambda: early)
    team = await mutate(db_session, team_activity, roster[0].user, team, 'remove',
        TeamVersion(expected_version=team.version), target=roster[1].id, clock=lambda: early)
    persisted = await db_session.get(ActivityTeam, team.team_id)
    persisted.grace_expires_at = now - timedelta(minutes=1)
    db_session.add(persisted)
    await db_session.commit()
    # Violating the rule that the hook runs before any caller row lock yields a
    # retriable 503 rather than a silent stale read or a hung request.
    await db_session.exec(select(Activity).where(Activity.id == aid).with_for_update())
    with pytest.raises(ServiceUnavailableError) as caught:
        await ensure_team_registration_current(db_session, aid)
    assert caught.value.details == {'code': 'TEAM_RECONCILIATION_UNAVAILABLE', 'retriable': True}
    await db_session.rollback()
    # Once the caller releases the lock the same hook reconciles successfully.
    await ensure_team_registration_current(db_session, aid)
    saved = (await db_session.exec(select(ActivityTeam).where(ActivityTeam.id == team.team_id)
        .execution_options(populate_existing=True))).one()
    assert saved.status == 'CANCELLED'


async def test_idempotency_key_whitespace_is_normalized(db_session, team_activity, roster):
    first = await create(db_session, team_activity, roster[:2], key='  padded-key  ')
    replay = await create(db_session, team_activity, roster[:2], key='padded-key')
    assert replay.model_dump() == first.model_dump()
    receipts = (await db_session.exec(select(TeamRegistrationRequest).where(
        TeamRegistrationRequest.activity_id == team_activity.id))).all()
    assert len(receipts) == 1
