"""PostgreSQL transactions, FakeRedis, and HTTP fixtures shared by the suite.

Database tests get a throwaway database. Most tests use outer transactions and
savepoints. Team recovery/concurrency tests use real committed transactions and
independent connections, with explicit cleanup inside the disposable database.
"""
import json
import os
import uuid
from datetime import datetime, timezone, timedelta
from typing import AsyncGenerator
from unittest.mock import patch

import fakeredis.aioredis
from httpx import AsyncClient, ASGITransport
import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool
from sqlmodel.ext.asyncio.session import AsyncSession

# Establish test settings BEFORE importing any application modules. Clear env
# only while constructing settings, so even malformed app variables are ignored.
# Restore it immediately so Docker retains its context and admin URL settings.
with patch.dict(os.environ, {"CAMS_ENV_FILE": os.devnull}, clear=True):
    from app.core import config

    config.settings = config.Settings(
        DATABASE_URL="postgresql+asyncpg://unused:unused@127.0.0.1:1/cams_test_unconfigured",
        REDIS_URL="redis://127.0.0.1:1/0",
        SECRET_KEY="cams-test-only-secret-key",
        FRONTEND_BASE_URL="https://cams.example.test",
    )
settings = config.settings

from app.core.security import create_access_token, hash_password
from app.models.enums import (
    UserType, Department, ActivityStatus, ActivityType,
    OrgRole, RegistrationStatus, WaitlistStatus,
)
from tests.database import temporary_postgres


@pytest.fixture(scope="session")
def postgres_url():
    try:
        with temporary_postgres() as url:
            yield url
    except RuntimeError as exc:
        raise pytest.UsageError(str(exc)) from None


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def test_engine(postgres_url):
    # NullPool prevents asyncpg connections crossing pytest event loops. The
    # session fixture migrates the schema; tests use their own function loop.
    engine = create_async_engine(postgres_url, poolclass=NullPool)
    try:
        from app import models  # noqa: F401
        from tests.migrations import migrate
        async with engine.connect() as connection:
            await connection.run_sync(migrate)
        yield engine
    finally:
        await engine.dispose()


@pytest_asyncio.fixture
async def db_session(test_engine, monkeypatch) -> AsyncGenerator[AsyncSession, None]:
    from app.core import database
    from app.services import notification_service

    # Fire-and-forget notification tasks otherwise race queries/teardown on the
    # shared connection. Execute queued notifications sequentially after the test.
    notifications = []
    monkeypatch.setattr(notification_service, "_run_in_background", notifications.append)

    # Reconfigure the EXISTING maker so modules that imported it earlier also
    # use the test connection (cold cache, priority checks, background services).
    maker = database.async_session_maker
    original_options = maker.kw.copy()
    monkeypatch.setattr(database, "engine", test_engine)
    monkeypatch.setattr(settings, "DATABASE_URL", test_engine.url.render_as_string(hide_password=False))
    async with test_engine.connect() as connection:
        transaction = await connection.begin()
        maker.configure(bind=connection, join_transaction_mode="create_savepoint")
        try:
            async with maker() as session:
                try:
                    yield session
                finally:
                    for notification in notifications:
                        await notification
        finally:
            maker.kw.clear()
            maker.kw.update(original_options)
            await transaction.rollback()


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
# 1. get_session → test DB session (disposable PostgreSQL)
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
    - Uses the test database session (disposable PostgreSQL)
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
    
    previous_overrides = app.dependency_overrides.copy()
    app.dependency_overrides[get_session] = override_get_session
    app.dependency_overrides[get_redis] = override_get_redis

    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test",
        ) as ac:
            yield ac
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(previous_overrides)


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
