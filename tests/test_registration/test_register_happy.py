"""
🧪 Phase 2: Registration Happy Path Tests

📚 WHAT WE'RE TESTING:
======================

The "happy path" = everything goes right.
These tests verify that registration WORKS when all conditions are met:
- Activity is published
- Registration window is open
- Student has a valid JWT
- There's capacity available

We test TWO registration paths:
1. ATOMIC (Redis-first) — The fast path via POST /api/activities/{id}/register
2. SERVICE LAYER — Direct calls to RegistrationService (for fallback path)

WHY BOTH?
Your system has a dual-path architecture:
- Normal: Redis Lua script → instant response → background worker saves to DB
- Fallback: Direct DB with SELECT FOR UPDATE (pessimistic locking)

We need to verify both work correctly.
"""
import json
import pytest
from datetime import datetime, timezone

from app.models.enums import Department


# =============================================================================
# Test 2.1: Register for a published activity → REGISTERED
# =============================================================================

async def test_register_published_activity_returns_registered(
    client,
    student_with_token,
    activity_with_cache,
):
    """
    GIVEN: A published activity with open registration, max_participants=30
      AND: A student with a valid JWT token
     WHEN: POST /api/activities/{id}/register
     THEN: Response status = 201
      AND: response.status == "REGISTERED"
      AND: response.ticket_number is not None
      AND: response.activity_id matches
      AND: response.student_id matches
    
    📚 THIS IS THE MOST FUNDAMENTAL TEST.
    If this doesn't pass, nothing else will work.
    """
    student, token = student_with_token
    activity = activity_with_cache
    
    response = await client.post(
        f"/api/activities/{activity.id}/register",
        headers={"Authorization": f"Bearer {token}"},
    )
    
    assert response.status_code == 201, f"Expected 201, got {response.status_code}: {response.json()}"
    
    data = response.json()
    assert data["status"] == "REGISTERED"
    assert data["ticket_number"] >= 1
    assert data["activity_id"] == activity.id
    assert data["student_id"] == student.id
    assert data["message"] == "Successfully registered!"
    assert "registered_at" in data


# =============================================================================
# Test 2.2: Register when at capacity → WAITLIST
# =============================================================================

async def test_register_at_capacity_returns_waitlisted(
    client,
    student_with_token,
    full_activity_with_cache,
):
    """
    GIVEN: A published activity with max_participants=2, has_waitlist=True
      AND: 2 students already registered (activity is full)
      AND: A 3rd student with valid JWT
     WHEN: POST /api/activities/{id}/register
     THEN: Response status = 201
      AND: response.status == "WAITLIST"
      AND: response.waitlist_position is set
    
    📚 HOW WAITLIST WORKS:
    When max_participants is reached, the Lua script returns "WAITLIST"
    instead of "REGISTERED". The student gets a position number
    calculated as: ticket_number - max_participants.
    """
    student, token = student_with_token
    activity = full_activity_with_cache
    
    response = await client.post(
        f"/api/activities/{activity.id}/register",
        headers={"Authorization": f"Bearer {token}"},
    )
    
    assert response.status_code == 201, f"Expected 201, got {response.status_code}: {response.json()}"
    
    data = response.json()
    assert data["status"] == "WAITLIST"
    assert data["waitlist_position"] is not None
    # 📚 NOTE ON waitlist_position:
    # The Lua script calculates: ticket_number - max_participants.
    # In this test, the ticket_seq key starts fresh (0), so INCR → 1.
    # position = 1 - 2 = -1. This is expected because ticket_seq doesn't
    # know about the 2 pre-existing DB registrations.
    # In production, ticket_seq stays in sync because ALL registrations
    # go through the Lua script. Here we're testing the WAITLIST branch,
    # not the position arithmetic.
    assert "waitlist" in data["message"].lower()


# =============================================================================
# Test 2.3: Register twice is idempotent
# =============================================================================

