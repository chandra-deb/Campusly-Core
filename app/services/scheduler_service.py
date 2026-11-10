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
from apscheduler.triggers.interval import IntervalTrigger

from app.core.scheduler import scheduler
from app.core.database import async_session_maker
from app.core.constants import WITHDRAWAL_LOCKDOWN_HOURS
from app.models.activity import Activity
from app.models.activity_registration import ActivityRegistration
from app.models.registration_waitlist import RegistrationWaitlist
from app.models.student import Student
from app.models.enums import ActivityStatus, WaitlistStatus, RegistrationStatus
from app.utils.datetime_utils import ensure_timezone_aware
from app.services.block_service import BlockService

BLOCK_SWEEPER_JOB_ID = "block_sweeper"
BLOCK_SWEEPER_INTERVAL_MINUTES = 5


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
        activity = await session.get(Activity, activity_id)
        if activity and activity.priority_academic_levels:
            from app.services.academic_priority_scheduler import expire_academic_waitlist
            return await expire_academic_waitlist(session, activity_id)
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


# =============================================================================
# Student Block Expiry
# =============================================================================


def get_block_consumption_job_id(activity_id: int) -> str:
    """Job ID for counting an activity toward count-limited blocks."""
    return f"block_consume_{activity_id}"


def schedule_block_consumption(
    activity_id: int,
    registration_close: datetime
) -> Optional[str]:
    """
    Schedule the job that counts this activity toward the organization's
    count-limited blocks (max_activities) when its registration closes.

    Called when an activity is published and on startup. Safe to call repeatedly;
    the job itself is idempotent and the sweeper catches up on missed runs.

    Returns:
        Job ID if scheduled, None if registration_close is missing or in the past
    """
    job_id = get_block_consumption_job_id(activity_id)

    registration_close = ensure_timezone_aware(registration_close)
    if registration_close is None:
        return None

    if registration_close <= datetime.now(timezone.utc):
        return None

    scheduler.add_job(
        func=consume_activity_for_blocks,
        trigger=DateTrigger(run_date=registration_close, timezone=timezone.utc),
        id=job_id,
        args=[activity_id],
        name=f"Count activity {activity_id} toward student blocks",
        replace_existing=True,
    )

    print(f"📅 Scheduled {job_id} to run at {registration_close}")
    return job_id


async def consume_activity_for_blocks(activity_id: int) -> int:
    """
    Job: an activity's registration closed - count it toward the org's blocks.

    Idempotent: BlockService derives closed activities from the DB and uses
    ON CONFLICT DO NOTHING, so duplicate runs (multiple workers) are safe.
    """
    print(f"⏰ Job triggered: consume_activity_for_blocks({activity_id})")
    return await BlockService.consume_activity(activity_id)


async def sweep_expired_blocks() -> int:
    """
    Job (interval): housekeeping for student blocks.

    Marks time-expired and count-consumed blocks as EXPIRED in Postgres and
    rebuilds Redis for affected orgs. Read-time checks already ignore
    time-expired entries, so this only keeps the data tidy.
    """
    return await BlockService.run_sweep()


