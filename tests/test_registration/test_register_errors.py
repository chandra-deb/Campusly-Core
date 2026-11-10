"""
🧪 Phase 3: Registration Error/Validation Tests

📚 WHAT WE'RE TESTING:
======================

These tests verify that registration FAILS when it should.
This is equally important as happy paths because:
- Users will try to register for draft activities
- Users will try to register after the window closes
- Users will try to game the system

Each test follows the pattern:
GIVEN: An invalid scenario
WHEN: Student tries to register
THEN: We get the correct error code and message

WHY ERROR TESTS MATTER:
In production, your registration endpoint will be hit by hundreds
of students simultaneously. If your validation is weak, you'll get
corrupted data, phantom registrations, and angry students.
"""
import pytest
from datetime import datetime, timezone, timedelta

from app.core.security import create_access_token
from app.models.enums import Department, ActivityStatus, RegistrationStatus
from tests.factories import (
    create_student,
    create_activity,
    create_registration,
    warm_activity_cache,
)


# =============================================================================
# Test 3.1: Register for DRAFT activity → error
# =============================================================================

async def test_register_draft_activity_returns_error(
    client,
    student_with_token,
    draft_activity,
    fake_redis,
):
    """
    GIVEN: Activity with status=DRAFT (not yet published)
     WHEN: POST /api/activities/{id}/register
     THEN: Response status = 400
      AND: Error message indicates activity not available
    
    📚 WHY THIS MATTERS:
    A DRAFT activity isn't ready for students yet. The president
    might still be editing it. We must block registration.
    
    NOTE: The atomic path checks the Redis cache. For a DRAFT activity,
    there's no cache → it falls back to DB check.
    """
    student, token = student_with_token
    
    response = await client.post(
        f"/api/activities/{draft_activity.id}/register",
        headers={"Authorization": f"Bearer {token}"},
    )
    
    # Should fail with 400 (ValidationError)
    assert response.status_code == 400, f"Expected 400, got {response.status_code}: {response.json()}"


# =============================================================================
# Test 3.2: Register before registration_open → error
# =============================================================================

async def test_register_before_registration_open_returns_error(
    client,
    student_with_token,
    not_yet_open_activity,
):
    """
    GIVEN: Activity with registration_open = tomorrow (not yet open)
     WHEN: POST /api/activities/{id}/register
     THEN: Response status = 400
      AND: Error mentions registration not yet open
    
    📚 REGISTRATION WINDOW:
    Activities have a registration_open and registration_close time.
    Students can only register within this window.
    """
    student, token = student_with_token
    
    response = await client.post(
        f"/api/activities/{not_yet_open_activity.id}/register",
        headers={"Authorization": f"Bearer {token}"},
    )
    
    assert response.status_code == 400, f"Expected 400, got {response.status_code}: {response.json()}"
    data = response.json()
    assert "not opened" in data["message"].lower() or "opens" in data["message"].lower()


# =============================================================================
# Test 3.3: Register after registration_close → error
# =============================================================================

async def test_register_after_registration_close_returns_error(
    client,
    student_with_token,
    closed_registration_activity,
):
    """
    GIVEN: Activity with registration_close = 1 hour ago (window closed)
     WHEN: POST /api/activities/{id}/register
     THEN: Response status = 400
      AND: Error mentions registration closed
    """
    student, token = student_with_token
    
    response = await client.post(
        f"/api/activities/{closed_registration_activity.id}/register",
        headers={"Authorization": f"Bearer {token}"},
    )
    
    assert response.status_code == 400, f"Expected 400, got {response.status_code}: {response.json()}"
    data = response.json()
    assert "closed" in data["message"].lower()


# =============================================================================
# Test 3.4: Register for COMPLETED activity → error
# =============================================================================

@pytest.mark.parametrize("status", [ActivityStatus.COMPLETED, ActivityStatus.CANCELLED])
async def test_register_finished_activity_returns_error(client, db_session, student_with_token, status):
    """A cold Redis cache must query the test DB and reject finished activities."""
    activity = await create_activity(db_session, status=status)
    _, token = student_with_token
    response = await client.post(
        f"/api/activities/{activity.id}/register",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 400
    assert "not available" in response.json()["message"].lower()


# =============================================================================
# Test 3.6: Activity is full with no waitlist → error
# =============================================================================

async def test_register_full_activity_no_waitlist_returns_error(
    client,
    db_session,
    fake_redis,
):
    """
    GIVEN: Activity with max_participants=1, has_waitlist=False
      AND: 1 student already registered (activity is full)
     WHEN: Another student tries to register
     THEN: Response status = 400
      AND: Error mentions activity is full
    
    📚 DIFFERENCE FROM WAITLIST TEST:
    When has_waitlist=False and the activity is full, the Lua script
    returns {error: "FULL"} instead of WAITLIST status.
    """
    # Create activity with no waitlist
    activity = await create_activity(
        db_session,
        max_participants=1,
        has_waitlist=False,
        waitlist_max=None,
    )
    
    # Fill the activity
    filler = await create_student(db_session, name="Filler Student")
    await create_registration(db_session, student=filler, activity=activity)
    await warm_activity_cache(fake_redis, activity, current_count=1)
    
    # Try to register a new student
    new_student = await create_student(db_session, name="Blocked Student")
    token = create_access_token({
        "sub": new_student.user.id,
        "student_id": new_student.id,
    })
    
    response = await client.post(
        f"/api/activities/{activity.id}/register",
        headers={"Authorization": f"Bearer {token}"},
    )
    
    assert response.status_code == 400, f"Expected 400, got {response.status_code}: {response.json()}"
    data = response.json()
    assert "full" in data["message"].lower()


# =============================================================================
# Test 3.7: Re-registration after withdrawal → error (legacy path)
# =============================================================================

async def test_reregistration_after_withdrawal_via_legacy_returns_error(
    db_session,
    student_with_token,
    activity_with_cache,
):
    """
    GIVEN: Student previously withdrew from an activity
     WHEN: Student tries to register again (via legacy service)
     THEN: ValidationError is raised
    
    📚 BUSINESS RULE:
    Once you withdraw, you CANNOT re-register for the same activity.
    This prevents gaming (register → withdraw → re-register for
    better position). The legacy path checks for this in Phase 1
    validation (before acquiring the lock).
    """
    from app.services.registration_service import RegistrationService
    from app.exceptions import ValidationError
    
    student, token = student_with_token
    activity = activity_with_cache
    
    # Create a withdrawn registration
    await create_registration(
        db_session,
        student=student,
        activity=activity,
        status=RegistrationStatus.WITHDRAWN,
    )
    
    # Try to register again → should fail
    with pytest.raises(ValidationError, match="previously withdrew"):
        await RegistrationService.register_for_activity(
            session=db_session,
            activity_id=activity.id,
            student_id=student.id,
        )


# =============================================================================
# Test 3.8: Register without authentication → 403
# =============================================================================

async def test_register_without_auth_returns_error(
    client,
    activity_with_cache,
):
    """
    GIVEN: No JWT token provided
     WHEN: POST /api/activities/{id}/register
     THEN: Response status = 403 (Forbidden — no credentials)
    
    📚 FastAPI's HTTPBearer returns 403 when no token is provided.
    """
    response = await client.post(
        f"/api/activities/{activity_with_cache.id}/register",
    )
    
    assert response.status_code == 403
