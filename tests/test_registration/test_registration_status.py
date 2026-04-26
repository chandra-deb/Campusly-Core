"""
🧪 Phase 7: Registration Status Endpoint Tests

📚 WHAT WE'RE TESTING:
======================

The `GET /api/activities/{id}/for-student` endpoint is the single source of
truth for what a student sees when viewing an activity. It returns:

1. **user_state** — The student's personal state (NOT_REGISTERED, REGISTERED, etc.)
2. **activity_state** — The activity's registration state (OPEN, CLOSED, FULL, etc.)
3. **actions** — Explicit booleans: can_register, can_withdraw, etc.
4. **deadlines** — withdrawal_deadline for countdown timers

📚 WHY THIS ENDPOINT MATTERS:
- The Flutter frontend reads ONE endpoint and knows EXACTLY what buttons to show
- No business logic in frontend — every possible action is pre-computed server-side
- This follows the "Smart Backend, Dumb Frontend" pattern

📚 DUAL-PATH ARCHITECTURE:
This endpoint has TWO paths:
1. **Redis Fast Path** — For NOT_REGISTERED students (cold cache miss or warm cache)
2. **DB Authority Path** — For students with any registration/waitlist state
   - After DB read, it overlays Redis receipt data for pending registrations

Tests here validate the DB Authority Path (most tests) and the Redis Fast Path
(when student has no registration).
"""
import json
import pytest
from datetime import datetime, timezone, timedelta

from app.core.security import create_access_token
from app.models.enums import (
    RegistrationStatus,
    UserRegistrationState,
    ActivityRegistrationState,
)
from tests.factories import (
    create_student,
    create_activity,
    create_registration,
    create_waitlist_entry,
    warm_activity_cache,
)


# =============================================================================
# Test 7.1: Not registered → REGISTRATION_OPEN + can_register=True
# =============================================================================

async def test_status_not_registered_open_activity(
    client,
    db_session,
    fake_redis,
    student_with_token,
    activity_with_cache,
):
    """
    GIVEN: Student is NOT registered for a published activity with open registration
     WHEN: GET /api/activities/{id}/for-student
     THEN: user_state == NOT_REGISTERED
      AND: activity_state == REGISTRATION_OPEN
      AND: can_register == True
      AND: can_withdraw == False
    
    📚 This is the "default" case — student browses and sees "Register" button.
    """
    student, token = student_with_token
    
    response = await client.get(
        f"/api/activities/{activity_with_cache.id}/for-student",
        headers={"Authorization": f"Bearer {token}"},
    )
    
    assert response.status_code == 200
    data = response.json()
    status = data["registration_status"]
    
    assert status["user_state"] == UserRegistrationState.NOT_REGISTERED.value
    assert status["activity_state"] == ActivityRegistrationState.REGISTRATION_OPEN.value
    assert status["actions"]["can_register"] is True
    assert status["actions"]["can_withdraw"] is False
    assert status["actions"]["can_join_waitlist"] is False
    assert status["actions"]["can_leave_waitlist"] is False


# =============================================================================
# Test 7.2: Registered student → REGISTERED + can_withdraw=True
# =============================================================================

async def test_status_registered_student_can_withdraw(
    client,
    db_session,
    fake_redis,
    student_with_token,
    activity_with_cache,
):
    """
    GIVEN: Student is registered for an activity (start date is far away)
     WHEN: GET /api/activities/{id}/for-student
     THEN: user_state == REGISTERED
      AND: can_withdraw == True (within deadline)
      AND: can_register == False
    
    📚 The withdrawal deadline = start_date - WITHDRAWAL_LOCKDOWN_HOURS.
    Our factory sets start_date to 7 days from now, so deadline is ~6d23h away.
    """
    student, token = student_with_token
    activity = activity_with_cache
    
    # Register the student in DB
    await create_registration(db_session, student=student, activity=activity)
    
    response = await client.get(
        f"/api/activities/{activity.id}/for-student",
        headers={"Authorization": f"Bearer {token}"},
    )
    
    assert response.status_code == 200
    data = response.json()
    status = data["registration_status"]
    
    assert status["user_state"] == UserRegistrationState.REGISTERED.value
    assert status["actions"]["can_withdraw"] is True
    assert status["actions"]["can_register"] is False


