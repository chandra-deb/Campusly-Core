"""
🧪 Smoke Tests — Verify the entire test infrastructure works.

📚 LEARNING NOTES:
===================

These tests don't test any business logic. They verify that:
1. The test database engine works (disposable PostgreSQL)
2. The test session creates and queries data
3. FakeRedis works (including Lua scripts!)
4. The FastAPI test client can call endpoints
5. JWT authentication works through the test client

If ANY of these fail, NOTHING else will work.
Run these FIRST when setting up the test infrastructure.

NAMING CONVENTION:
test_<what_we're_testing>_<expected_result>

Every test follows GIVEN/WHEN/THEN structure:
- GIVEN: Setup (the fixtures handle most of this)
- WHEN: The action we're testing
- THEN: What we expect to happen
"""
import json
import pytest
from app.models.enums import UserType, Department


# =============================================================================
# Test 1: Can we create and query data in the test database?
# =============================================================================

async def test_database_session_creates_and_queries_user(db_session, admin_user):
    """
    GIVEN: A test database with an admin user (created by fixture)
    WHEN: We query for that user
    THEN: We find them with correct data
    
    📚 This proves:
    - disposable PostgreSQL engine works
    - Table creation worked
    - Session can INSERT and SELECT
    - Fixtures are being injected correctly
    """
    from app.models.user import User
    from sqlmodel import select
    
    result = await db_session.exec(select(User).where(User.id == admin_user.id))
    user = result.first()
    
    assert user is not None, "Admin user should exist in test DB"
    assert user.email == "admin@test.com"
    assert user.user_type == UserType.ADMIN
    assert user.is_active is True


# =============================================================================
# Test 2: Does transaction rollback isolation work?
# =============================================================================

async def test_database_isolation_between_tests(db_session):
    """
    GIVEN: A fresh test (previous test created an admin user)
    WHEN: We count all users in the database
    THEN: The count is 0 (previous test's data was rolled back!)
    
    📚 This proves:
    - Transaction rollback isolation works
    - Each test sees a CLEAN database
    - Tests are truly independent
    """
    from app.models.user import User
    from sqlmodel import select, func
    
    result = await db_session.exec(select(func.count(User.id)))
    count = result.one()
    
    assert count == 0, (
        "Database should be empty! If count > 0, rollback isolation is broken. "
        "This means tests are leaking data into each other."
    )


# =============================================================================
# Test 3: Does FakeRedis work (including basic commands)?
# =============================================================================

async def test_fake_redis_basic_operations(fake_redis):
    """
    GIVEN: A fresh FakeRedis instance
    WHEN: We perform SET, GET, HSET, HGET, INCR operations
    THEN: They all behave like real Redis
    
    📚 This proves:
    - fakeredis is properly installed and configured
    - Basic Redis operations work in-memory
    """
    # String operations
    await fake_redis.set("test_key", "hello")
    value = await fake_redis.get("test_key")
    assert value == "hello"
    
    # Counter operations (used by your capacity tracking)
    await fake_redis.set("counter", "0")
    new_val = await fake_redis.incr("counter")
    assert new_val == 1
    
    # Hash operations (used by your participant receipts)
    await fake_redis.hset("participants", "student_1", json.dumps({"status": "REGISTERED"}))
    receipt = await fake_redis.hget("participants", "student_1")
    assert receipt is not None
    data = json.loads(receipt)
    assert data["status"] == "REGISTERED"


# =============================================================================
# Test 4: Does FakeRedis Lua scripting work?
# =============================================================================

async def test_fake_redis_lua_script_works(fake_redis):
    """
    GIVEN: A FakeRedis instance with Lua support
    WHEN: We execute a Lua script (similar to your atomic registration)
    THEN: It executes correctly and returns expected results
    
    📚 This is CRITICAL because your registration uses a Lua script
    for atomicity. If Lua doesn't work in fakeredis, the entire
    atomic registration test suite will fail.
    """
    # Simple Lua script: increment a key and return new value
    script = """
    local current = redis.call('INCR', KEYS[1])
    return current
    """
    
    result = await fake_redis.eval(script, 1, "test_counter")
    assert result == 1
    
    result = await fake_redis.eval(script, 1, "test_counter")
    assert result == 2


