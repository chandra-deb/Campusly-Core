"""
Scheduler service - Background job scheduling and execution logic.

Handles:
- Scheduling waitlist expiration when activity is published
- Executing waitlist expiration 1 hour before activity starts
- Re-scheduling pending expirations on server restart

Design Decisions:
- Jobs run in background thread but use async for DB operations
- Job ID format: waitlist_expire_{activity_id} for easy identification
- All times in UTC for consistency
- Idempotent expiration (safe to run multiple times)
"""
import asyncio
from datetime import datetime, timezone, timedelta
from typing import Optional

from sqlmodel import select, update
from sqlmodel.ext.asyncio.session import AsyncSession
from apscheduler.triggers.date import DateTrigger

from app.core.scheduler import scheduler
from app.core.database import async_session_maker
from app.core.constants import WITHDRAWAL_LOCKDOWN_HOURS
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
    activity_start: datetime
) -> Optional[str]:
    """
    Schedule a job to expire waitlist entries before activity starts.
    
    This is called when an activity is published. The job will run at
    (activity_start - WITHDRAWAL_LOCKDOWN_HOURS) and mark all WAITING entries as EXPIRED.
    
    Args:
        activity_id: The activity to schedule expiration for
        activity_start: When the activity starts (UTC)
        
    Returns:
        Job ID if scheduled, None if trigger time is in the past
        
    Example:
        # In publish_activity():
        schedule_waitlist_expiration(activity.id, activity.start_date)
    """
    job_id = get_waitlist_expiration_job_id(activity_id)
    
    # Ensure activity_start is timezone-aware (UTC)
    activity_start = ensure_timezone_aware(activity_start)
    if activity_start is None:
        return None
    
    # Calculate trigger time
    run_date = activity_start - timedelta(hours=WITHDRAWAL_LOCKDOWN_HOURS)
    
    # Don't schedule if already in the past
    now = datetime.now(timezone.utc)
    if run_date <= now:
        print(f"⚠️ Skipping job {job_id}: run_date {run_date} is in the past")
        return None
    
    # Remove existing job if any (shouldn't happen, but defensive)
    existing_job = scheduler.get_job(job_id)
    if existing_job:
        scheduler.remove_job(job_id)
        print(f"🔄 Removed existing job {job_id}")
    
    # Schedule the job
    scheduler.add_job(
        func=expire_waitlist_for_activity,
        trigger=DateTrigger(run_date=run_date, timezone=timezone.utc),
        id=job_id,
        args=[activity_id],
        name=f"Expire waitlist for activity {activity_id}",
        replace_existing=True,
    )
    
    print(f"📅 Scheduled {job_id} to run at {run_date} ({WITHDRAWAL_LOCKDOWN_HOURS}h before start)")
    return job_id


def cancel_waitlist_expiration(activity_id: int) -> bool:
    """
    Cancel a scheduled waitlist expiration job.
    
    Use this if an activity is cancelled before it starts.
    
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


async def expire_waitlist_for_activity(activity_id: int) -> int:
    """
    Expire all WAITING waitlist entries for an activity.
    
    This is the actual job that runs 1 hour before activity start.
    It updates all WAITING entries to EXPIRED status.
    
    Args:
        activity_id: The activity whose waitlist entries to expire
        
    Returns:
        Number of entries expired
        
    Note:
        This operation is idempotent - running it multiple times is safe.
        Only entries with status=WAITING are affected.
    """
    print(f"⏰ Job triggered: expire_waitlist_for_activity({activity_id})")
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
    start_date is more than WITHDRAWAL_LOCKDOWN_HOURS in the future, and re-schedules their
    expiration jobs.
    
    Args:
        session: Database session
        
    Returns:
        Number of jobs scheduled
        
    Called from:
        app/main.py on application startup
    """
    now = datetime.now(timezone.utc)
    future_threshold = now + timedelta(hours=WITHDRAWAL_LOCKDOWN_HOURS)
    
    # Find all PUBLISHED activities with start_date > now + lock hours
    stmt = (
        select(Activity)
        .where(Activity.status == ActivityStatus.PUBLISHED)  # type: ignore[arg-type]
        .where(Activity.start_date > future_threshold)  # type: ignore[arg-type]
    )
    
    result = await session.exec(stmt)
    activities = result.all()
    
    scheduled_count = 0
    for activity in activities:
        assert activity.id is not None, "Activity must have an ID"
        
        job_id = schedule_waitlist_expiration(
            activity_id=activity.id,
            activity_start=activity.start_date
        )
        
        if job_id:
            scheduled_count += 1
    
    print(f"🔄 Re-scheduled {scheduled_count} pending waitlist expirations on startup")
    return scheduled_count
