"""Recoverable team timers; PostgreSQL reconciliation remains authoritative."""
import logging
from datetime import datetime, timedelta, timezone
from sqlalchemy import or_, exists
from sqlmodel import select
from app.core.database import async_session_maker
from app.core.constants import WITHDRAWAL_LOCKDOWN_HOURS
from app.core.scheduler import scheduler
from app.models import Activity
from app.models.team_registration import ActivityTeam, ACTIVE_TEAM_STATUSES
from app.services.registration_policy import withdrawal_deadline

logger = logging.getLogger(__name__)


async def reconcile_team_job(activity_id, team_id=None, expected_deadline=None, expected_version=None, retry_attempt=0):
    from app.services.team_registration_service import TeamRegistrationService
    try:
        async with async_session_maker() as session:
            service = TeamRegistrationService(session)
            await service._lock(activity_id)
            if team_id is not None:
                team = next((t for t in service.teams if t.id == team_id), None)
                if not team or team.status != 'GRACE' or team.grace_expires_at != expected_deadline or (expected_version is not None and team.version != expected_version):
                    await session.rollback()
                    return
            await service.reconcile()
            await session.commit()
            await service.after_commit(activity_id)
    except Exception:
        logger.exception('Team reconciliation failed activity=%s', activity_id)
        if scheduler.running and retry_attempt < 3 and not scheduler.get_job(f'team_retry_{activity_id}'):
            scheduler.add_job(reconcile_team_job, 'date', run_date=datetime.now(timezone.utc)+timedelta(seconds=min(15 * 2**retry_attempt, 60)),
                id=f'team_retry_{activity_id}', args=[activity_id, None, None, None, retry_attempt+1], replace_existing=True, misfire_grace_time=None)
        raise


async def schedule_team_activity(activity_id):
    if not scheduler.running:
        return
    async with async_session_maker() as session:
        activity = await session.get(Activity, activity_id)
        if not activity or activity.registration_mode != 'TEAM':
            return
        boundary_id = f'team_boundary_{activity_id}'
        if activity.status != 'DRAFT' and activity.status != 'CANCELLED' and not activity.team_boundary_resolved_at:
            deadline = withdrawal_deadline(activity.start_date)
            if deadline:
                scheduler.add_job(reconcile_team_job, 'date', run_date=max(deadline, datetime.now(timezone.utc)),
                    id=boundary_id, args=[activity_id], replace_existing=True, misfire_grace_time=None)
        elif scheduler.get_job(boundary_id):
            scheduler.remove_job(boundary_id)
        teams = (await session.exec(select(ActivityTeam).where(ActivityTeam.activity_id == activity_id))).all()
        for team in teams:
            job_id = f'team_grace_{team.id}'
            if team.status == 'GRACE' and team.grace_expires_at and not activity.team_boundary_resolved_at:
                scheduler.add_job(reconcile_team_job, 'date', run_date=max(team.grace_expires_at, datetime.now(timezone.utc)),
                    id=job_id, args=[activity_id, team.id, team.grace_expires_at, team.version],
                    replace_existing=True, misfire_grace_time=None)
            elif scheduler.get_job(job_id):
                scheduler.remove_job(job_id)


async def sweep_team_registrations(batch_size=100):
    now = datetime.now(timezone.utc)
    async with async_session_maker() as session:
        due_grace = exists(select(ActivityTeam.id).where(ActivityTeam.activity_id == Activity.id,
            ActivityTeam.status == 'GRACE', ActivityTeam.grace_expires_at <= now))
        cancel_cleanup = (Activity.status == 'CANCELLED') & exists(select(ActivityTeam.id).where(
            ActivityTeam.activity_id == Activity.id, ActivityTeam.status.in_(ACTIVE_TEAM_STATUSES)))
        ids = (await session.exec(select(Activity.id).where(Activity.registration_mode == 'TEAM',
            Activity.status != 'DRAFT', or_(due_grace, cancel_cleanup,
                (Activity.status != "CANCELLED") & (Activity.team_boundary_resolved_at.is_(None)) & (Activity.start_date <= now+timedelta(hours=WITHDRAWAL_LOCKDOWN_HOURS))))
            .order_by(Activity.start_date, Activity.id).limit(batch_size))).all()
    for activity_id in ids:
        try:
            await reconcile_team_job(activity_id)
        except Exception:
            # Isolate a corrupt activity so later activities can still recover.
            logger.exception('Team sweep will retry activity=%s', activity_id)
    return len(ids)


async def recover_team_jobs(session):
    ids = (await session.exec(select(Activity.id).where(Activity.registration_mode == 'TEAM',
        Activity.status != 'DRAFT'))).all()
    for activity_id in ids:
        await schedule_team_activity(activity_id)
    if scheduler.running:
        scheduler.add_job(sweep_team_registrations, 'interval', seconds=30, id='team_reconciliation_sweep',
            replace_existing=True, coalesce=True, max_instances=1)
    await sweep_team_registrations()
    return len(ids)
