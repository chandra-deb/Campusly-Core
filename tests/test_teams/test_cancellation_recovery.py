"""Administrative cancellation must remain usable when queue allocation fails."""
from datetime import datetime, timedelta, timezone

import pytest
from sqlmodel import select

from app.core.security import create_access_token
from app.exceptions import ConflictError
from app.models import Activity, ActivityRegistration
from app.models.team_registration import ActivityTeam, TeamRegistrationEvent, TeamRegistrationRequest
from app.schemas.team_registration import AdminCancel, TeamVersion
from app.services.attendance_service import AttendanceService
from app.services.team_registration_service import TeamRegistrationService as Service
from tests.test_teams.test_team_registration import create, mutate


async def broken_queue(session, activity, roster):
    now = datetime.now(timezone.utc)
    early = now - timedelta(minutes=40)
    confirmed = await create(session, activity, roster[:2], clock=lambda: early)
    waiting = await create(session, activity, roster[2:4], clock=lambda: early)
    healthy = await create(session, activity, roster[4:6], clock=lambda: early)
    await mutate(session, activity, roster[0].user, confirmed, 'remove',
        TeamVersion(expected_version=confirmed.version), target=roster[1].id, clock=lambda: early)
    roster[3].user.is_active = False
    session.add(roster[3].user)
    await session.commit()
    return now, confirmed, waiting, healthy


def headers(user, key):
    return {'Authorization': 'Bearer ' + create_access_token({'sub': user.id}),
            'Idempotency-Key': key}


@pytest.mark.parametrize('at_boundary', [False, True], ids=['grace-expiry', 'boundary'])
@pytest.mark.parametrize('cancel_activity', [False, True], ids=['cancel-team', 'cancel-activity'])
async def test_cancellation_recovers_failed_allocation(
    client, db_session, team_activity, roster, admin_user, monkeypatch, at_boundary, cancel_activity,
):
    now, confirmed, waiting, healthy = await broken_queue(db_session, team_activity, roster)
    if at_boundary:
        now = team_activity.start_date - timedelta(hours=1)

    async def decision_time(self):
        return now

    monkeypatch.setattr(Service, '_time', decision_time)
    from app.services import notification_service
    notifications = []
    monkeypatch.setattr(notification_service, 'notify_waitlist_promoted_background',
                        lambda sid, aid: notifications.append((sid, aid)))
    aid = team_activity.id
    if cancel_activity:
        url = f'/api/activities/{aid}/cancel'
        body = {'reason': 'Cancel the event while allocation needs repair'}
        event_kind = 'ADMIN_ACTIVITY_CANCELLED'
    else:
        url = f'/api/activities/{aid}/teams/{waiting.team_id}/admin-actions'
        body = {'action': 'cancel_team', 'expected_version': waiting.version,
                'reason': 'Remove the waiting team with an inactive member'}
        event_kind = 'ADMIN_CANCEL_TEAM'
    auth = headers(admin_user, 'recover-allocation')
    response = await client.post(url, json=body, headers=auth)
    assert response.status_code == 200, response.text
    assert response.json()['status'] == 'CANCELLED'
    events = (await db_session.exec(select(TeamRegistrationEvent).where(
        TeamRegistrationEvent.team_id == waiting.team_id,
        TeamRegistrationEvent.event_type == event_kind))).all()
    assert len(events) == 1 and events[0].reason == body['reason']
    assert events[0].is_administrative_override and events[0].actor_user_id == admin_user.id
    assert (await db_session.get(ActivityTeam, waiting.team_id)).status == 'CANCELLED'
    assert (await db_session.get(ActivityTeam, confirmed.team_id)).status == 'CANCELLED'
    expected_status = 'CANCELLED' if cancel_activity else 'CONFIRMED'
    assert (await db_session.get(ActivityTeam, healthy.team_id)).status == expected_status
    expected_notifications = [] if cancel_activity else [(s.id, aid) for s in roster[4:6]]
    assert notifications == expected_notifications
    assert not (await db_session.exec(select(ActivityRegistration).where(
        ActivityRegistration.team_id == waiting.team_id,
        ActivityRegistration.status == 'REGISTERED'))).all()

    # Reconciliation and attendance can use the repaired projections again.
    assert await AttendanceService.check_student_registration(db_session, roster[4].id, aid) == (not cancel_activity)
    if at_boundary and not cancel_activity:
        assert (await db_session.get(Activity, aid)).team_boundary_resolved_at is not None
    event_count = len((await db_session.exec(select(TeamRegistrationEvent))).all())
    replay = await client.post(url, json=body, headers=auth)
    assert replay.status_code == 200 and replay.json() == response.json()
    assert len((await db_session.exec(select(TeamRegistrationEvent))).all()) == event_count
    assert notifications == expected_notifications