# =============================================================================
# Test 5: Does the FastAPI test client work?
# =============================================================================

async def test_client_can_reach_root_endpoint(client):
    """
    GIVEN: A configured test client with dependency overrides
    WHEN: We call the root endpoint (/)
    THEN: We get a 200 response with the health check data
    
    📚 This proves:
    - ASGITransport is wiring the client to the app correctly
    - The FastAPI app is importable and runnable in test context
    - Basic routing works
    """
    response = await client.get("/")
    
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "running"


# =============================================================================
# Test 6: Does JWT authentication work through the test client?
# =============================================================================

async def test_authenticated_request_works(client, admin_user, admin_token):
    """
    GIVEN: An admin user in the test DB and their JWT token
    WHEN: We call a protected endpoint with the Bearer token
    THEN: Authentication succeeds and we get user data back
    
    📚 This proves the ENTIRE auth chain works in tests:
    1. JWT token was created with correct payload
    2. Token is sent in Authorization header
    3. get_current_user dependency verifies the token
    4. User is found in the test database
    5. Response contains correct user data
    """
    response = await client.get(
        "/api/auth/me",
        headers={"Authorization": f"Bearer {admin_token}"}
    )
    
    assert response.status_code == 200, f"Auth failed: {response.json()}"
    data = response.json()
    assert data["email"] == "admin@test.com"


# =============================================================================
# Test 7: Do the test factories work?
# =============================================================================

async def test_factories_create_student_with_user(db_session):
    """
    GIVEN: A test database session
    WHEN: We use the factory to create a student
    THEN: Both User and Student records are created and linked
    
    📚 This proves:
    - Our factory functions work correctly
    - User + Student relationship is set up properly
    - IDs are auto-generated and linked
    """
    from tests.factories import create_student
    
    student = await create_student(db_session, department=Department.AI)
    
    assert student.id is not None, "Student should have an auto-generated ID"
    assert student.user is not None, "Student should have a linked User"
    assert student.user.user_type == UserType.STUDENT
    assert student.department == Department.AI
    assert student.user_id == student.user.id


# =============================================================================
# Test 8: Does the full registration Lua script work?
# =============================================================================

async def test_atomic_registration_lua_script(fake_redis):
    """
    GIVEN: The actual Lua script from your codebase loaded into FakeRedis
    WHEN: We execute it with test parameters
    THEN: It returns a valid registration receipt
    
    📚 This is the MOST IMPORTANT smoke test.
    If this passes, we know the entire atomic registration path
    will work in our test environment.
    """
    from app.core.lua_scripts import ATOMIC_REGISTRATION_SCRIPT
    
    # Set up keys
    count_key = "activity:999:count"
    participants_key = "activity:999:participants"
    stream_key = "test:registration:events"
    ticket_seq_key = "activity:999:ticket_seq"
    
    # Initialize count to 0
    await fake_redis.set(count_key, "0")
    
    # Register the Lua script
    script = fake_redis.register_script(ATOMIC_REGISTRATION_SCRIPT)
    
    # Execute: max_p=30, wl_limit=-1(unlimited), student_id=1, activity_id=999
    result_json = await script(
        keys=[count_key, participants_key, stream_key, ticket_seq_key],
        args=[30, -1, 1, 999, 86400, 1]
    )
    
    result = json.loads(result_json)
    
    assert result["status"] == "REGISTERED", f"Expected REGISTERED, got {result}"
    assert result["ticket_number"] == 1
    assert result["activity_id"] == 999
    assert result["student_id"] == 1
    assert "registered_at_sec" in result
    
    # Verify idempotency: same student registers again → same receipt
    result2_json = await script(
        keys=[count_key, participants_key, stream_key, ticket_seq_key],
        args=[30, -1, 1, 999, 86400, 1]
    )
    result2 = json.loads(result2_json)
    assert result2["ticket_number"] == result["ticket_number"], "Idempotent registration should return same ticket"
    
    # Verify count is still 1 (not incremented on idempotent call)
    count = await fake_redis.get(count_key)
    assert count == "1", f"Count should be 1 after idempotent registration, got {count}"
