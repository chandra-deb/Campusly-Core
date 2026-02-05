"""
Scheduler service - Background job scheduling and execution logic.

Handles:
- Scheduling waitlist expiration when activity is published
- Executing waitlist expiration 1 hour before activity starts
- Scheduling priority registration finalization at registration close
- Re-scheduling pending expirations/finalizations on server restart

Design Decisions:
- Jobs run in background thread but use async for DB operations
- Job ID format: waitlist_expire_{activity_id} for easy identification
- Job ID format: priority_finalize_{activity_id} for priority finalization
- All times in UTC for consistency
- Idempotent operations (safe to run multiple times)
"""
import asyncio
from datetime import datetime, timezone, timedelta
from typing import Optional

from sqlmodel import select, update, func
from sqlalchemy.orm import selectinload
from sqlmodel.ext.asyncio.session import AsyncSession
from apscheduler.triggers.date import DateTrigger

from app.core.scheduler import scheduler
from app.core.database import async_session_maker
from app.core.constants import WITHDRAWAL_LOCKDOWN_HOURS
from app.models.activity import Activity
from app.models.activity_registration import ActivityRegistration
from app.models.registration_waitlist import RegistrationWaitlist
from app.models.student import Student
from app.models.enums import ActivityStatus, WaitlistStatus, RegistrationStatus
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


# =============================================================================
# Priority Registration Finalization
# =============================================================================


def get_priority_finalization_job_id(activity_id: int) -> str:
    """
    Generate consistent job ID for priority finalization.
    
    Args:
        activity_id: The activity's ID
        
    Returns:
        Job ID string: priority_finalize_{activity_id}
    """
    return f"priority_finalize_{activity_id}"


def schedule_priority_finalization(
    activity_id: int,
    registration_close: datetime
) -> Optional[str]:
    """
    Schedule a job to finalize priority-based registration order.
    
    Called when an activity with priority_departments is published.
    Job runs at registration_close time.
    
    Args:
        activity_id: The activity to finalize
        registration_close: When registration closes (UTC)
        
    Returns:
        Job ID if scheduled, None if trigger time is in the past
        
    Example:
        # In publish_activity():
        if activity.priority_departments:
            schedule_priority_finalization(activity.id, activity.registration_close)
    """
    job_id = get_priority_finalization_job_id(activity_id)
    
    # Ensure registration_close is timezone-aware (UTC)
    registration_close = ensure_timezone_aware(registration_close)
    if registration_close is None:
        print(f"⚠️ Skipping priority job {job_id}: no registration_close set")
        return None
    
    # Don't schedule if already in the past
    now = datetime.now(timezone.utc)
    if registration_close <= now:
        print(f"⚠️ Skipping job {job_id}: registration_close {registration_close} is in the past")
        return None
    
    # Remove existing job if any (defensive)
    existing_job = scheduler.get_job(job_id)
    if existing_job:
        scheduler.remove_job(job_id)
        print(f"🔄 Removed existing job {job_id}")
    
    # Schedule the job
    scheduler.add_job(
        func=finalize_priority_registrations,
        trigger=DateTrigger(run_date=registration_close, timezone=timezone.utc),
        id=job_id,
        args=[activity_id],
        name=f"Finalize priority registrations for activity {activity_id}",
        replace_existing=True,
    )
    
    print(f"📅 Scheduled {job_id} to run at {registration_close}")
    return job_id


def cancel_priority_finalization(activity_id: int) -> bool:
    """
    Cancel a scheduled priority finalization job.
    
    Use this if an activity is cancelled before registration closes.
    
    Args:
        activity_id: The activity whose job to cancel
        
    Returns:
        True if job was found and removed, False otherwise
    """
    job_id = get_priority_finalization_job_id(activity_id)
    existing_job = scheduler.get_job(job_id)
    
    if existing_job:
        scheduler.remove_job(job_id)
        print(f"🚫 Cancelled priority finalization job {job_id}")
        return True
    
    return False


def _is_department_priority(department: str, priority_departments: list[str]) -> bool:
    """
    Check if a department is in the priority list (case-insensitive).
    
    Args:
        department: Student's department
        priority_departments: List of prioritized departments
        
    Returns:
        True if department is prioritized
    """
    return department.upper() in [d.upper() for d in priority_departments]