@pytest.mark.parametrize('unauthorized', [False, True], ids=['stale-version', 'unauthorized'])
async def test_recovery_keeps_authority_version_and_atomicity(
    client, db_session, team_activity, roster, admin_user, monkeypatch, unauthorized,
):
    now, confirmed, waiting, healthy = await broken_queue(db_session, team_activity, roster)

    async def decision_time(self):
        return now

    monkeypatch.setattr(Service, '_time', decision_time)
    events_before = len((await db_session.exec(select(TeamRegistrationEvent))).all())
    receipts_before = len((await db_session.exec(select(TeamRegistrationRequest))).all())
    response = await client.post(
        f'/api/activities/{team_activity.id}/teams/{waiting.team_id}/admin-actions',
        json={'action': 'cancel_team', 'expected_version': waiting.version + 1,
              'reason': 'Attempt recovery'},
        headers=headers(roster[6].user if unauthorized else admin_user, 'rejected-recovery'),
    )
    assert response.status_code == (403 if unauthorized else 409), response.text
    assert response.json()['details']['code'] == ('TEAM_AUTHORITY_REQUIRED' if unauthorized else 'TEAM_VERSION_CONFLICT')
    assert (await db_session.get(ActivityTeam, confirmed.team_id)).status == 'GRACE'
    assert (await db_session.get(ActivityTeam, waiting.team_id)).status == 'WAITLISTED'
    assert (await db_session.get(ActivityTeam, healthy.team_id)).status == 'WAITLISTED'
    assert len((await db_session.exec(select(TeamRegistrationEvent))).all()) == events_before
    assert len((await db_session.exec(select(TeamRegistrationRequest))).all()) == receipts_before


async def test_can_cancel_multiple_broken_candidates_one_at_a_time(db_session, team_activity, roster, admin_user):
    now, confirmed, waiting, second = await broken_queue(db_session, team_activity, roster)
    healthy = await create(db_session, team_activity, roster[6:8], clock=lambda: now - timedelta(minutes=35))
    roster[5].user.is_active = False
    db_session.add(roster[5].user)
    await db_session.commit()
    for team in (waiting, second):
        response = await mutate(db_session, team_activity, admin_user, team, 'admin',
            AdminCancel(action='cancel_team', expected_version=team.version, reason='Repair inactive waiting roster'),
            clock=lambda: now)
        assert response.status == 'CANCELLED'
        if team is waiting:
            # Recovery is restricted to cancellation; reads must not authorize
            # attendance while another invalid allocation is still unresolved.
            aid = team_activity.id
            with pytest.raises(ConflictError) as caught:
                await Service.current(aid, clock=lambda: now)
            assert caught.value.details['code'] == 'TEAM_PROJECTION_CONFLICT'
    assert (await db_session.get(ActivityTeam, confirmed.team_id)).status == 'CANCELLED'
    assert (await db_session.get(ActivityTeam, healthy.team_id)).status == 'CONFIRMED'


@pytest.mark.parametrize('cancel_activity,inactive_member', [(False, True), (True, True), (True, False)],
                         ids=['cancel-team-incident', 'cancel-activity-incident', 'cancel-activity-healthy-queue'])
async def test_failed_allocation_does_not_leak_promotions_or_notifications(
    client, db_session, team_activity, roster, admin_user, monkeypatch, cancel_activity, inactive_member,
):
    now = datetime.now(timezone.utc)
    early = now - timedelta(minutes=40)
    team_activity.max_teams = 2
    db_session.add(team_activity)
    await db_session.commit()
    first = await create(db_session, team_activity, roster[:2], clock=lambda: early)
    second = await create(db_session, team_activity, roster[2:4], clock=lambda: early)
    healthy = await create(db_session, team_activity, roster[4:6], clock=lambda: early)
    broken = await create(db_session, team_activity, roster[6:8], clock=lambda: early)
    for team, leader, departing in ((first, roster[0], roster[1]), (second, roster[2], roster[3])):
        await mutate(db_session, team_activity, leader.user, team, 'remove',
            TeamVersion(expected_version=team.version), target=departing.id, clock=lambda: early)
    roster[7].user.is_active = not inactive_member
    db_session.add(roster[7].user)
    await db_session.commit()

    async def decision_time(self):
        return now

    monkeypatch.setattr(Service, '_time', decision_time)
    from app.services import notification_service
    notifications = []
    monkeypatch.setattr(notification_service, 'notify_waitlist_promoted_background',
                        lambda sid, aid: notifications.append((sid, aid)))
    aid = team_activity.id
    url = f'/api/activities/{aid}/cancel' if cancel_activity else f'/api/activities/{aid}/teams/{broken.team_id}/admin-actions'
    body = {'reason': 'Repair the failed allocation'}
    if not cancel_activity:
        body.update(action='cancel_team', expected_version=broken.version)
    response = await client.post(url, json=body, headers=headers(admin_user, 'partial-allocation'))
    assert response.status_code == 200, response.text
    promotions = (await db_session.exec(select(TeamRegistrationEvent).where(
        TeamRegistrationEvent.event_type == 'PROMOTED'))).all()
    assert [event.team_id for event in promotions] == ([] if cancel_activity else [healthy.team_id])
    assert notifications == ([] if cancel_activity else [(s.id, aid) for s in roster[4:6]])
