"""
🧪 CAMS Test Configuration — The Foundation of Our Entire Test Suite

📚 LEARNING NOTES FOR YOU:
============================

This file is loaded automatically by pytest BEFORE any tests run.
Every fixture defined here is available to ALL test files without importing.

ARCHITECTURE DECISIONS:
1. SQLite In-Memory DB — We don't need a real PostgreSQL for tests.
   SQLite lives in RAM, is blazing fast, and disappears after tests.
   
2. Transaction Rollback Isolation — Each test runs inside a transaction
   that gets ROLLED BACK after the test. This means:
   - Each test sees a clean database
   - No test affects another test
   - WAY faster than recreating tables for each test
   
3. FakeRedis — Instead of needing a real Redis server, we use fakeredis
   which runs entirely in-memory and even supports Lua scripts.
   
4. Dependency Overrides — FastAPI lets us swap out dependencies at test time.
   We swap `get_session` → our test session, `get_redis` → our fake Redis.
   This means our endpoints use test infrastructure without knowing it.

FIXTURE SCOPES EXPLAINED:
- session scope: Created ONCE for the entire test run (engine, tables)
- function scope: Created fresh for EACH test (session, client, redis)
"""
import uuid
import json
import pytest
import pytest_asyncio
from datetime import datetime, timezone, timedelta
from typing import AsyncGenerator

from sqlalchemy.ext.asyncio import create_async_engine, AsyncConnection
from sqlalchemy.ext.asyncio.session import async_sessionmaker
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.pool import StaticPool
from sqlmodel import SQLModel
from sqlmodel.ext.asyncio.session import AsyncSession
from httpx import AsyncClient, ASGITransport
import fakeredis.aioredis

from app.core.config import settings
from app.core.security import create_access_token, hash_password
from app.models.enums import (
    UserType, Department, ActivityStatus, ActivityType,
    OrgRole, RegistrationStatus, WaitlistStatus
)


@compiles(JSONB, "sqlite")
def compile_jsonb_for_sqlite(_type, _compiler, **_kwargs):
    """Test-only fallback: map PostgreSQL JSONB columns to SQLite JSON."""
    return "JSON"


# =============================================================================
# A. TEST DATABASE ENGINE (session-scoped — created ONCE)
# =============================================================================
#
# 📚 WHY session-scoped?
# Creating an engine + running CREATE TABLE for 15+ tables is expensive.
# We do it ONCE, then reuse the same engine for ALL tests.
# Individual test isolation is handled by transactions (see section B).
#
# 📚 WHY StaticPool?
# SQLite in-memory DBs normally create a NEW database per connection.
# StaticPool forces ALL connections to share the SAME in-memory DB.
# Without this, your session would see empty tables!
#

@pytest_asyncio.fixture(scope="session")
async def test_engine():
    """
    Create a test database engine pointing to an in-memory SQLite DB.
    
    This engine is shared across ALL tests in the session.
    Tables are created once here and reused.
    """
    engine = create_async_engine(
        "sqlite+aiosqlite://",  # In-memory SQLite
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,  # All connections share same DB
        echo=False,  # Set True to see SQL queries (noisy but helpful for debugging)
    )
    
    # Import ALL models so SQLModel.metadata knows about every table
    # This is the same pattern your app/core/database.py uses
    from app import models  # noqa: F401
    
    # Create all tables ONCE
    async with engine.begin() as conn:
        await conn.run_sync(SQLModel.metadata.create_all)
    
    yield engine
    
    # Cleanup: drop all tables and dispose engine
    async with engine.begin() as conn:
        await conn.run_sync(SQLModel.metadata.drop_all)
    await engine.dispose()


# =============================================================================
# B. TEST SESSION (function-scoped — fresh for EACH test)
# =============================================================================
#
# 📚 THE ROLLBACK TRICK (Most Important Pattern):
#
# For each test:
# 1. We BEGIN a transaction on the engine
# 2. We create an AsyncSession bound to that transaction
# 3. The test runs (inserts data, queries, etc.)
# 4. After the test, we ROLLBACK the transaction
#
# Result: Every test sees a clean database, but we NEVER recreate tables.
# This is 10-50x faster than DROP + CREATE for each test.
#
# The nested transaction (savepoint) pattern:
#   Engine Connection (outer) → BEGIN
#     Session (inner) → uses the same transaction
#       test_register_happy() → INSERT INTO registrations
#     Session closes
#   Engine Connection → ROLLBACK (everything the test did is undone!)
#