async def finalize_priority_registrations(activity_id: int) -> dict:
    """
    Finalize registration order based on department priority.
    
    This job runs at registration_close time for activities with priority_departments.
    
    Logic:
    1. Fetch all REGISTERED students with their departments
    2. Sort by: is_priority DESC, registered_at ASC
    3. Top max_participants → stay REGISTERED
    4. Rest → move to WAITLIST (create RegistrationWaitlist entries)
    5. Update database
    
    Args:
        activity_id: The activity to finalize
        
    Returns:
        Summary dict with counts and details
        
    Note:
        This operation is idempotent - running it multiple times is safe.
        Only the first run will reorder; subsequent runs find correct state.
    """
    print(f"⏰ Job triggered: finalize_priority_registrations({activity_id})")
    
    async with async_session_maker() as session:
        # 1. Fetch activity with priority_departments
        activity = await session.get(Activity, activity_id)
        if not activity:
            print(f"⚠️ Activity {activity_id} not found")
            return {"error": "Activity not found", "activity_id": activity_id}
        
        priority_deps = activity.priority_departments
        max_participants = activity.max_participants
        has_waitlist = activity.has_waitlist
        waitlist_max = activity.waitlist_max
        
        if not priority_deps:
            print(f"ℹ️ Activity {activity_id} has no priority departments, skipping")
            return {"skipped": True, "reason": "No priority departments", "activity_id": activity_id}
        
        # 2. Fetch all REGISTERED students with their department info via JOIN
        stmt = (
            select(ActivityRegistration, Student.department)
            .join(Student, ActivityRegistration.student_id == Student.id)
            .where(ActivityRegistration.activity_id == activity_id)  # type: ignore[arg-type]
            .where(ActivityRegistration.status == RegistrationStatus.REGISTERED)  # type: ignore[arg-type]
            .order_by(ActivityRegistration.registered_at)  # Secondary sort preserved
        )
        
        result = await session.exec(stmt)
        registrations_with_dept = result.all()  # List of (ActivityRegistration, department)
        
        if not registrations_with_dept:
            print(f"ℹ️ No REGISTERED entries for activity {activity_id}")
            return {"total": 0, "activity_id": activity_id, "confirmed": 0, "demoted": 0}
        
        # 3. Sort by: member invite priority (highest), department priority, then registration time
        # Priority order:
        #   1. used_member_invite=True (org members with invite link) - highest
        #   2. is_department_priority=True (priority departments)
        #   3. Regular registrations
        # Within each tier, sort by registration time (FCFS)
        def sort_key(item: tuple) -> tuple:
            reg, dept = item
            is_dept_priority = _is_department_priority(dept, priority_deps)
            # Sort key: (not member_invite, not dept_priority, registered_at)
            # False < True in Python, so we negate to put priority first
            return (not reg.used_member_invite, not is_dept_priority, reg.registered_at)
        
        sorted_registrations = sorted(registrations_with_dept, key=sort_key)
        
        # 4. Determine who stays REGISTERED vs gets demoted
        confirmed = []
        demoted = []
        
        for i, (reg, dept) in enumerate(sorted_registrations):
            if max_participants is None or i < max_participants:
                confirmed.append((reg, dept))
            else:
                demoted.append((reg, dept))
        
        # 5. Process demoted registrations
        demoted_count = 0
        waitlisted_count = 0
        rejected_count = 0
        
        now = datetime.now(timezone.utc)
        
        for reg, dept in demoted:
            if has_waitlist:
                # Check waitlist capacity
                current_waitlist_count = await session.scalar(
                    select(func.count(RegistrationWaitlist.id))
                    .where(RegistrationWaitlist.activity_id == activity_id)  # type: ignore[arg-type]
                    .where(RegistrationWaitlist.status == WaitlistStatus.WAITING)  # type: ignore[arg-type]
                )
                
                if waitlist_max is None or (current_waitlist_count or 0) < waitlist_max:
                    # Create waitlist entry
                    waitlist_entry = RegistrationWaitlist(
                        activity_id=activity_id,
                        student_id=reg.student_id,
                        status=WaitlistStatus.WAITING,
                        joined_at=now,
                    )
                    session.add(waitlist_entry)
                    
                    # Update registration status to WITHDRAWN (demoted from main list)
                    reg.status = RegistrationStatus.WITHDRAWN
                    reg.withdrawn_at = now
                    waitlisted_count += 1
                else:
                    # Waitlist full - mark as CANCELLED
                    reg.status = RegistrationStatus.CANCELLED
                    reg.cancelled_at = now
                    reg.cancellation_reason = "Priority reordering: waitlist full"
                    rejected_count += 1
            else:
                # No waitlist - mark as CANCELLED
                reg.status = RegistrationStatus.CANCELLED
                reg.cancelled_at = now
                reg.cancellation_reason = "Priority reordering: capacity exceeded"
                rejected_count += 1
            
            demoted_count += 1
        
        # 6. Update is_priority flag for confirmed registrations
        for reg, dept in confirmed:
            reg.is_priority = _is_department_priority(dept, priority_deps)
        
        await session.commit()
        
        summary = {
            "activity_id": activity_id,
            "total_registrations": len(sorted_registrations),
            "confirmed": len(confirmed),
            "demoted": demoted_count,
            "waitlisted": waitlisted_count,
            "rejected": rejected_count,
            "priority_departments": priority_deps,
        }
        
        print(f"✅ Finalized priority registrations: {summary}")
        
        # TODO: Future enhancement - send notifications to students about their final status
        # - Notify demoted students they've been moved to waitlist
        # - Notify rejected students if waitlist was full
        
        return summary