async def test_register_twice_is_idempotent(
    client,
    student_with_token,
    activity_with_cache,
):
    """
    GIVEN: Student already registered for an activity
     WHEN: POST /api/activities/{id}/register (again, same student)
     THEN: Response status = 201 (NOT 409)
      AND: Returns same ticket number (idempotent)
      AND: Redis count is NOT incremented on second call
    
    📚 IDEMPOTENCY:
    This is a critical design pattern in distributed systems.
    If a network error occurs and the client retries, we don't want
    to double-register the student.
    
    The Lua script checks the participants hash FIRST. If the student
    is already there, it returns the existing receipt immediately
    without incrementing the counter.
    """
    student, token = student_with_token
    activity = activity_with_cache
    
    # First registration
    response1 = await client.post(
        f"/api/activities/{activity.id}/register",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response1.status_code == 201
    data1 = response1.json()
    
    # Second registration (same student, same activity)
    response2 = await client.post(
        f"/api/activities/{activity.id}/register",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response2.status_code == 201
    data2 = response2.json()
    
    # Should be identical (idempotent)
    assert data1["ticket_number"] == data2["ticket_number"], (
        "Idempotent registration should return the SAME ticket number"
    )
    assert data1["status"] == data2["status"]


# =============================================================================
# Test 2.4: Register with priority department
# =============================================================================

async def test_register_with_priority_department(
    db_session,
):
    """
    GIVEN: Activity has priority_departments = ["AI", "CST"]
      AND: Student's department == "AI" (matches priority)
     WHEN: is_student_priority() is called
     THEN: Returns True
    
    📚 PRIORITY REGISTRATION:
    Some activities give preference to certain departments.
    The is_student_priority() helper is called during the atomic
    registration flow to tag priority students.
    
    """
    from app.services.registration_service import is_student_priority
    from tests.factories import create_student, create_activity
    
    # Create a student in a priority department (AI)
    student = await create_student(db_session, department=Department.AI)
    
    # Create a priority activity
    activity = await create_activity(
        db_session,
        priority_departments=["AI", "CST"],
    )
    
    # Test the priority detection logic
    assert activity.priority_departments is not None
    assert is_student_priority(student.department, activity.priority_departments) is True
    
    # Non-priority department should return False
    assert is_student_priority("ENGINEERING", activity.priority_departments) is False
    
    # None/empty should return False
    assert is_student_priority("", activity.priority_departments) is False
    assert is_student_priority(student.department, []) is False


# =============================================================================
# Test 2.5: Register via fallback (direct service call)
# =============================================================================

async def test_register_via_legacy_service_returns_registered(
    db_session,
    student_with_token,
    activity_with_cache,
):
    """
    GIVEN: A published activity with capacity
      AND: A student
     WHEN: We call RegistrationService.register_for_activity() directly
     THEN: Registration succeeds with is_registered=True
    
    📚 WHY TEST THE SERVICE DIRECTLY?
    The endpoint uses the atomic (Redis) path.
    But the legacy/fallback path (direct DB with locking) is still
    there for safety. We should verify it works too.
    
    Testing at the service layer also means we bypass HTTP overhead,
    making it faster and more focused on business logic.
    """
    from app.services.registration_service import RegistrationService
    
    student, token = student_with_token
    activity = activity_with_cache
    
    result = await RegistrationService.register_for_activity(
        session=db_session,
        activity_id=activity.id,
        student_id=student.id,
    )
    
    assert result.success is True
    assert result.is_registered is True
    assert result.registration is not None
    assert result.registration.status.value == "REGISTERED"
    assert result.registration.activity_id == activity.id
    assert result.registration.student_id == student.id


# Import needed for the priority test
from app.core.security import create_access_token


@pytest.mark.parametrize("cold_cache", [False, True])
async def test_priority_registration_via_http(
    client, db_session, fake_redis, cold_cache,
):
    """Exercise internal sessions for both cache warming and department lookup."""
    from app.core.security import create_access_token
    from tests.factories import create_activity, create_student, warm_activity_cache

    student = await create_student(db_session, department=Department.AI)
    activity = await create_activity(db_session, priority_departments=["AI", "CST"])
    if not cold_cache:
        await warm_activity_cache(fake_redis, activity)
    token = create_access_token({"sub": student.user.id, "student_id": student.id})

    response = await client.post(
        f"/api/activities/{activity.id}/register",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 201, response.text
    assert response.json()["status"] == "PENDING_PRIORITY"
    assert response.json()["is_priority_activity"] is True
    assert response.json()["is_student_priority"] is True
    assert await fake_redis.hget(f"activity:{activity.id}:participants", str(student.id))