@pytest_asyncio.fixture(scope="function")
async def db_session(test_engine) -> AsyncGenerator[AsyncSession, None]:
    """
    Provide a clean database session for each test.
    
    Uses the transaction rollback pattern:
    - Begins a transaction before the test
    - Rolls back after the test (cleaning up ALL data the test created)
    """
    # Create a connection and begin a transaction
    async with test_engine.connect() as connection:
        # Begin a nested transaction (savepoint)
        transaction = await connection.begin()
        
        # Create a session bound to this connection
        # expire_on_commit=False prevents lazy loading issues after commit
        session = AsyncSession(bind=connection, expire_on_commit=False)
        
        try:
            yield session
        finally:
            # Always rollback — this undoes everything the test did
            await session.close()
            await transaction.rollback()


# =============================================================================
# C. FAKE REDIS (function-scoped — fresh for EACH test)
# =============================================================================
#
# 📚 WHY fakeredis?
# Your registration system uses Redis heavily:
# - Lua scripts for atomic registration
# - Hash maps for participant receipts
# - Streams for background worker events
# - Counters for capacity tracking
#
# fakeredis[lua] simulates ALL of this in-memory, including Lua script support.
# No real Redis server needed!
#

@pytest_asyncio.fixture(scope="function")
async def fake_redis():
    """
    Provide a fresh fake Redis instance for each test.
    
    Supports:
    - All Redis commands (GET, SET, HSET, INCR, etc.)
    - Lua scripts (EVAL, EVALSHA) — critical for your atomic registration
    - Redis Streams (XADD, XREAD) — used by your background worker
    """
    # Create async FakeRedis with Lua support
    # version=(7,) tells fakeredis to emulate Redis 7.x behavior
    redis_client = fakeredis.aioredis.FakeRedis(
        decode_responses=True,
        version=(7,),
    )
    
    yield redis_client
    
    # Flush all data after the test
    await redis_client.flushall()
    await redis_client.aclose()


# =============================================================================
# D. AUTH HELPERS — Create test users with JWT tokens
# =============================================================================
#
# 📚 WHY create real users in the test DB?
# Because your auth dependencies (get_current_user, get_student_profile)
# actually query the database to find the User/Student.
# If the user doesn't exist in our test DB, authentication fails.
#
# We use your REAL create_access_token function so the JWT format
# matches exactly what production uses. No mocking needed!
#

@pytest_asyncio.fixture(scope="function")
async def admin_user(db_session: AsyncSession):
    """
    Create an admin user in the test database and return it.
    """
    from app.models.user import User
    
    user = User(
        id=str(uuid.uuid4()),
        email="admin@test.com",
        password_hash=hash_password("admin123"),
        name="Test Admin",
        user_type=UserType.ADMIN,
        is_active=True,
    )
    db_session.add(user)
    await db_session.flush()  # Flush to get the ID without committing
    return user


@pytest_asyncio.fixture(scope="function")
async def admin_token(admin_user) -> str:
    """
    Create a JWT access token for the admin user.
    """
    return create_access_token({"sub": admin_user.id})


@pytest_asyncio.fixture(scope="function")
async def student_user(db_session: AsyncSession):
    """
    Create a student user (User + Student profile) in the test database.
    
    📚 IMPORTANT: In CAMS, a "student" is actually TWO records:
    1. User (for authentication) — has email, password, user_type=STUDENT
    2. Student (for university data) — has student_id, department, year
    
    The Student.user_id links them together (one-to-one relationship).
    """
    from app.models.user import User
    from app.models.student import Student
    
    user = User(
        id=str(uuid.uuid4()),
        email="student@test.com",
        password_hash=hash_password("student123"),
        name="Test Student",
        user_type=UserType.STUDENT,
        is_active=True,
    )
    db_session.add(user)
    await db_session.flush()
    
    student = Student(
        user_id=user.id,
        student_id="STU-001",
        department=Department.CST,
        year=2,
    )
    db_session.add(student)
    await db_session.flush()
    
    # Attach student to user for convenience in tests
    user.student = student  # type: ignore
    return user


@pytest_asyncio.fixture(scope="function")
async def student_profile(student_user) -> "Student":
    """
    Return just the Student profile (convenience accessor).
    """
    return student_user.student


@pytest_asyncio.fixture(scope="function")
async def student_token(student_user) -> str:
    """
    Create a JWT access token for the student user.
    
    📚 CRITICAL: We include `student_id` in the token payload.
    Your `get_current_student_id_from_token` dependency reads this
    directly from the JWT — no DB query needed. This is how your
    zero-DB atomic registration works!
    """
    return create_access_token({
        "sub": student_user.id,
        "student_id": student_user.student.id,
    })


