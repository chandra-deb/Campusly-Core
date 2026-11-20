"""Remaining release-review gaps: stale timers and individual HTTP paths."""
from datetime import datetime, timedelta, timezone

from sqlmodel import select, func

from app.core.security import create_access_token
from app.models.team_registration import ActivityTeam, TeamRegistrationEvent
from app.schemas.team_registration import TeamVersion
from app.services.registration_policy import withdrawal_deadline
from app.services.team_registration_service import ensure_team_registration_current
from app.services.team_scheduler import reconcile_team_job
from tests.test_teams.test_team_registration import create, mutate


def auth(user, student_id):
    return {'Authorization': 'Bearer ' + create_access_token(
        {'sub': user.id, 'student_id': student_id})}


async def test_stale_grace_timer_after_boundary_is_noop(db_session, team_activity, roster):
    now = datetime.now(timezone.utc)
    team = await create(db_session, team_activity, roster[:3], clock=lambda: now)
    # Dropping below team_size_min (2) puts the team into GRACE.
    team = await mutate(db_session, team_activity, roster[0].user, team, 'remove',
                        TeamVersion(expected_version=team.version), target=roster[2].id,
                        clock=lambda: now)
    team = await mutate(db_session, team_activity, roster[0].user, team, 'remove',
                        TeamVersion(expected_version=team.version), target=roster[1].id,
                        clock=lambda: now)
    assert team.status == 'GRACE'
    team_row = (await db_session.exec(select(ActivityTeam)
        .where(ActivityTeam.id == team.team_id))).one()
    stale_deadline, stale_version = team_row.grace_expires_at, team_row.version
    deadline = withdrawal_deadline(team_activity.start_date)
    await ensure_team_registration_current(db_session, team_activity.id, clock=lambda: deadline)

    async def status():
        stmt = select(ActivityTeam).where(ActivityTeam.id == team.team_id).execution_options(
            populate_existing=True)
        return (await db_session.exec(stmt)).one().status

    before = await status()
    events_before = (await db_session.exec(select(func.count(TeamRegistrationEvent.id))
        .where(TeamRegistrationEvent.activity_id == team_activity.id))).one()

    # A grace timer delivered after boundary finalization must not revoke or
    # resurrect a team; the boundary marker makes it a no-op.
    await reconcile_team_job(team_activity.id, team_id=team.team_id,
                             expected_deadline=stale_deadline, expected_version=stale_version)
    assert await status() == before
    events_after = (await db_session.exec(select(func.count(TeamRegistrationEvent.id))
        .where(TeamRegistrationEvent.activity_id == team_activity.id))).one()
    assert events_after == events_before


async def test_individual_http_register_rejected_on_team_activity(client, db_session, team_activity, roster):
    response = await client.post(f'/api/activities/{team_activity.id}/register',
                                 headers=auth(roster[0].user, roster[0].id))
    assert response.status_code == 400
    assert response.json()['details']['code'] == 'TEAM_REGISTRATION_REQUIRED'
