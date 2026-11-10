"""
🧪 Phase 6: President Cancel Tests

📚 WHAT WE'RE TESTING:
======================

Presidents can cancel any student's registration in their activity.
This is an ADMINISTRATIVE action (not a student self-withdrawal).

Key differences from student withdrawal:
- President specifies WHO to cancel (student_id in URL path)
- President MUST provide a reason (required field)
- cancelled_by tracks who did it (audit trail)
- The permission check goes through ActivityPermissionVerifier
  (must be president of the org that owns the activity)

This is your RBAC (Role-Based Access Control) in action:
- Student → can only withdraw THEMSELVES
- President → can cancel ANYONE in their org's activities
- Admin → can cancel ANYONE (admin override)
"""
import pytest
from datetime import datetime, timezone

from app.core.security import create_access_token
from app.models.enums import RegistrationStatus
from tests.factories import (
    create_student,
    create_activity,
    create_registration,
    create_waitlist_entry,
    warm_activity_cache,
)


# =============================================================================
# Test 6.1: President cancels registration → CANCELLED + reason
# =============================================================================

async def test_president_cancels_registration_with_reason(
    client,
    db_session,
    president_with_token,
    fake_redis,
):
    """
    GIVEN: Student registered for activity in president's org
      AND: President authenticated with valid JWT
     WHEN: POST /api/activities/{id}/registrations/{student_id}/cancel
           Body: { "reason": "Violated code of conduct" }
     THEN: Response status = 200
      AND: Registration status == CANCELLED
      AND: reason is recorded
    
    📚 AUDIT TRAIL:
    The system records WHO cancelled (cancelled_by),
    WHEN (cancelled_at), and WHY (cancellation_reason).
    This is important for accountability.
    """
    president_student, president_user, org, president_token = president_with_token
    
    # Create an activity in the president's org
    activity = await create_activity(db_session, org=org, created_by=org.created_by)
    await warm_activity_cache(fake_redis, activity, current_count=1)
    
    # Register a student
    student = await create_student(db_session, name="Regular Student")
    await create_registration(db_session, student=student, activity=activity)
    
    response = await client.post(
        f"/api/activities/{activity.id}/registrations/{student.id}/cancel",
        headers={"Authorization": f"Bearer {president_token}"},
        json={"reason": "Violated code of conduct"},
    )
    
    assert response.status_code == 200, f"Expected 200, got {response.status_code}: {response.json()}"
    data = response.json()
    assert data["success"] is True
    assert data["student_id"] == student.id
    assert data["reason"] == "Violated code of conduct"


# =============================================================================
# Test 6.2: Cancel promotes next waitlisted
# =============================================================================

async def test_cancel_promotes_next_waitlisted_student(
    db_session,
    fake_redis,
):
    """
    GIVEN: Activity at capacity with 1 student on waitlist
      AND: President cancels one registered student
     WHEN: Cancellation is processed
     THEN: Waitlisted student gets promoted
    
    📚 Same promotion logic as withdrawal — FIFO.
    The cancel_registration method calls _promote_from_waitlist internally.
    """
    from app.services.registration_service import RegistrationService
    from sqlmodel import select
    from app.models.registration_waitlist import RegistrationWaitlist
    from app.models.activity_registration import ActivityRegistration
    
    now = datetime.now(timezone.utc)
    activity = await create_activity(db_session, max_participants=1)
    
    # One registered student
    registered = await create_student(db_session, name="To Be Cancelled")
    await create_registration(db_session, student=registered, activity=activity)
    
    # One on waitlist
    waitlisted = await create_student(db_session, name="Waiting Student")
    await create_waitlist_entry(db_session, student=waitlisted, activity=activity)
    
    await warm_activity_cache(fake_redis, activity, current_count=2)
    
    # President cancels the registration
    result = await RegistrationService.cancel_registration(
        session=db_session,
        redis_client=fake_redis,
        activity_id=activity.id,
        student_id=registered.id,
        cancelled_by_user_id=activity.created_by,
        reason="Test cancellation",
    )
    
    assert result.success is True
    
    # Verify waitlisted student was promoted
    stmt = select(RegistrationWaitlist).where(
        RegistrationWaitlist.student_id == waitlisted.id,
        RegistrationWaitlist.activity_id == activity.id,
    )
    r = await db_session.exec(stmt)
    entry = r.first()
    assert entry.status == WaitlistStatus.PROMOTED
    
    # Verify promoted student has a registration
    stmt = select(ActivityRegistration).where(
        ActivityRegistration.student_id == waitlisted.id,
        ActivityRegistration.activity_id == activity.id,
        ActivityRegistration.status == RegistrationStatus.REGISTERED,
    )
    r = await db_session.exec(stmt)
    reg = r.first()
    assert reg is not None, "Promoted student should have a REGISTERED record"


# =============================================================================
# Test 6.3: Non-president cannot cancel → 403
# =============================================================================

async def test_non_president_cannot_cancel_registration(
    client,
    db_session,
    fake_redis,
):
    """
    GIVEN: A regular student (not president) with valid JWT
     WHEN: POST /api/activities/{id}/registrations/{student_id}/cancel
     THEN: Response status = 403
    
    📚 PERMISSION CHECK:
    The endpoint uses ActivityPermissionVerifier which checks:
    1. Is user admin? → allowed
    2. Is user president of the org that owns this activity? → allowed
    3. Otherwise → AuthorizationError (403)
    """
    activity = await create_activity(db_session)
    await warm_activity_cache(fake_redis, activity)
    
    # Register a student
    target_student = await create_student(db_session, name="Target")
    await create_registration(db_session, student=target_student, activity=activity)
    
    # Another regular student tries to cancel
    attacker = await create_student(db_session, name="Not President")
    attacker_token = create_access_token({
        "sub": attacker.user.id,
        "student_id": attacker.id,
    })
    
    response = await client.post(
        f"/api/activities/{activity.id}/registrations/{target_student.id}/cancel",
        headers={"Authorization": f"Bearer {attacker_token}"},
        json={"reason": "I want their spot"},
    )
    
    assert response.status_code == 403, f"Expected 403, got {response.status_code}: {response.json()}"


# =============================================================================
# Test 6.4: Cancel non-existent registration → 404
# =============================================================================

async def test_cancel_nonexistent_registration_returns_error(
    db_session,
    fake_redis,
):
    """
    GIVEN: No active registration for the specified student
     WHEN: President tries to cancel
     THEN: NotFoundError is raised (404)
    """
    from app.services.registration_service import RegistrationService
    from app.exceptions import NotFoundError
    
    activity = await create_activity(db_session)
    student = await create_student(db_session)
    await warm_activity_cache(fake_redis, activity)
    
    with pytest.raises(NotFoundError, match="No active registration"):
        await RegistrationService.cancel_registration(
            session=db_session,
            redis_client=fake_redis,
            activity_id=activity.id,
            student_id=student.id,
            cancelled_by_user_id="admin-user-id",
            reason="Testing",
        )


# Import for WaitlistStatus (used in test 6.2)
from app.models.enums import WaitlistStatus
