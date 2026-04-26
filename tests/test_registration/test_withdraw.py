"""
🧪 Phase 4: Withdrawal Tests

📚 WHAT WE'RE TESTING:
======================

Withdrawal is COMPLEX because your system has TWO paths:
1. FAST PATH (Redis-only): Registration is still pending in Redis,
   hasn't been synced to DB yet → cancel it in Redis
2. STANDARD PATH (DB): Registration is in the database →
   update status + promote from waitlist + sync Redis

We also test the LOCKDOWN logic:
- Withdrawals are blocked within WITHDRAWAL_LOCKDOWN_HOURS (1 hour)
  before the activity starts.
- This prevents last-minute dropouts that can't be backfilled.

IMPORTANT CONCEPT — Waitlist Promotion:
When someone withdraws, the system automatically promotes
the FIRST person in the waitlist (FIFO ordering by joined_at).
"""
import pytest
from datetime import datetime, timezone, timedelta

from app.core.security import create_access_token
from app.utils.datetime_utils import ensure_timezone_aware
from app.models.enums import RegistrationStatus, WaitlistStatus, ActivityStatus, Department
from tests.factories import (
    create_student,
    create_activity,
    create_registration,
    create_waitlist_entry,
    warm_activity_cache,
)


# =============================================================================
# Test 4.1: Withdraw from REGISTERED → WITHDRAWN
# =============================================================================

async def test_withdraw_registered_returns_success(
    client,
    db_session,
    fake_redis,
):
    """
    GIVEN: A student with REGISTERED status for an activity
     WHEN: POST /api/activities/{id}/withdraw
     THEN: Response status = 200
      AND: response.success is True
    
    📚 HOW WITHDRAWAL WORKS:
    1. Check Redis for fast-path (pending registration)
    2. If not in Redis, check DB for active registration
    3. Update status to WITHDRAWN, set withdrawn_at
    4. Promote next waitlisted student (if any)
    5. Sync Redis state
    """
    # Create the complete setup
    activity = await create_activity(db_session)
    student = await create_student(db_session)
    await create_registration(db_session, student=student, activity=activity)
    await warm_activity_cache(fake_redis, activity, current_count=1)
    
    token = create_access_token({
        "sub": student.user.id,
        "student_id": student.id,
    })
    
    # Need to use get_student_profile which checks user type first
    # The withdraw endpoint uses Depends(get_student_profile) which needs
    # the full auth chain → we test via HTTP
    response = await client.post(
        f"/api/activities/{activity.id}/withdraw",
        headers={"Authorization": f"Bearer {token}"},
    )
    
    assert response.status_code == 200, f"Expected 200, got {response.status_code}: {response.json()}"
    data = response.json()
    assert data["success"] is True
    assert "withdrawn" in data["message"].lower() or "cancel" in data["message"].lower()


# =============================================================================
# Test 4.2: Withdraw promotes next waitlisted student (FIFO)
# =============================================================================

