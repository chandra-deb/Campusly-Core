"""
🧪 Phase 8: Edge Cases & Integration Tests

📚 WHAT WE'RE TESTING:
======================

These tests cover the tricky corner cases that break real systems:

1. **Redis count accuracy** — After register + withdraw, does the count reflect
   the real state? Redis count is the performance shortcut, but if it drifts
   from DB reality, students get REGISTERED when they shouldn't.

2. **Worker save correctness** — The background worker calls
   save_atomic_registration() to persist Redis receipts to PostgreSQL.
   We test it directly (unit-style) to ensure it creates correct DB records.

3. **Worker idempotency** — If the worker processes the same event twice
   (e.g. crash + retry), it should NOT create duplicate records.
   The "unique constraint" catch in the service handles this.

4. **Full-cycle integration** — Register → check status → withdraw → check status.
   This validates the WHOLE flow end-to-end through the HTTP layer.

📚 WHY EDGE CASES MATTER:
These are the bugs that slip through unit tests but crash in production.
A senior engineer always asks: "What happens if this runs twice?"
"What happens during a network partition?" "What if Redis and DB disagree?"
"""
import pytest
import json
from datetime import datetime, timezone, timedelta

from app.core.security import create_access_token
from app.models.enums import (
    RegistrationStatus,
    WaitlistStatus,
    UserRegistrationState,
    ActivityRegistrationState,
)
from app.services.registration_service import RegistrationService
from tests.factories import (
    create_student,
    create_activity,
    create_registration,
    create_waitlist_entry,
    warm_activity_cache,
)


# =============================================================================
# Test 8.1: Redis count accuracy through lifecycle
# =============================================================================

async def test_redis_count_stays_accurate_after_register_and_withdraw(
    db_session,
    fake_redis,
):
    """
    GIVEN: Activity with max_participants=5, currently 0 registered
     WHEN: Student registers (count → 1) then withdraws (count → 0)
     THEN: Redis count == 0
    
    📚 COUNT CONSISTENCY:
    The register_atomic Lua script INCRs the count.
    The withdraw_registration method DECRs the count.
    If either side forgets, we get "phantom registrations" —
    Redis thinks the activity is full, but DB shows spots available.
    
    This is the #1 bug in distributed counters.
    """
    activity = await create_activity(db_session, max_participants=5)
    student = await create_student(db_session)
    
    # Set up Redis cache with 0 registrations
    await warm_activity_cache(fake_redis, activity, current_count=0)
    
    count_key = f"activity:{activity.id}:count"
    
    # Verify initial count
    initial = await fake_redis.get(count_key)
    assert initial == "0" or initial is None
    
    # Register via legacy service (directly updates DB + we simulate Redis count)
    result = await RegistrationService.register_for_activity(
        session=db_session,
        activity_id=activity.id,
        student_id=student.id,
    )
    assert result.is_registered is True
    
    # Simulate Redis count increment (normally done by Lua script)
    await fake_redis.set(count_key, "1")
    
    # Now withdraw
    await RegistrationService.withdraw_registration(
        session=db_session,
        redis_client=fake_redis,
        activity_id=activity.id,
        student_id=student.id,
    )
    
    # Verify Redis count was decremented
    final_count = await fake_redis.get(count_key)
    assert final_count == "0", f"Expected count=0 after withdraw, got {final_count}"


# =============================================================================
# Test 8.2: Worker save creates correct DB record
# =============================================================================

async def test_worker_save_creates_registration_in_database(
    db_session,
    fake_redis,
):
    """
    GIVEN: A valid registration payload from Redis Stream
     WHEN: save_atomic_registration() is called (what the worker does)
     THEN: A registration record exists in the DB with correct data
    
    📚 THE WORKER PATTERN:
    1. Lua script registers in Redis (instant, ~2ms)
    2. Worker picks up event from Redis Stream
    3. Worker calls save_atomic_registration() to persist to DB
    4. If DB is full (drift), returns False → worker logs
    
    We test step 3 directly without the full worker loop.
    """
    from sqlmodel import select
    from app.models.activity_registration import ActivityRegistration
    
    activity = await create_activity(db_session, max_participants=10)
    student = await create_student(db_session)
    
    now = datetime.now(timezone.utc)
    payload = {
        "status": "REGISTERED",
        "activity_id": activity.id,
        "student_id": student.id,
        "ticket_number": 1,
        "registered_at_sec": int(now.timestamp()),
        "registered_at_micro": now.microsecond,
        "used_member_invite": False,
    }
    
    success = await RegistrationService.save_atomic_registration(
        session=db_session,
        payload=payload,
    )
    
    assert success is True
    
    # Verify the DB record exists
    stmt = select(ActivityRegistration).where(
        ActivityRegistration.activity_id == activity.id,
        ActivityRegistration.student_id == student.id,
    )
    result = await db_session.exec(stmt)
    reg = result.first()
    
    assert reg is not None, "Worker should have created a DB registration"
    assert reg.status == RegistrationStatus.REGISTERED
    assert reg.student_id == student.id


# =============================================================================
# Test 8.3: Worker save is idempotent (duplicate doesn't crash)
# =============================================================================

