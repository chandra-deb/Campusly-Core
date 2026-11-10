"""Academic-only scheduling and restart/retry recovery on existing APScheduler."""
import logging
from datetime import datetime, timezone

from sqlmodel import select, func
from sqlalchemy import or_, exists

from app.core.database import async_session_maker
from app.core.scheduler import scheduler
from app.models.activity import Activity
from app.models.academic_priority_application import AcademicPriorityApplication as Application
from app.models.enums import ActivityStatus, WaitlistStatus
from app.services.academic_priority_service import AcademicPriorityService
from app.utils.datetime_utils import ensure_timezone_aware as aware

logger = logging.getLogger(__name__)


async def finalize_academic_registrations(activity_id: int) -> dict:
    async with async_session_maker() as session:
        return await AcademicPriorityService.finalize(session, activity_id)


def schedule_academic_finalization(activity_id: int, registration_close: datetime):
    scheduler.add_job(
        finalize_academic_registrations, trigger="date", run_date=aware(registration_close),
        args=[activity_id], id=f"academic_priority_finalize_{activity_id}",
        replace_existing=True, misfire_grace_time=None,
    )


async def expire_academic_waitlist(session, activity_id: int) -> int:
    activity = await AcademicPriorityService.lock_activity(session, activity_id)
    deadline = AcademicPriorityService.deadline(activity)
    if deadline is None or datetime.now(timezone.utc) < deadline:
        await session.commit()
        return 0
    queue = await AcademicPriorityService.waiting(session, activity_id)
    for entry, application in queue:
        entry.status = WaitlistStatus.EXPIRED
        application.status = "EXPIRED"
        session.add(entry)
        session.add(application)
    await session.commit()
    return len(queue)


async def sweep_academic_allocations():
    """Each activity commits independently; one failure is retried next minute."""
    async with async_session_maker() as session:
        activities = (await session.exec(select(Activity.id).where(
            Activity.status.in_([ActivityStatus.PUBLISHED, ActivityStatus.ACTIVE]),
            func.json_array_length(Activity.priority_academic_levels) > 0,
            Activity.registration_close <= datetime.now(timezone.utc),
            or_(Activity.academic_priority_finalized_at.is_(None), exists().where(
                Application.activity_id == Activity.id, Application.status == "WAITLISTED")),
        ))).all()
    for activity_id in activities:
        try:
            await finalize_academic_registrations(activity_id)
            async with async_session_maker() as session:
                await expire_academic_waitlist(session, activity_id)
        except Exception:
            logger.exception("Academic allocation recovery failed for activity %s; will retry", activity_id)


def schedule_academic_recovery():
    scheduler.add_job(
        sweep_academic_allocations, trigger="interval", seconds=60,
        id="academic_priority_recovery", replace_existing=True, max_instances=1, coalesce=True,
        next_run_time=datetime.now(timezone.utc),
    )