async def test_withdraw_promotes_earliest_waitlisted_student(
    db_session,
    fake_redis,
):
    """
    GIVEN: Activity at capacity with 2 students on waitlist
      AND: StudentA joined waitlist first (T+0), StudentB joined second (T+1)
      AND: RegisteredStudentX withdraws
     WHEN: Withdrawal is processed
     THEN: StudentA gets promoted (FIFO — earliest joined_at wins)
      AND: StudentA's waitlist status becomes PROMOTED
      AND: StudentA now has an ActivityRegistration with REGISTERED status
      AND: StudentB remains WAITING
    
    📚 FIFO PROMOTION:
    This is one of the most important business rules.
    The waitlist is a QUEUE (first-in, first-out).
    The student who joined FIRST gets promoted FIRST.
    
    The _promote_from_waitlist method queries:
    SELECT * FROM registration_waitlist
    WHERE activity_id = ? AND status = 'WAITING'
    ORDER BY joined_at ASC
    LIMIT 1
    FOR UPDATE
    """
    from app.services.registration_service import RegistrationService
    
    now = datetime.now(timezone.utc)
    
    # Setup: Activity with capacity=2
    activity = await create_activity(db_session, max_participants=2)
    
    # Two registered students
    reg_student = await create_student(db_session, name="Registered Guy")
    await create_registration(db_session, student=reg_student, activity=activity)
    
    other_registered = await create_student(db_session, name="Other Registered")
    await create_registration(db_session, student=other_registered, activity=activity)
    
    # Two waitlisted students (StudentA first, StudentB second)
    student_a = await create_student(db_session, name="Waitlist First")
    student_b = await create_student(db_session, name="Waitlist Second")
    
    await create_waitlist_entry(
        db_session,
        student=student_a,
        activity=activity,
        joined_at=now - timedelta(minutes=10),  # Joined first
    )
    await create_waitlist_entry(
        db_session,
        student=student_b,
        activity=activity,
        joined_at=now - timedelta(minutes=5),  # Joined second
    )
    
    # Warm cache
    await warm_activity_cache(fake_redis, activity, current_count=4)  # 2 registered + 2 waitlist
    
    # Withdraw the first registered student
    result = await RegistrationService.withdraw_registration(
        session=db_session,
        redis_client=fake_redis,
        activity_id=activity.id,
        student_id=reg_student.id,
    )
    
    assert result.success is True
    
    # Verify: StudentA should be promoted
    from sqlmodel import select
    from app.models.registration_waitlist import RegistrationWaitlist
    from app.models.activity_registration import ActivityRegistration
    
    # Check StudentA's waitlist entry → should be PROMOTED
    stmt = select(RegistrationWaitlist).where(
        RegistrationWaitlist.student_id == student_a.id,
        RegistrationWaitlist.activity_id == activity.id,
    )
    result_a = await db_session.exec(stmt)
    waitlist_a = result_a.first()
    assert waitlist_a is not None
    assert waitlist_a.status == WaitlistStatus.PROMOTED, (
        f"StudentA should be PROMOTED but is {waitlist_a.status}"
    )
    
    # Check StudentA has a new registration
    stmt = select(ActivityRegistration).where(
        ActivityRegistration.student_id == student_a.id,
        ActivityRegistration.activity_id == activity.id,
        ActivityRegistration.status == RegistrationStatus.REGISTERED,
    )
    result_reg = await db_session.exec(stmt)
    reg_a = result_reg.first()
    assert reg_a is not None, "StudentA should have a new REGISTERED record after promotion"
    assert ensure_timezone_aware(reg_a.registered_at) == ensure_timezone_aware(waitlist_a.joined_at), (
        "Promoted registrations must preserve the original waitlist joined_at "
        "timestamp so later priority finalization keeps FIFO order."
    )
    
    # Check StudentB is still WAITING
    stmt = select(RegistrationWaitlist).where(
        RegistrationWaitlist.student_id == student_b.id,
        RegistrationWaitlist.activity_id == activity.id,
    )
    result_b = await db_session.exec(stmt)
    waitlist_b = result_b.first()
    assert waitlist_b is not None
    assert waitlist_b.status == WaitlistStatus.WAITING, (
        f"StudentB should still be WAITING but is {waitlist_b.status}"
    )


async def test_priority_activity_withdraw_promotes_priority_department_before_earlier_non_priority(
    db_session,
    fake_redis,
):
    """
    GIVEN: A priority activity where CST/EIE/AI should outrank OTHERS
      AND: An OTHERS student has an earlier waitlist timestamp
      AND: A CST student has a later waitlist timestamp
     WHEN: A registered student withdraws and one seat opens
     THEN: The CST student is promoted first

    This protects the post-finalization case where non-priority students were
    demoted to waitlist with early timestamps, then later withdrawals could
    otherwise promote them ahead of priority-department students.
    """
    from app.services.registration_service import RegistrationService
    from sqlmodel import select
    from app.models.registration_waitlist import RegistrationWaitlist
    from app.models.activity_registration import ActivityRegistration

    now = datetime.now(timezone.utc)
    activity = await create_activity(
        db_session,
        max_participants=1,
        priority_departments=[Department.CST.value, Department.EIE.value, Department.AI.value],
    )

    registered_student = await create_student(
        db_session,
        name="Registered Priority Student",
        department=Department.CST,
    )
    await create_registration(db_session, student=registered_student, activity=activity)

    non_priority_waiter = await create_student(
        db_session,
        name="Maria-like Non Priority",
        department=Department.OTHERS,
    )
    priority_waiter = await create_student(
        db_session,
        name="Priority Waiter",
        department=Department.CST,
    )

    non_priority_entry = await create_waitlist_entry(
        db_session,
        student=non_priority_waiter,
        activity=activity,
        joined_at=now - timedelta(minutes=10),
    )
    priority_entry = await create_waitlist_entry(
        db_session,
        student=priority_waiter,
        activity=activity,
        joined_at=now - timedelta(minutes=5),
    )

    await warm_activity_cache(fake_redis, activity, current_count=3)

    result = await RegistrationService.withdraw_registration(
        session=db_session,
        redis_client=fake_redis,
        activity_id=activity.id,
        student_id=registered_student.id,
    )

    assert result.success is True

    stmt = select(ActivityRegistration).where(
        ActivityRegistration.student_id == priority_waiter.id,
        ActivityRegistration.activity_id == activity.id,
        ActivityRegistration.status == RegistrationStatus.REGISTERED,
    )
    priority_reg = (await db_session.exec(stmt)).first()
    assert priority_reg is not None, "Priority-department waiter should be promoted first"
    assert ensure_timezone_aware(priority_reg.registered_at) == ensure_timezone_aware(
        priority_entry.joined_at
    )
    assert priority_reg.is_priority is True

    stmt = select(RegistrationWaitlist).where(
        RegistrationWaitlist.student_id == priority_waiter.id,
        RegistrationWaitlist.activity_id == activity.id,
    )
    priority_waitlist = (await db_session.exec(stmt)).first()
    assert priority_waitlist is not None
    assert priority_waitlist.status == WaitlistStatus.PROMOTED

    stmt = select(RegistrationWaitlist).where(
        RegistrationWaitlist.student_id == non_priority_waiter.id,
        RegistrationWaitlist.activity_id == activity.id,
    )
    non_priority_waitlist = (await db_session.exec(stmt)).first()
    assert non_priority_waitlist is not None
    assert non_priority_waitlist.status == WaitlistStatus.WAITING
    assert ensure_timezone_aware(non_priority_waitlist.joined_at) == ensure_timezone_aware(
        non_priority_entry.joined_at
    )