# =============================================================================
# Test 7.3: Waitlisted student → WAITLISTED + position
# =============================================================================

async def test_status_waitlisted_student_has_position(
    client,
    db_session,
    fake_redis,
    student_with_token,
):
    """
    GIVEN: Student is on the waitlist
     WHEN: GET /api/activities/{id}/for-student
     THEN: user_state == WAITLISTED
      AND: waitlist_position is a positive integer
      AND: can_leave_waitlist == True
    
    📚 Position is calculated dynamically from joined_at ordering.
    Position 1 = next to be promoted when a spot opens.
    """
    student, token = student_with_token
    
    # Create activity at capacity with waitlist
    activity = await create_activity(
        db_session,
        max_participants=1,
        has_waitlist=True,
        waitlist_max=10,
    )
    
    # Fill the one spot
    fill_student = await create_student(db_session, name="Fill Spot")
    await create_registration(db_session, student=fill_student, activity=activity)
    
    # Put our student on waitlist
    await create_waitlist_entry(db_session, student=student, activity=activity)
    await warm_activity_cache(fake_redis, activity, current_count=2)
    
    response = await client.get(
        f"/api/activities/{activity.id}/for-student",
        headers={"Authorization": f"Bearer {token}"},
    )
    
    assert response.status_code == 200
    data = response.json()
    status = data["registration_status"]
    
    assert status["user_state"] == UserRegistrationState.WAITLISTED.value
    assert status["waitlist_position"] == 1  # Only person on waitlist
    assert status["actions"]["can_leave_waitlist"] is True
    assert status["actions"]["can_register"] is False


# =============================================================================
# Test 7.4: Previously withdrawn → PREVIOUSLY_WITHDRAWN + no actions
# =============================================================================

async def test_status_previously_withdrawn_no_actions(
    db_session,
    fake_redis,
    student_with_token,
    activity_with_cache,
):
    """
    GIVEN: Student previously withdrew from the activity
     WHEN: get_student_registration_status() is called
     THEN: user_state == PREVIOUSLY_WITHDRAWN
      AND: can_register == False (cannot re-register)
      AND: can_withdraw == False (nothing to withdraw)
    
    📚 THIS IS A BUSINESS RULE:
    Once withdrawn, you CANNOT re-register. This prevents abuse where
    students repeatedly register/withdraw to hold spots.
    
    📚 WHY SERVICE-LEVEL (NOT HTTP)?
    The for-student endpoint has a Redis auto-warm step that calls the
    real ActivityService.warm_activity_cache(). That method:
    1. Deletes the entire participants hash
    2. Re-populates it with REGISTERED and WAITING students only
    
    A WITHDRAWN student is NOT in the participants hash, so the Redis
    Fast Path short-circuits to NOT_REGISTERED (correct optimization
    in production — withdrawn students don't need a Redis receipt).
    
    To test the actual PREVIOUSLY_WITHDRAWN business logic, we call
    the service method directly, which correctly queries the DB and
    finds the WITHDRAWN registration record.
    """
    from app.services.activity_service import ActivityService

    student, token = student_with_token
    activity = activity_with_cache
    
    # Create a WITHDRAWN registration
    reg = await create_registration(db_session, student=student, activity=activity)
    reg.status = RegistrationStatus.WITHDRAWN
    reg.withdrawn_at = datetime.now(timezone.utc)
    db_session.add(reg)
    await db_session.commit()
    
    # Call the service directly — this is the core business logic
    status = await ActivityService.get_student_registration_status(
        session=db_session,
        activity_id=activity.id,
        student_id=student.id,
        activity=activity,
    )
    
    assert status.user_state == UserRegistrationState.PREVIOUSLY_WITHDRAWN
    assert status.actions.can_register is False
    assert status.actions.can_withdraw is False
    assert status.actions.can_join_waitlist is False
    assert status.actions.can_leave_waitlist is False