def schedule_block_sweeper() -> None:
    """Register the recurring block sweeper (idempotent via replace_existing)."""
    scheduler.add_job(
        func=sweep_expired_blocks,
        trigger=IntervalTrigger(minutes=BLOCK_SWEEPER_INTERVAL_MINUTES, timezone=timezone.utc),
        id=BLOCK_SWEEPER_JOB_ID,
        name="Sweep expired student blocks",
        replace_existing=True,
    )
    print(f"📅 Scheduled {BLOCK_SWEEPER_JOB_ID} every {BLOCK_SWEEPER_INTERVAL_MINUTES} minutes")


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
    1. Fetch ALL students (both REGISTERED and WAITLIST) with their departments
    2. Sort by: member_invite > is_priority > registered_at (FCFS within tiers)
    3. Top max_participants → REGISTERED (promote from waitlist if needed)
    4. Next waitlist_max → WAITLIST (demote from registered if needed)
    5. Rest → CANCELLED
    6. Update database
    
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
        
        # 2. Fetch ALL students: both REGISTERED and WAITLIST entries
        # We need to consider everyone who registered before the deadline
        
        # 2a. Fetch all REGISTERED students
        registered_stmt = (
            select(ActivityRegistration, Student.department)
            .join(Student, ActivityRegistration.student_id == Student.id)
            .where(ActivityRegistration.activity_id == activity_id)  # type: ignore[arg-type]
            .where(ActivityRegistration.status == RegistrationStatus.REGISTERED)  # type: ignore[arg-type]
        )
        result = await session.exec(registered_stmt)
        registered_with_dept = result.all()
        
        # 2b. Fetch all WAITING waitlist entries with their departments
        # Note: Waitlist students may NOT have ActivityRegistration entries!
        # They go directly to waitlist when activity is full.
        waitlist_stmt = (
            select(RegistrationWaitlist, Student.department)
            .join(Student, RegistrationWaitlist.student_id == Student.id)
            .where(RegistrationWaitlist.activity_id == activity_id)  # type: ignore[arg-type]
            .where(RegistrationWaitlist.status == WaitlistStatus.WAITING)  # type: ignore[arg-type]
        )
        waitlist_result = await session.exec(waitlist_stmt)
        waitlist_entries = waitlist_result.all()
        
        # 2c. Combine into unified pool: (registration_or_waitlist, department, original_status)
        # For REGISTERED: tuple contains ActivityRegistration
        # For WAITLIST: tuple contains RegistrationWaitlist (we'll create ActivityRegistration during sort)
        all_students = []
        
        # Add registered students
        for reg, dept in registered_with_dept:
            all_students.append((reg, dept, "REGISTERED"))
        
        # Add waitlisted students - need to create temporary ActivityRegistration for sorting
        for waitlist_entry, dept in waitlist_entries:
            # Create temporary registration object for sorting (won't be saved yet)
            temp_reg = ActivityRegistration(
                student_id=waitlist_entry.student_id,
                activity_id=waitlist_entry.activity_id,
                registered_at=waitlist_entry.joined_at,  # Use waitlist join time for fair FCFS
                used_member_invite=False,  # Waitlist entries don't track member_invite
                is_priority=False  # Will be set during processing
            )
            all_students.append((temp_reg, dept, "WAITLIST", waitlist_entry))  # Include waitlist_entry reference
        
        if not all_students:
            print(f"ℹ️ No registrations or waitlist for activity {activity_id}")
            return {"total": 0, "activity_id": activity_id, "confirmed": 0, "promoted": 0, "demoted": 0}
        
        print(f"📊 Total students to reorder: {len(all_students)} (REGISTERED: {len(registered_with_dept)}, WAITLIST: {len(waitlist_entries)})")
        
        # 3. Sort by: member invite priority (highest), department priority, then registration time
        # Priority order:
        #   1. used_member_invite=True (org members with invite link) - highest
        #   2. is_department_priority=True (priority departments)
        #   3. Regular registrations
        # Within each tier, sort by registration time (FCFS)
        def sort_key(item: tuple) -> tuple:
            # Handle both 3-tuple (REGISTERED) and 4-tuple (WAITLIST)
            if len(item) == 4:
                reg, dept, original_status, waitlist_entry = item
            else:
                reg, dept, original_status = item
            
            is_dept_priority = _is_department_priority(dept, priority_deps)
            # Sort key: (not member_invite, not dept_priority, registered_at)
            # False < True in Python, so we negate to put priority first
            return (not reg.used_member_invite, not is_dept_priority, reg.registered_at)
        
        sorted_students = sorted(all_students, key=sort_key)
        
        # 4. Determine final positions based on capacity
        # Top max_participants → REGISTERED
        # Next waitlist_max → WAITLIST
        # Rest → CANCELLED
        
        confirmed_registered = []  # Top N who get REGISTERED
        confirmed_waitlist = []    # Next M who get WAITLIST
        rejected = []              # Rest who get CANCELLED
        
        for i, item in enumerate(sorted_students):
            if max_participants is None or i < max_participants:
                confirmed_registered.append(item)
            elif has_waitlist:
                # Check if within waitlist capacity
                waitlist_position = i - (max_participants or 0)
                if waitlist_max is None or waitlist_position < waitlist_max:
                    confirmed_waitlist.append(item)
                else:
                    rejected.append(item)
            else:
                # No waitlist enabled, reject
                rejected.append(item)
        
        # 5. Process changes and track statistics
        promoted_count = 0
        demoted_count = 0
        stayed_registered_count = 0
        stayed_waitlist_count = 0
        cancelled_count = 0
        
        now = datetime.now(timezone.utc)
        
        # 5a. Process confirmed REGISTERED students
        for item in confirmed_registered:
            # Handle both 3-tuple (REGISTERED) and 4-tuple (WAITLIST)
            if len(item) == 4:
                reg, dept, original_status, waitlist_entry = item
            else:
                reg, dept, original_status = item
                waitlist_entry = None
            
            # Update is_priority flag
            reg.is_priority = _is_department_priority(dept, priority_deps)
            
            if original_status == "WAITLIST":
                # PROMOTION: Was on waitlist, now gets registered spot
                # Create actual ActivityRegistration (temp one from sorting)
                assert waitlist_entry is not None, "Waitlist entry must exist for WAITLIST status"
                
                # Create new registration, preserving timestamp from waitlist
                new_registration = ActivityRegistration(
                    student_id=reg.student_id,
                    activity_id=reg.activity_id,
                    registered_at=waitlist_entry.joined_at,  # ✅ Preserve original timestamp
                    status=RegistrationStatus.REGISTERED,
                    is_priority=_is_department_priority(dept, priority_deps),
                    used_member_invite=False  # Waitlist entries can't use member invite
                )
                session.add(new_registration)
                
                # Mark waitlist entry as promoted
                waitlist_entry.status = WaitlistStatus.PROMOTED
                waitlist_entry.promoted_at = now
                
                promoted_count += 1
                print(f"✅ PROMOTED: Student {reg.student_id} (dept: {dept}) from waitlist to registered")
            else:
                # STAYED: Was registered, stays registered
                # Just update the priority flag
                stayed_registered_count += 1
        
        # 5b. Process confirmed WAITLIST students
        for item in confirmed_waitlist:
            # Handle both 3-tuple (REGISTERED) and 4-tuple (WAITLIST)
            if len(item) == 4:
                reg, dept, original_status, existing_waitlist = item
            else:
                reg, dept, original_status = item
                existing_waitlist = None
            
            if original_status == "REGISTERED":
                # DEMOTION: Was registered, now goes to waitlist
                # MVP: Delete ActivityRegistration, create RegistrationWaitlist
                
                # Preserve timestamp before deletion
                preserved_timestamp = reg.registered_at
                preserved_student_id = reg.student_id
                
                # Delete the registration
                await session.delete(reg)
                
                # Check if waitlist entry already exists (defensive)
                check_waitlist_stmt = (
                    select(RegistrationWaitlist)
                    .where(RegistrationWaitlist.activity_id == activity_id)  # type: ignore[arg-type]
                    .where(RegistrationWaitlist.student_id == preserved_student_id)  # type: ignore[arg-type]
                )
                check_result = await session.exec(check_waitlist_stmt)
                existing_entry = check_result.first()
                
                if not existing_entry:
                    # Create new waitlist entry with preserved timestamp
                    new_waitlist = RegistrationWaitlist(
                        activity_id=activity_id,
                        student_id=preserved_student_id,
                        status=WaitlistStatus.WAITING,
                        joined_at=preserved_timestamp,  # ✅ Preserve original registered_at
                    )
                    session.add(new_waitlist)
                else:
                    # Update existing (shouldn't happen normally)
                    existing_entry.status = WaitlistStatus.WAITING
                    existing_entry.joined_at = preserved_timestamp  # ✅ Preserve timestamp
                
                demoted_count += 1
                print(f"⬇️ DEMOTED: Student {preserved_student_id} (dept: {dept}) from registered to waitlist")
            else:
                # STAYED: Was on waitlist, stays on waitlist
                # The waitlist entry already exists, just keep it
                stayed_waitlist_count += 1
        
        # 5c. Process REJECTED students (over capacity)
        for item in rejected:
            # Handle both 3-tuple (REGISTERED) and 4-tuple (WAITLIST)
            if len(item) == 4:
                reg, dept, original_status, waitlist_entry = item
            else:
                reg, dept, original_status = item
                waitlist_entry = None
            
            if original_status == "REGISTERED":
                # Cancel their registration
                reg.status = RegistrationStatus.CANCELLED
                reg.cancelled_at = now
                reg.cancellation_reason = "Priority reordering: over capacity"
            else:
                # They were on waitlist - mark as expired
                assert waitlist_entry is not None, "Waitlist entry must exist for WAITLIST status"
                waitlist_entry.status = WaitlistStatus.EXPIRED
                # Note: expired_at field doesn't exist in model, using status change only
            
            cancelled_count += 1
            print(f"❌ CANCELLED: Student {reg.student_id} (dept: {dept}) - over capacity")
        
        await session.commit()
        
        summary = {
            "activity_id": activity_id,
            "total_students": len(sorted_students),
            "final_registered": len(confirmed_registered),
            "final_waitlist": len(confirmed_waitlist),
            "final_cancelled": len(rejected),
            "promoted": promoted_count,
            "demoted": demoted_count,
            "stayed_registered": stayed_registered_count,
            "stayed_waitlist": stayed_waitlist_count,
            "cancelled": cancelled_count,
            "priority_departments": priority_deps,
        }
        
        print(f"✅ Finalized priority registrations: {summary}")
        
        # TODO: Future enhancement - send notifications to students about their final status
        # - Notify promoted students they've been upgraded from waitlist
        # - Notify demoted students they've been moved to waitlist
        # - Notify rejected students if over capacity
        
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
    from app.services.academic_priority_scheduler import schedule_academic_recovery
    schedule_academic_recovery()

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
    
    # =========================================================================
    # 3. Student blocks: consumption jobs + sweeper + startup catch-up
    # =========================================================================
    block_stmt = (
        select(Activity)
        .where(Activity.status == ActivityStatus.PUBLISHED)  # type: ignore[arg-type]
        .where(Activity.registration_close > now)  # type: ignore[arg-type]
    )
    result = await session.exec(block_stmt)
    block_scheduled = 0
    for activity in result.all():
        assert activity.id is not None, "Activity must have an ID"
        if activity.registration_close is None:
            continue
        if schedule_block_consumption(activity.id, activity.registration_close):
            block_scheduled += 1

    schedule_block_sweeper()

    # Catch up on anything that expired while the app was down.
    # Never let a block-housekeeping failure stop the app from starting.
    block_orgs_updated = 0
    try:
        block_orgs_updated = await BlockService.run_sweep()
    except Exception as exc:
        print(f"⚠️ Block catch-up sweep failed on startup: {exc}")
    
    total_scheduled = waitlist_scheduled + priority_scheduled + block_scheduled
    
    print(f"🔄 Re-scheduled {total_scheduled} pending jobs on startup:")
    print(f"   - Waitlist expirations: {waitlist_scheduled}")
    print(f"   - Priority finalizations: {priority_scheduled}")
    print(f"   - Block consumptions: {block_scheduled} (catch-up updated {block_orgs_updated} orgs)")
    
    return {
        "total": total_scheduled,
        "waitlist_expirations": waitlist_scheduled,
        "priority_finalizations": priority_scheduled,
        "block_consumptions": block_scheduled,
        "block_catch_up_orgs": block_orgs_updated,
    }
