"""
Scheduler service - Background job scheduling and execution logic.

Handles:
- Scheduling waitlist expiration when activity is published
- Executing waitlist expiration at registration_close time
- Re-scheduling pending expirations on server restart

Design Decisions:
- Jobs run in background thread but use async for DB operations
- Job ID format: waitlist_expire_{activity_id} for easy identification
- All times in UTC for consistency
- Idempotent expiration (safe to run multiple times)
"""
import asyncio
from datetime import datetime, timezone
from typing import Optional

from sqlmodel import select, update
from sqlmodel.ext.asyncio.session import AsyncSession
from apscheduler.triggers.date import DateTrigger

from app.core.scheduler import scheduler
from app.core.database import async_session_maker
from app.models.activity import Activity
from app.models.registration_waitlist import RegistrationWaitlist
from app.models.enums import ActivityStatus, WaitlistStatus
from app.utils.datetime_utils import ensure_timezone_aware


def get_waitlist_expiration_job_id(activity_id: int) -> str:
    """
    Generate consistent job ID for waitlist expiration.
    
    Args:
        activity_id: The activity's ID
        
    Returns:
        Job ID string: waitlist_expire_{activity_id}
    """
    return f"waitlist_expire_{activity_id}"


def schedule_waitlist_expiration(
    activity_id: int,
    registration_close: datetime
) -> Optional[str]:
    """
    Schedule a job to expire waitlist entries when registration closes.
    
    This is called when an activity is published. The job will run at
    exactly registration_close time and mark all WAITING entries as EXPIRED.
    
    Args:
        activity_id: The activity to schedule expiration for
        registration_close: When the registration period ends (UTC)
        
    Returns:
        Job ID if scheduled, None if registration_close is in the past
        
    Example:
        # In publish_activity():
        schedule_waitlist_expiration(activity.id, activity.registration_close)
    """
    job_id = get_waitlist_expiration_job_id(activity_id)
    
    # Ensure registration_close is timezone-aware (UTC)
    registration_close = ensure_timezone_aware(registration_close)
    if registration_close is None:
        return None
    
    # Don't schedule if already in the past
    now = datetime.now(timezone.utc)
    if registration_close <= now:
        print(f"⚠️ Skipping job {job_id}: registration_close {registration_close} is in the past")
        return None
    
    # Remove existing job if any (shouldn't happen, but defensive)
    existing_job = scheduler.get_job(job_id)
    if existing_job:
        scheduler.remove_job(job_id)
        print(f"🔄 Removed existing job {job_id}")
    
    # Schedule the job
    scheduler.add_job(
        func=_run_expire_waitlist,
        trigger=DateTrigger(run_date=registration_close, timezone=timezone.utc),
        id=job_id,
        args=[activity_id],
        name=f"Expire waitlist for activity {activity_id}",
        replace_existing=True,
    )
    
    print(f"📅 Scheduled {job_id} to run at {registration_close}")
    return job_id


def cancel_waitlist_expiration(activity_id: int) -> bool:
    """
    Cancel a scheduled waitlist expiration job.
    
    Use this if an activity is cancelled before registration_close.
    
    Args:
        activity_id: The activity whose job to cancel
        
    Returns:
        True if job was found and removed, False otherwise
    """
    job_id = get_waitlist_expiration_job_id(activity_id)
    existing_job = scheduler.get_job(job_id)
    
    if existing_job:
        scheduler.remove_job(job_id)
        print(f"🚫 Cancelled job {job_id}")
        return True
    
    return False


def _run_expire_waitlist(activity_id: int) -> None:
    """
    Wrapper to run the async expiration function from sync APScheduler context.
    
    APScheduler's ThreadPoolExecutor runs sync functions. This wrapper
    creates an event loop to run our async database operations.
    
    Args:
        activity_id: The activity whose waitlist entries to expire
    """
    print(f"⏰ Job triggered: expire_waitlist_for_activity({activity_id})")
    
    # Run async function in a new event loop
    # This is necessary because APScheduler's ThreadPoolExecutor is sync
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        loop.run_until_complete(expire_waitlist_for_activity(activity_id))
    finally:
        loop.close()


async def expire_waitlist_for_activity(activity_id: int) -> int:
    """
    Expire all WAITING waitlist entries for an activity.
    
    This is the actual job that runs at registration_close time.
    It updates all WAITING entries to EXPIRED status.
    
    Args:
        activity_id: The activity whose waitlist entries to expire
        
    Returns:
        Number of entries expired
        
    Note:
        This operation is idempotent - running it multiple times is safe.
        Only entries with status=WAITING are affected.
    """
    async with async_session_maker() as session:
        # Use bulk update for efficiency
        stmt = (
            update(RegistrationWaitlist)
            .where(RegistrationWaitlist.activity_id == activity_id)  # type: ignore[arg-type]
            .where(RegistrationWaitlist.status == WaitlistStatus.WAITING)  # type: ignore[arg-type]
            .values(status=WaitlistStatus.EXPIRED)
        )
        
        result = await session.exec(stmt)
        await session.commit()
        
        expired_count = result.rowcount if result.rowcount else 0  # type: ignore[union-attr]
        print(f"✅ Expired {expired_count} waitlist entries for activity {activity_id}")
        
        # TODO: Future enhancement - send notifications to affected students
        # await notify_expired_waitlist_students(session, activity_id)
        
        return expired_count


async def reschedule_all_pending_expirations(session: AsyncSession) -> int:
    """
    Re-schedule all pending waitlist expirations on server startup.
    
    Since APScheduler uses in-memory jobstore, all jobs are lost on restart.
    This function queries the database for all PUBLISHED activities where
    registration_close is still in the future, and re-schedules their
    expiration jobs.
    
    Args:
        session: Database session
        
    Returns:
        Number of jobs scheduled
        
    Called from:
        app/main.py on application startup
    """
    now = datetime.now(timezone.utc)
    
    # Find all PUBLISHED activities with registration_close in the future
    # Only select activities that have a registration_close set
    stmt = (
        select(Activity)
        .where(Activity.status == ActivityStatus.PUBLISHED)  # type: ignore[arg-type]
        .where(Activity.registration_close.isnot(None))  # type: ignore[union-attr]
        .where(Activity.registration_close > now)  # type: ignore[arg-type]
    )
    
    result = await session.exec(stmt)
    activities = result.all()
    
    scheduled_count = 0
    for activity in activities:
        assert activity.id is not None, "Activity must have an ID"
        assert activity.registration_close is not None, "Published activity must have registration_close"
        
        job_id = schedule_waitlist_expiration(
            activity_id=activity.id,
            registration_close=activity.registration_close
        )
        
        if job_id:
            scheduled_count += 1
    
    print(f"🔄 Re-scheduled {scheduled_count} pending waitlist expirations on startup")
    return scheduled_count