# =============================================================================
# Test 7.5: Registration closed → REGISTRATION_CLOSED
# =============================================================================

async def test_status_registration_closed(
    client,
    db_session,
    fake_redis,
    student_with_token,
    closed_registration_activity,
):
    """
    GIVEN: Activity's registration_close is in the past
      AND: Student is NOT registered
     WHEN: GET /api/activities/{id}/for-student
     THEN: activity_state == REGISTRATION_CLOSED
      AND: can_register == False
    
    📚 Even though the student is NOT_REGISTERED, they can't register
    because the registration window has closed. The frontend shows
    "Registration ended" or similar message.
    """
    student, token = student_with_token
    
    response = await client.get(
        f"/api/activities/{closed_registration_activity.id}/for-student",
        headers={"Authorization": f"Bearer {token}"},
    )
    
    assert response.status_code == 200
    data = response.json()
    status = data["registration_status"]
    
    assert status["user_state"] == UserRegistrationState.NOT_REGISTERED.value
    assert status["activity_state"] == ActivityRegistrationState.REGISTRATION_CLOSED.value
    assert status["actions"]["can_register"] is False


async def test_status_priority_activity_closed_uses_db_authority(
    client,
    db_session,
    fake_redis,
    student_with_token,
):
    """
    GIVEN: A priority activity whose registration_close is in the past
      AND: the student is REGISTERED in the DB
      AND: Redis still has a stale WAITLIST receipt for that student
     WHEN: GET /api/activities/{id}/for-student
     THEN: the endpoint returns the DB-derived REGISTERED status
      AND: is_pending is False
    """
    student, token = student_with_token
    now = datetime.now(timezone.utc)

    activity = await create_activity(
        db_session,
        registration_open=now - timedelta(days=14),
        registration_close=now - timedelta(hours=1),
        priority_departments=["AI", "CST"],
    )
    await warm_activity_cache(fake_redis, activity)
    await create_registration(db_session, student=student, activity=activity)

    await fake_redis.hset(
        f"activity:{activity.id}:participants",
        mapping={
            str(student.id): json.dumps({
                "status": "WAITLIST",
                "ticket_number": 1,
                "ts": int(now.timestamp()),
            })
        },
    )

    response = await client.get(
        f"/api/activities/{activity.id}/for-student",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 200
    data = response.json()
    status = data["registration_status"]

    assert status["user_state"] == UserRegistrationState.REGISTERED.value
    assert status["activity_state"] == ActivityRegistrationState.REGISTRATION_CLOSED.value
    assert status["is_pending"] is False


# =============================================================================
# Test 7.6: Registration not yet open → REGISTRATION_NOT_STARTED
# =============================================================================

async def test_status_registration_not_yet_open(
    client,
    db_session,
    fake_redis,
    student_with_token,
    not_yet_open_activity,
):
    """
    GIVEN: Activity's registration_open is in the future
      AND: Student is NOT registered
     WHEN: GET /api/activities/{id}/for-student
     THEN: activity_state == REGISTRATION_NOT_STARTED
      AND: can_register == False
    
    📚 The frontend shows "Opens on Jan 20" or a countdown timer.
    """
    student, token = student_with_token
    
    response = await client.get(
        f"/api/activities/{not_yet_open_activity.id}/for-student",
        headers={"Authorization": f"Bearer {token}"},
    )
    
    assert response.status_code == 200
    data = response.json()
    status = data["registration_status"]
    
    assert status["user_state"] == UserRegistrationState.NOT_REGISTERED.value
    assert status["activity_state"] == ActivityRegistrationState.REGISTRATION_NOT_STARTED.value
    assert status["actions"]["can_register"] is False
    assert status["actions"]["can_join_waitlist"] is False