async def test_worker_save_idempotent_on_duplicate(
    db_session,
    fake_redis,
):
    """
    GIVEN: A registration already exists in DB for this student+activity
     WHEN: save_atomic_registration() is called again (retry/duplicate)
     THEN: Returns True and retains exactly one registration
    
    📚 IDEMPOTENCY:
    In distributed systems, "at-least-once delivery" means you MUST handle
    duplicates. The worker might crash after saving but before ACKing the
    stream message. On restart, it re-processes the same event.
    
    The service catches unique constraint violations and returns True,
    treating the duplicate as a successful (already processed) operation.
    
    """
    from sqlmodel import select
    from app.models.activity_registration import ActivityRegistration
    
    activity = await create_activity(db_session, max_participants=10)
    student = await create_student(db_session)
    
    # First: Create the registration manually (simulating first worker run)
    await create_registration(db_session, student=student, activity=activity)
    await db_session.commit()  # The first worker run has already committed.
    activity_id, student_id = activity.id, student.id
    
    now = datetime.now(timezone.utc)
    payload = {
        "status": "REGISTERED",
        "activity_id": activity.id,
        "student_id": student.id,
        "ticket_number": 1,
        "registered_at_sec": int(now.timestamp()),
        "registered_at_micro": now.microsecond,
        "used_member_invite": False,
    }
    
    # Second: Worker tries to save again; a duplicate must count as success.
    result = await RegistrationService.save_atomic_registration(
        session=db_session,
        payload=payload,
    )
    
    assert result is True
    registrations = (await db_session.exec(
        select(ActivityRegistration).where(
            ActivityRegistration.activity_id == activity_id,
            ActivityRegistration.student_id == student_id,
        )
    )).all()
    assert len(registrations) == 1
    assert registrations[0].status == RegistrationStatus.REGISTERED


# =============================================================================
# Test 8.4: Full registration lifecycle integration test
# =============================================================================

async def test_full_registration_lifecycle_via_http(
    client,
    db_session,
    fake_redis,
    student_with_token,
):
    """
    GIVEN: A published activity with open registration
    STEPS:
      1. Check status → NOT_REGISTERED, can_register=True
      2. Register → 201 CREATED with status=REGISTERED
      3. Check status → REGISTERED, can_withdraw=True
      4. Withdraw → 200 OK
      5. Check status → PREVIOUSLY_WITHDRAWN, no actions
    
    📚 FULL LIFECYCLE:
    This is an integration test that walks through the ENTIRE happy path.
    It's the most valuable test because it catches issues that unit tests miss:
    - State transitions working correctly
    - Actions updating after each operation
    - Database + Redis staying in sync
    
    We test through the HTTP layer (not direct service calls) to also
    exercise the dependency injection, auth middleware, and response
    serialization.
    """
    student, token = student_with_token
    headers = {"Authorization": f"Bearer {token}"}
    
    # Create activity with warm cache
    activity = await create_activity(db_session, max_participants=10)
    await warm_activity_cache(fake_redis, activity, current_count=0)
    
    # ── Step 1: Check status → NOT_REGISTERED ──
    resp = await client.get(
        f"/api/activities/{activity.id}/for-student",
        headers=headers,
    )
    assert resp.status_code == 200
    status_data = resp.json()["registration_status"]
    assert status_data["user_state"] == UserRegistrationState.NOT_REGISTERED.value
    assert status_data["actions"]["can_register"] is True
    
    # ── Step 2: Register ──
    resp = await client.post(
        f"/api/activities/{activity.id}/register",
        headers=headers,
    )
    assert resp.status_code == 201, f"Register failed: {resp.json()}"
    reg_data = resp.json()
    assert reg_data["status"] in ("REGISTERED", "WAITLIST")
    
    # ── Step 3: Check status → REGISTERED ──
    # After atomic registration, the receipt is in Redis.
    # The for-student endpoint overlays Redis receipt on DB state.
    resp = await client.get(
        f"/api/activities/{activity.id}/for-student",
        headers=headers,
    )
    assert resp.status_code == 200
    status_data = resp.json()["registration_status"]
    # Should be REGISTERED (either from DB or Redis overlay)
    assert status_data["user_state"] == UserRegistrationState.REGISTERED.value
    
    # ── Step 4: Withdraw ──
    # First, persist the registration to DB (simulating worker)
    now = datetime.now(timezone.utc)
    await RegistrationService.save_atomic_registration(
        session=db_session,
        payload={
            "status": "REGISTERED",
            "activity_id": activity.id,
            "student_id": student.id,
            "ticket_number": reg_data["ticket_number"],
            "registered_at_sec": int(now.timestamp()),
            "registered_at_micro": 0,
            "used_member_invite": False,
        },
    )
    
    resp = await client.post(
        f"/api/activities/{activity.id}/withdraw",
        headers=headers,
    )
    assert resp.status_code == 200, f"Withdraw failed: {resp.json()}"
    
    # ── Step 5: Check status → PREVIOUSLY_WITHDRAWN ──
    resp = await client.get(
        f"/api/activities/{activity.id}/for-student",
        headers=headers,
    )
    assert resp.status_code == 200
    status_data = resp.json()["registration_status"]
    assert status_data["user_state"] == UserRegistrationState.PREVIOUSLY_WITHDRAWN.value
    assert status_data["actions"]["can_register"] is False
    assert status_data["actions"]["can_withdraw"] is False
