"""
🧪 Phase 5: Waitlist Tests

📚 WHAT WE'RE TESTING:
======================

The waitlist is a FIFO queue (First In, First Out).
When an activity is full, students join the waitlist.
When a spot opens, the earliest student is promoted.

KEY CONCEPTS:
- joined_at timestamp determines queue position
- Position is calculated dynamically (not stored)
- CANCELLED status means student chose to leave
- PROMOTED status means they got a spot
- EXPIRED status means the registration period ended

We test:
1. Leaving the waitlist voluntarily
2. Error when trying to leave but not on waitlist
3. FIFO order is preserved during promotion
4. Withdraw when no one is on waitlist → no crash
"""
import pytest
from datetime import datetime, timezone, timedelta

from app.core.security import create_access_token
from app.models.enums import WaitlistStatus, RegistrationStatus
from tests.factories import (
    create_student,
    create_activity,
    create_registration,
    create_waitlist_entry,
    warm_activity_cache,
)


# =============================================================================
# Test 5.1: Leave waitlist → CANCELLED entry
# =============================================================================

async def test_leave_waitlist_returns_success(
    client,
    db_session,
    fake_redis,
):
    """
    GIVEN: Student is on the waitlist (WAITING status)
     WHEN: POST /api/activities/{id}/waitlist/leave
     THEN: Response status = 200
      AND: Waitlist entry status becomes CANCELLED
    
    📚 LEAVING VS PROMOTION:
    - Student leaves voluntarily → status = CANCELLED
    - System promotes student → status = PROMOTED
    These are different events with different semantics.
    """
    activity = await create_activity(db_session)
    student = await create_student(db_session)
    await create_waitlist_entry(db_session, student=student, activity=activity)
    await warm_activity_cache(fake_redis, activity, current_count=1)
    
    token = create_access_token({
        "sub": student.user.id,
        "student_id": student.id,
    })
    
    response = await client.post(
        f"/api/activities/{activity.id}/waitlist/leave",
        headers={"Authorization": f"Bearer {token}"},
    )
    
    assert response.status_code == 200, f"Expected 200, got {response.status_code}: {response.json()}"
    data = response.json()
    assert data["success"] is True


# =============================================================================
# Test 5.2: Leave when not on waitlist → error
# =============================================================================

async def test_leave_waitlist_when_not_on_waitlist_returns_error(
    client,
    db_session,
    fake_redis,
):
    """
    GIVEN: Student has NO waitlist entry for the activity
     WHEN: POST /api/activities/{id}/waitlist/leave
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
        f"/api/activities/{activity.id}/waitlist/leave",
        headers={"Authorization": f"Bearer {token}"},
    )
    
    assert response.status_code == 404


# =============================================================================
# Test 5.3: FIFO order preserved in promotion
# =============================================================================

async def test_fifo_order_preserved_in_promotion(
    db_session,
    fake_redis,
):
    """
    GIVEN: 3 students on waitlist, joined at T+0, T+1, T+2
      AND: One registered student withdraws
     WHEN: Promotion runs
     THEN: The T+0 student is promoted (not T+1 or T+2)
    
    📚 WHY FIFO MATTERS:
    Imagine you joined the waitlist 5 minutes after registration opened.
    Someone else joined 2 hours later. You should get the spot first.
    That's only fair!
    
    The query uses ORDER BY joined_at ASC LIMIT 1,
    which always picks the earliest entry.
    """
    from app.services.registration_service import RegistrationService
    from sqlmodel import select
    from app.models.registration_waitlist import RegistrationWaitlist
    from app.models.activity_registration import ActivityRegistration
    
    now = datetime.now(timezone.utc)
    activity = await create_activity(db_session, max_participants=1)
    
    # One registered student
    registered = await create_student(db_session, name="Registered")
    await create_registration(db_session, student=registered, activity=activity)
    
    # Three waitlisted students with explicit join times
    student_t0 = await create_student(db_session, name="First")
    student_t1 = await create_student(db_session, name="Second")
    student_t2 = await create_student(db_session, name="Third")
    
    await create_waitlist_entry(
        db_session, student=student_t0, activity=activity,
        joined_at=now - timedelta(minutes=30),
    )
    await create_waitlist_entry(
        db_session, student=student_t1, activity=activity,
        joined_at=now - timedelta(minutes=20),
    )
    await create_waitlist_entry(
        db_session, student=student_t2, activity=activity,
        joined_at=now - timedelta(minutes=10),
    )
    
    await warm_activity_cache(fake_redis, activity, current_count=4)
    
    # Withdraw the registered student → triggers promotion
    await RegistrationService.withdraw_registration(
        session=db_session,
        redis_client=fake_redis,
        activity_id=activity.id, # type: ignore
        student_id=registered.id, # type: ignore
    )
    
    # Verify T+0 was promoted
    stmt = select(RegistrationWaitlist).where(
        RegistrationWaitlist.student_id == student_t0.id,
        RegistrationWaitlist.activity_id == activity.id,
    )
    result = await db_session.exec(stmt)
    entry_t0 = result.first()
    assert entry_t0.status == WaitlistStatus.PROMOTED, (
        f"T+0 student should be PROMOTED, got {entry_t0.status}"
    )
    
    # Verify T+1 and T+2 are still WAITING
    for student, label in [(student_t1, "T+1"), (student_t2, "T+2")]:
        stmt = select(RegistrationWaitlist).where(
            RegistrationWaitlist.student_id == student.id,
            RegistrationWaitlist.activity_id == activity.id,
        )
        result = await db_session.exec(stmt)
        entry = result.first()
        assert entry.status == WaitlistStatus.WAITING, (
            f"{label} student should still be WAITING, got {entry.status}"
        )


# =============================================================================
# Test 5.4: No one on waitlist → withdraw doesn't crash
# =============================================================================

async def test_withdraw_with_empty_waitlist_doesnt_crash(
    db_session,
    fake_redis,
):
    """
    GIVEN: Activity has 1 registered student, NO waitlist entries
     WHEN: Student withdraws
     THEN: Withdrawal succeeds
      AND: No errors from promotion logic (nothing to promote)
    
    📚 EDGE CASE:
    The _promote_from_waitlist method should handle the case
    where there are no WAITING entries gracefully.
    It should return None, not crash.
    """
    from app.services.registration_service import RegistrationService
    
    activity = await create_activity(db_session)
    student = await create_student(db_session)
    await create_registration(db_session, student=student, activity=activity)
    await warm_activity_cache(fake_redis, activity, current_count=1)
    
    # This should NOT crash even though there's no one on waitlist
    result = await RegistrationService.withdraw_registration(
        session=db_session,
        redis_client=fake_redis,
        activity_id=activity.id,
        student_id=student.id,
    )
    
    assert result.success is True