# =============================================================================
# E. FASTAPI TEST CLIENT (function-scoped)
# =============================================================================
#
# 📚 HOW DEPENDENCY OVERRIDES WORK:
#
# FastAPI has a dict called `app.dependency_overrides`.
# When you set:
#   app.dependency_overrides[get_session] = lambda: test_session
#
# Then ANY endpoint that does `Depends(get_session)` will get
# your test_session instead of a production database session.
#
# This is THE KEY to integration testing — your endpoints run
# their real code, but with test infrastructure underneath.
#
# We override:
# 1. get_session → test DB session (SQLite in-memory)
# 2. get_redis → fake Redis (in-memory)
#

@pytest_asyncio.fixture(scope="function")
async def client(
    db_session: AsyncSession,
    fake_redis,
) -> AsyncGenerator[AsyncClient, None]:
    """
    Create an async HTTP test client with dependency overrides.
    
    This client:
    - Sends requests to your FastAPI app (no real HTTP server needed)
    - Uses the test database session (SQLite in-memory)
    - Uses fake Redis (no real Redis server needed)
    - Properly cleans up dependency overrides after the test
    """
    from app.main import app
    from app.api.dependencies.core import get_session, get_redis
    
    # Override dependencies to use test infrastructure
    async def override_get_session():
        yield db_session
    
    async def override_get_redis():
        return fake_redis
    
    app.dependency_overrides[get_session] = override_get_session
    app.dependency_overrides[get_redis] = override_get_redis
    
    # Create async client using ASGITransport
    # This sends requests directly to the ASGI app (no real HTTP)
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as ac:
        yield ac
    
    # Clean up overrides so they don't leak to other tests
    app.dependency_overrides.clear()


# =============================================================================
# F. HELPER FIXTURES — Common test data patterns
# =============================================================================

@pytest_asyncio.fixture(scope="function")
async def test_organization(db_session: AsyncSession, admin_user):
    """
    Create a test organization owned by the admin user.
    """
    from app.models.organization import Organization
    
    org = Organization(
        name="Test Organization",
        description="A test org for testing",
        created_by=admin_user.id,
        is_active=True,
    )
    db_session.add(org)
    await db_session.flush()
    return org


@pytest_asyncio.fixture(scope="function")
async def published_activity(
    db_session: AsyncSession,
    test_organization,
    admin_user,
):
    """
    Create a published activity with open registration.
    
    📚 This is the most common fixture for registration tests.
    It creates an activity that:
    - Is PUBLISHED (accepting registrations)
    - Has registration window open (now - 1 day to now + 7 days)
    - Has capacity for 30 participants
    - Has waitlist enabled
    - Starts in the future (so no lockdown issues)
    """
    from app.models.activity import Activity
    
    now = datetime.now(timezone.utc)
    activity = Activity(
        org_id=test_organization.id,
        created_by=admin_user.id,
        title="Test Published Activity",
        description="An activity for testing registration",
        type=ActivityType.GENERAL,
        max_participants=30,
        has_waitlist=True,
        waitlist_max=10,
        registration_open=now - timedelta(days=1),
        registration_close=now + timedelta(days=7),
        start_date=now + timedelta(days=14),
        end_date=now + timedelta(days=14, hours=3),
        status=ActivityStatus.PUBLISHED,
        published_at=now - timedelta(hours=1),
        priority_departments=[],
    )
    db_session.add(activity)
    await db_session.flush()
    return activity


@pytest_asyncio.fixture(scope="function")
async def warm_redis_cache(fake_redis, published_activity):
    """
    Pre-populate Redis with the activity config cache.
    
    📚 WHY THIS MATTERS:
    Your atomic registration (register_atomic) reads activity config
    from Redis, NOT from the database. If this cache is empty,
    it tries to auto-warm from DB — but our test DB might not have
    the data accessible in the way the production code expects.
    
    By pre-warming the cache, we ensure the atomic registration
    path works exactly as it would in production.
    """
    activity = published_activity
    config_key = f"activity:{activity.id}:config"
    
    await fake_redis.hset(config_key, mapping={
        "max_participants": str(activity.max_participants or -1),
        "waitlist_max": str(activity.waitlist_max or -1),
        "has_waitlist": "1" if activity.has_waitlist else "0",
        "registration_open": activity.registration_open.isoformat() if activity.registration_open else "",
        "registration_close": activity.registration_close.isoformat() if activity.registration_close else "",
        "priority_departments": json.dumps(activity.priority_departments or []),
    })
    
    # Initialize count to 0
    count_key = f"activity:{activity.id}:count"
    await fake_redis.set(count_key, "0")
    
    return activity