# =============================================================================
# Test 4.3: Withdraw when not registered → error
# =============================================================================

async def test_withdraw_when_not_registered_returns_error(
    client,
    db_session,
    fake_redis,
):
    """
    GIVEN: Student has NO active registration for the activity
     WHEN: POST /api/activities/{id}/withdraw
     THEN: Response status = 404
    """
    activity = await create_activity(db_session)
    student = await create_student(db_session)
    await warm_activity_cache(fake_redis, activity)
    
    token = create_access_token({
        "sub": student.user.id,
        "student_id": student.id,
    })
    
    response = await client.post(
        f"/api/activities/{activity.id}/withdraw",
        headers={"Authorization": f"Bearer {token}"},
    )
    
    assert response.status_code == 404, f"Expected 404, got {response.status_code}: {response.json()}"


# =============================================================================
# Test 4.4: Withdraw already withdrawn → error
# =============================================================================

async def test_withdraw_already_withdrawn_returns_error(
    client,
    db_session,
    fake_redis,
):
    """
    GIVEN: Student's registration status is already WITHDRAWN
     WHEN: POST /api/activities/{id}/withdraw
     THEN: Response status = 404 (no ACTIVE registration found)
    
    📚 The service looks for status=REGISTERED.
    A WITHDRAWN registration doesn't match, so it returns 404.
    """
    activity = await create_activity(db_session)
    student = await create_student(db_session)
    await create_registration(
        db_session,
        student=student,
        activity=activity,
        status=RegistrationStatus.WITHDRAWN,
    )
    await warm_activity_cache(fake_redis, activity)
    
    token = create_access_token({
        "sub": student.user.id,
        "student_id": student.id,
    })
    
    response = await client.post(
        f"/api/activities/{activity.id}/withdraw",
        headers={"Authorization": f"Bearer {token}"},
    )
    
    assert response.status_code == 404


# =============================================================================
# Test 4.5: Withdraw past deadline → error
# =============================================================================

async def test_withdraw_past_deadline_returns_error(
    client,
    db_session,
    lockdown_activity,
):
    """
    GIVEN: Activity starts in 30 minutes (lockdown deadline has passed)
      AND: Student is REGISTERED
     WHEN: POST /api/activities/{id}/withdraw
     THEN: Response status = 400
      AND: Error mentions deadline
    
    📚 LOCKDOWN LOGIC:
    WITHDRAWAL_LOCKDOWN_HOURS = 1
    deadline = start_date - 1 hour
    
    If now >= deadline, withdrawal is BLOCKED.
    
    Why? Because if someone drops out 10 minutes before the event,
    there's no time to promote someone from waitlist. The organizers
    already prepared for the registered count.
    """
    activity = lockdown_activity
    student = await create_student(db_session)
    await create_registration(db_session, student=student, activity=activity)
    
    token = create_access_token({
        "sub": student.user.id,
        "student_id": student.id,
    })
    
    response = await client.post(
        f"/api/activities/{activity.id}/withdraw",
        headers={"Authorization": f"Bearer {token}"},
    )
    
    assert response.status_code == 400, f"Expected 400, got {response.status_code}: {response.json()}"
    data = response.json()
    assert "deadline" in data["message"].lower()


# =============================================================================
# Test 4.6: Withdraw from COMPLETED activity → error
# =============================================================================

async def test_withdraw_from_completed_activity_returns_error(
    db_session,
    fake_redis,
):
    """
    GIVEN: Activity with status=COMPLETED
      AND: Student has active registration
     WHEN: Withdrawal attempted via service
     THEN: ValidationError is raised
    """
    from app.services.registration_service import RegistrationService
    from app.exceptions import ValidationError
    
    now = datetime.now(timezone.utc)
    activity = await create_activity(
        db_session,
        status=ActivityStatus.COMPLETED,
        start_date=now - timedelta(days=2),
        end_date=now - timedelta(days=1),
    )
    student = await create_student(db_session)
    await create_registration(db_session, student=student, activity=activity)
    await warm_activity_cache(fake_redis, activity, current_count=1)
    
    with pytest.raises(ValidationError):
        await RegistrationService.withdraw_registration(
            session=db_session,
            redis_client=fake_redis,
            activity_id=activity.id,
            student_id=student.id,
        )
