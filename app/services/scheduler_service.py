"""
Scheduler service - Background job scheduling and execution logic.

Handles:
- Scheduling waitlist expiration when activity is published
- Executing waitlist expiration 1 hour before activity starts
- Scheduling an informational reminder for registered students 3 hours before start
- Scheduling priority registration finalization at registration close + 60 seconds
- Re-scheduling pending expirations/reminders/finalizations on server restart

Design Decisions:
- Jobs run in background thread but use async for DB operations
- Job ID format: waitlist_expire_{activity_id} for easy identification
- Job ID format: priority_finalize_{activity_id} for priority finalization
- All times in UTC for consistency
- Idempotent operations (safe to run multiple times)
"""
import asyncio
import logging
from datetime import datetime, timezone, timedelta
from typing import Optional

from sqlmodel import select, update, func
from sqlalchemy.orm import selectinload
from sqlalchemy import or_
from sqlmodel.ext.asyncio.session import AsyncSession
from apscheduler.triggers.date import DateTrigger
from apscheduler.triggers.interval import IntervalTrigger

from app.core.scheduler import scheduler
from app.core.database import async_session_maker
from app.core.constants import (
    ATTENDANCE_REMINDER_HOURS_BEFORE,
    WITHDRAWAL_LOCKDOWN_HOURS,
)
from app.models.activity import Activity
from app.models.activity_registration import ActivityRegistration
from app.models.registration_waitlist import RegistrationWaitlist
from app.models.enums import ActivityEntryMode, ActivityStatus, WaitlistStatus, RegistrationStatus
from app.utils.datetime_utils import ensure_timezone_aware
from app.services.block_service import BlockService
from app.services.priority_policy import PRIORITY_ALLOCATION_DELAY, final_position_at, application_sort_key
from app.services.registration_policy import require_individual
from app.services.scheduler_claim_service import (
    build_claim_key,
    claim_scheduled_job,
    release_scheduled_job_claim,
)
from app.exceptions import ValidationError