async def reschedule_all_pending_expirations(session: AsyncSession) -> dict:
    """
    Re-schedule all pending jobs on server startup.
    
    Since APScheduler uses in-memory jobstore, all jobs are lost on restart.
    This function queries the database for:
    1. PUBLISHED activities with start_date > now + lock_hours → waitlist expiration
    2. PUBLISHED activities with priority_departments and registration_close > now → priority finalization
    
    Args:
        session: Database session
        
    Returns:
        Dict with counts of scheduled jobs by type
        
    Called from:
        app/main.py on application startup
    """
    now = datetime.now(timezone.utc)
    future_threshold = now + timedelta(hours=WITHDRAWAL_LOCKDOWN_HOURS)
    
    waitlist_scheduled = 0
    priority_scheduled = 0
    
    # =========================================================================
    # 1. Re-schedule waitlist expiration jobs
    # =========================================================================
    # Find all PUBLISHED activities with start_date > now + lock hours
    waitlist_stmt = (
        select(Activity)
        .where(Activity.status == ActivityStatus.PUBLISHED)  # type: ignore[arg-type]
        .where(Activity.start_date > future_threshold)  # type: ignore[arg-type]
    )
    
    result = await session.exec(waitlist_stmt)
    waitlist_activities = result.all()
    
    for activity in waitlist_activities:
        assert activity.id is not None, "Activity must have an ID"
        
        job_id = schedule_waitlist_expiration(
            activity_id=activity.id,
            activity_start=activity.start_date
        )
        
        if job_id:
            waitlist_scheduled += 1
    
    # =========================================================================
    # 2. Re-schedule priority finalization jobs
    # =========================================================================
    # Find all PUBLISHED activities with priority_departments and registration_close > now
    # Note: PostgreSQL JSON doesn't support != operator, so we use json_array_length > 0
    priority_stmt = (
        select(Activity)
        .where(Activity.status == ActivityStatus.PUBLISHED)  # type: ignore[arg-type]
        .where(Activity.registration_close > now)  # type: ignore[arg-type]
        .where(func.json_array_length(Activity.priority_departments) > 0)  # type: ignore[arg-type]
    )
    
    result = await session.exec(priority_stmt)
    priority_activities = result.all()
    
    for activity in priority_activities:
        assert activity.id is not None, "Activity must have an ID"
        
        # Skip if no registration_close set
        if activity.registration_close is None:
            continue
        
        job_id = schedule_priority_finalization(
            activity_id=activity.id,
            registration_close=activity.registration_close
        )
        
        if job_id:
            priority_scheduled += 1
    
    total_scheduled = waitlist_scheduled + priority_scheduled
    
    print(f"🔄 Re-scheduled {total_scheduled} pending jobs on startup:")
    print(f"   - Waitlist expirations: {waitlist_scheduled}")
    print(f"   - Priority finalizations: {priority_scheduled}")
    
    return {
        "total": total_scheduled,
        "waitlist_expirations": waitlist_scheduled,
        "priority_finalizations": priority_scheduled,
    }