logger = logging.getLogger(__name__)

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
    
    # Schedule the job; every worker computes the same claim key for this run.
    claim_key = build_claim_key(
        job_id, run_date.astimezone(timezone.utc).isoformat()
    )
    scheduler.add_job(
        func=expire_waitlist_for_activity,
        trigger=DateTrigger(run_date=run_date, timezone=timezone.utc),
        id=job_id,
        args=[activity_id, claim_key],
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


def get_attendance_reminder_job_id(activity_id: int) -> str:
    """Job id for the three-hours-before reminder of an activity."""
    return f"attendance_reminder_{activity_id}"


def schedule_attendance_reminder(
    activity_id: int,
    activity_start: datetime,
) -> Optional[str]:
    """
    Schedule the informational reminder for REGISTERED students at start - 3h.

    This mirrors `schedule_waitlist_expiration`: in-memory DateTrigger job,
    skipped when the trigger time is already past, replaced on re-scheduling.
    A missed restart is not recovered (the same limitation as other jobs).
    """
    job_id = get_attendance_reminder_job_id(activity_id)

    activity_start = ensure_timezone_aware(activity_start)
    if activity_start is None:
        return None

    run_date = activity_start - timedelta(hours=ATTENDANCE_REMINDER_HOURS_BEFORE)
    if run_date <= datetime.now(timezone.utc):
        print(f"⚠️ Skipping job {job_id}: run_date {run_date} is in the past")
        return None

    existing_job = scheduler.get_job(job_id)
    if existing_job:
        scheduler.remove_job(job_id)

    claim_key = build_claim_key(job_id, run_date.astimezone(timezone.utc).isoformat())
    scheduler.add_job(
        func=send_attendance_reminders,
        trigger=DateTrigger(run_date=run_date, timezone=timezone.utc),
        id=job_id,
        args=[activity_id, claim_key],
        name=f"Remind registered students for activity {activity_id}",
        replace_existing=True,
    )
    return job_id


def cancel_attendance_reminder(activity_id: int) -> bool:
    """Cancel a scheduled reminder, e.g. when an activity is cancelled."""
    job_id = get_attendance_reminder_job_id(activity_id)
    existing_job = scheduler.get_job(job_id)
    if existing_job:
        scheduler.remove_job(job_id)
        print(f"🚫 Cancelled job {job_id}")
        return True
    return False


async def send_attendance_reminders(
    activity_id: int, claim_key: Optional[str] = None
) -> int:
    """
    Job body: notify every currently REGISTERED student of one activity.

    Waitlisted, withdrawn, cancelled and rejected students are deliberately
    excluded. Reads its own session and dispatches each notification as a
    background task, so a student's missing phone number or a provider failure
    cannot stop the others. Never raises.

    When invoked by APScheduler each Gunicorn worker runs the same due job;
    ``claim_key`` ensures only the worker that wins the DB claim dispatches.
    """
    if claim_key is not None:
        job_id = get_attendance_reminder_job_id(activity_id)
        if not await claim_scheduled_job(job_id, claim_key):
            logger.info(
                "Skipping duplicate attendance reminder job for activity %s (%s)",
                activity_id,
                claim_key,
            )
            return 0
    try:
        async with async_session_maker() as session:
            activity = await session.get(Activity, activity_id)
            if not activity or activity.entry_mode == ActivityEntryMode.WALK_IN or activity.status not in (
                ActivityStatus.PUBLISHED,
                ActivityStatus.ACTIVE,
            ):
                logger.info(
                    "Activity reminder skipped for activity %s (missing or not published/active)",
                    activity_id,
                )
                return 0

            stmt = select(ActivityRegistration.student_id).where(
                ActivityRegistration.activity_id == activity_id,
                ActivityRegistration.status == RegistrationStatus.REGISTERED,
            )
            student_ids = [row for row in (await session.exec(stmt)).all()]
    except Exception:
        logger.exception("Failed to load reminder recipients for activity %s", activity_id)
        return 0

    from app.services.notification_service import notify_activity_reminder_background

    for student_id in student_ids:
        try:
            notify_activity_reminder_background(student_id, activity_id)
        except Exception:
            logger.exception(
                "Failed to queue activity reminder student=%s activity=%s",
                student_id,
                activity_id,
            )

    logger.info(
        "Queued %s activity reminders for activity %s", len(student_ids), activity_id
    )
    return len(student_ids)


async def expire_waitlist_for_activity(
    activity_id: int, claim_key: Optional[str] = None
) -> int:
    """
    Expire all WAITING waitlist entries for an activity.
    
    This is the actual job that runs 1 hour before activity start.
    It updates all WAITING entries to EXPIRED status.
    
    Args:
        activity_id: The activity whose waitlist entries to expire
        claim_key: Stable per-run key when invoked by APScheduler across workers
        
    Returns:
        Number of entries expired
        
    Note:
        This operation is idempotent - running it multiple times is safe.
        Only entries with status=WAITING are affected.
    """
    if claim_key is not None:
        job_id = get_waitlist_expiration_job_id(activity_id)
        if not await claim_scheduled_job(job_id, claim_key):
            logger.info(
                "Skipping duplicate waitlist expiration job for activity %s (%s)",
                activity_id,
                claim_key,
            )
            return 0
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


def schedule_priority_finalization(activity_id: int, registration_close: datetime) -> Optional[str]:
    """Schedule at close + 60s; overdue unfinished jobs run promptly on recovery."""
    close = ensure_timezone_aware(registration_close)
    if close is None:
        return None
    run_at = max(close + PRIORITY_ALLOCATION_DELAY,
                 datetime.now(timezone.utc) + timedelta(seconds=1))
    job_id = get_priority_finalization_job_id(activity_id)
    claim_key = build_claim_key(
        job_id, close.astimezone(timezone.utc).isoformat()
    )
    scheduler.add_job(
        finalize_priority_registrations, trigger=DateTrigger(run_date=run_at, timezone=timezone.utc),
        id=job_id, args=[activity_id, claim_key], replace_existing=True, misfire_grace_time=None,
        name=f"Finalize priority registrations for activity {activity_id}",
    )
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

    claim_key = build_claim_key(
        job_id, registration_close.astimezone(timezone.utc).isoformat()
    )
    scheduler.add_job(
        func=consume_activity_for_blocks,
        trigger=DateTrigger(run_date=registration_close, timezone=timezone.utc),
        id=job_id,
        args=[activity_id, claim_key],
        name=f"Count activity {activity_id} toward student blocks",
        replace_existing=True,
    )

    print(f"📅 Scheduled {job_id} to run at {registration_close}")
    return job_id


async def consume_activity_for_blocks(
    activity_id: int, claim_key: Optional[str] = None
) -> int:
    """
    Job: an activity's registration closed - count it toward the org's blocks.

    Idempotent: BlockService derives closed activities from the DB and uses
    ON CONFLICT DO NOTHING, so duplicate runs (multiple workers) are safe.
    """
    if claim_key is not None:
        job_id = get_block_consumption_job_id(activity_id)
        if not await claim_scheduled_job(job_id, claim_key):
            logger.info(
                "Skipping duplicate block consumption job for activity %s (%s)",
                activity_id,
                claim_key,
            )
            return 0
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


async def run_block_sweeper_tick() -> int:
    """Run one sweeper tick only for the worker owning this interval bucket."""
    bucket = int(
        datetime.now(timezone.utc).timestamp()
        // (BLOCK_SWEEPER_INTERVAL_MINUTES * 60)
    )
    claim_key = build_claim_key(BLOCK_SWEEPER_JOB_ID, str(bucket))
    if not await claim_scheduled_job(BLOCK_SWEEPER_JOB_ID, claim_key):
        return 0
    try:
        return await sweep_expired_blocks()
    except Exception:
        await release_scheduled_job_claim(claim_key)
        raise


def schedule_block_sweeper() -> None:
    """Register the recurring block sweeper (idempotent via replace_existing)."""
    scheduler.add_job(
        func=run_block_sweeper_tick,
        trigger=IntervalTrigger(minutes=BLOCK_SWEEPER_INTERVAL_MINUTES, timezone=timezone.utc),
        id=BLOCK_SWEEPER_JOB_ID,
        name="Sweep expired student blocks",
        replace_existing=True,
    )
    print(f"📅 Scheduled {BLOCK_SWEEPER_JOB_ID} every {BLOCK_SWEEPER_INTERVAL_MINUTES} minutes")


async def finalize_priority_registrations(
    activity_id: int, claim_key: Optional[str] = None
) -> dict:
    """Allocate persisted pending applications once, with outcomes and marker atomic.

    The minute is a worker buffer, not a queue-drain guarantee. Late persistence
    is retained for reconciliation by the worker and never reruns allocation.
    """
    if claim_key is not None:
        job_id = get_priority_finalization_job_id(activity_id)
        if not await claim_scheduled_job(job_id, claim_key):
            logger.info(
                "Skipping duplicate priority finalization job for activity %s (%s)",
                activity_id,
                claim_key,
            )
            return {"skipped": True, "reason": "Duplicate scheduled run"}
    try:
        async with async_session_maker() as session:
            activity = (await session.exec(select(Activity).where(
                Activity.id == activity_id).with_for_update().execution_options(populate_existing=True))).first()
            if not activity:
                return {"error": "Activity not found", "activity_id": activity_id}
            # Defence in depth: individual priority allocation must never run on
            # a team-mode activity, even if a stale job was scheduled for one.
            require_individual(activity)
            if not activity.is_priority_activity or activity.status not in (ActivityStatus.PUBLISHED, ActivityStatus.ACTIVE):
                return {"skipped": True, "reason": "Not an active priority activity"}
            if activity.priority_finalized_at:
                return {"skipped": True, "reason": "Already finalized"}
            scheduled_at = final_position_at(activity)
            now = datetime.now(timezone.utc)
            if scheduled_at is None or now < scheduled_at:
                return {"skipped": True, "reason": "Allocation is not due"}
            applications = (await session.exec(select(ActivityRegistration).where(
                ActivityRegistration.activity_id == activity_id,
                ActivityRegistration.status == RegistrationStatus.PENDING_PRIORITY))).all()
            confirmed = (await session.exec(select(func.count(ActivityRegistration.id)).where(
                ActivityRegistration.activity_id == activity_id,
                ActivityRegistration.status == RegistrationStatus.REGISTERED))).one()
            # Legacy confirmed seats and waitlist entries are preserved.
            existing_waitlist = (await session.exec(select(RegistrationWaitlist).where(
                RegistrationWaitlist.activity_id == activity_id,
                RegistrationWaitlist.status == WaitlistStatus.WAITING))).all()
            seats_left = None if activity.max_participants is None else max(0, activity.max_participants - confirmed)
            wait_left = (None if activity.waitlist_max is None
                         else max(0, activity.waitlist_max - len(existing_waitlist)))
            rank = max((entry.allocation_rank or 0 for entry in existing_waitlist), default=0)
            registered = waiting = not_selected = 0
            for application in sorted(applications, key=application_sort_key):
                if seats_left is None or registered < seats_left:
                    application.status = RegistrationStatus.REGISTERED
                    registered += 1
                elif activity.has_waitlist and (wait_left is None or waiting < wait_left):
                    rank += 1
                    session.add(RegistrationWaitlist(
                        activity_id=activity_id, student_id=application.student_id,
                        status=WaitlistStatus.WAITING, joined_at=application.registered_at,
                        ticket_number=application.ticket_number, is_priority=application.is_priority,
                        is_level_priority=application.is_level_priority,
                        used_member_invite=application.used_member_invite, allocation_rank=rank,
                    ))
                    # Transfer, rather than duplicate the student in both public lists.
                    await session.delete(application)
                    waiting += 1
                else:
                    application.status = RegistrationStatus.NOT_SELECTED
                    application.cancelled_at = now
                    application.cancellation_reason = "Priority allocation: not selected"
                    not_selected += 1
            activity.priority_finalized_at = now
            session.add(activity)
            await session.commit()
            return {"activity_id": activity_id, "total_students": len(applications),
                    "final_registered": confirmed + registered,
                    "final_waitlist": len(existing_waitlist) + waiting,
                    "final_not_selected": not_selected}
    except ValidationError as exc:
        if (exc.details or {}).get("code") == "TEAM_REGISTRATION_REQUIRED":
            # A stale job on a team-mode activity must not retry forever.
            return {"skipped": True, "reason": "Team-mode activity"}
        raise
    except Exception:
        # The session context rolls back both outcomes and marker. Use the same
        # scheduler/job identity for retry; startup also recovers unfinished work.
        logging.getLogger(__name__).exception("Priority allocation failed: activity=%s", activity_id)
        if claim_key is not None:
            await release_scheduled_job_claim(claim_key)
        if scheduler.running:
            scheduler.add_job(
                finalize_priority_registrations,
                trigger=DateTrigger(run_date=datetime.now(timezone.utc) + timedelta(seconds=60)),
                id=get_priority_finalization_job_id(activity_id),
                args=[activity_id] + ([claim_key] if claim_key is not None else []),
                replace_existing=True, misfire_grace_time=None,
            )
        raise


async def reschedule_all_pending_expirations(session: AsyncSession) -> dict:
    """
    Re-schedule all pending jobs on server startup.
    
    Since APScheduler uses in-memory jobstore, all jobs are lost on restart.
    This function queries the database for:
    1. PUBLISHED activities with start_date > now + lock_hours → waitlist expiration
    2. Activities starting > 3h from now → three-hours-before reminder (all modes)
    3. Unfinished published/active priority activities, including overdue allocation jobs
    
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
    reminder_scheduled = 0
    priority_scheduled = 0
    
    # =========================================================================
    # 1. Re-schedule waitlist expiration jobs
    # =========================================================================
    # Find all PUBLISHED activities with start_date > now + lock hours
    waitlist_stmt = (
        select(Activity)
        .where(Activity.status == ActivityStatus.PUBLISHED)  # type: ignore[arg-type]
        .where(Activity.registration_mode == "INDIVIDUAL")
        .where(Activity.entry_mode == ActivityEntryMode.REGISTERED)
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
    # 2. Re-schedule three-hours-before reminders for advance registrations
    # =========================================================================
    reminder_threshold = now + timedelta(hours=ATTENDANCE_REMINDER_HOURS_BEFORE)
    reminder_stmt = (
        select(Activity)
        .where(Activity.status.in_([ActivityStatus.PUBLISHED, ActivityStatus.ACTIVE]))  # type: ignore[arg-type]
        .where(Activity.entry_mode == ActivityEntryMode.REGISTERED)
        .where(Activity.start_date > reminder_threshold)  # type: ignore[arg-type]
    )
    for activity in (await session.exec(reminder_stmt)).all():
        assert activity.id is not None, "Activity must have an ID"
        if schedule_attendance_reminder(activity.id, activity.start_date):
            reminder_scheduled += 1

    # =========================================================================
    # 3. Re-schedule priority finalization jobs
    # =========================================================================
    # Recover unfinished shared priority jobs, including the buffer and overdue jobs.
    priority_stmt = (
        select(Activity)
        .where(Activity.status.in_([ActivityStatus.PUBLISHED, ActivityStatus.ACTIVE]))  # type: ignore[arg-type]
        .where(Activity.registration_close.is_not(None))
        .where(Activity.priority_finalized_at.is_(None))
        .where(or_(func.json_array_length(Activity.priority_departments) > 0,
                   func.json_array_length(Activity.priority_academic_levels) > 0))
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
    # 4. Student blocks: consumption jobs + sweeper + startup catch-up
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

    from app.services.team_scheduler import recover_team_jobs
    await recover_team_jobs(session)

    schedule_block_sweeper()

    # Catch up on anything that expired while the app was down.
    # Never let a block-housekeeping failure stop the app from starting.
    block_orgs_updated = 0
    try:
        block_orgs_updated = await BlockService.run_sweep()
    except Exception as exc:
        print(f"⚠️ Block catch-up sweep failed on startup: {exc}")
    
    total_scheduled = (
        waitlist_scheduled + reminder_scheduled + priority_scheduled + block_scheduled
    )

    print(f"🔄 Re-scheduled {total_scheduled} pending jobs on startup:")
    print(f"   - Waitlist expirations: {waitlist_scheduled}")
    print(f"   - Activity reminders: {reminder_scheduled}")
    print(f"   - Priority finalizations: {priority_scheduled}")
    print(f"   - Block consumptions: {block_scheduled} (catch-up updated {block_orgs_updated} orgs)")

    return {
        "total": total_scheduled,
        "waitlist_expirations": waitlist_scheduled,
        "activity_reminders": reminder_scheduled,
        "priority_finalizations": priority_scheduled,
        "block_consumptions": block_scheduled,
        "block_catch_up_orgs": block_orgs_updated,
    }
