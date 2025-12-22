"""
Pytest Configuration & Shared Fixtures

📚 LEARNING NOTE:
----------------
This file is SPECIAL in pytest. It's automatically loaded
and fixtures defined here are available to ALL test files.

Think of it as "global test setup".
"""
import asyncio
from typing import AsyncGenerator, Generator

import pytest
import pytest_asyncio
from httpx import AsyncClient, ASGITransport
from sqlmodel import SQLModel
from sqlmodel.ext.asyncio.session import AsyncSession
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker


# =============================================================================
# 📚 LEARNING: Test Database Configuration
# =============================================================================
# 
# We use SQLite "in memory" for tests because:
# 1. It's FAST (no disk I/O)
# 2. It's ISOLATED (each test gets fresh database)
# 3. It's SIMPLE (no setup required)
#
# The `:memory:` part means the database only exists in RAM.
# When the test ends, the database disappears.
# =============================================================================

TEST_DATABASE_URL = "sqlite+aiosqlite:///:memory:"


# =============================================================================
# Fixture 1: Event Loop
# =============================================================================
# 
# 📚 LEARNING: 
# Async code needs an "event loop" to run. This fixture ensures
# all async tests share the same event loop.
# =============================================================================

@pytest.fixture(scope="session")
def event_loop() -> Generator:
    """
    Create a single event loop for the entire test session.
    
    scope="session" means: create ONCE, reuse for ALL tests.
    """
    loop = asyncio.get_event_loop_policy().new_event_loop()
    yield loop  # Provide the loop to tests
    loop.close()  # Cleanup after all tests finish


# =============================================================================
# Fixture 2: Database Engine
# =============================================================================

@pytest_asyncio.fixture(scope="function")
async def async_engine():
    """
    Create a fresh database engine for EACH test function.
    
    📚 LEARNING:
    scope="function" means: create NEW engine for EACH test.
    This ensures tests don't affect each other.
    
    The flow:
    1. Create engine
    2. Create all tables
    3. YIELD (test runs here)
    4. Drop all tables
    5. Dispose engine
    """
    # Create the engine (connection to database)
    engine = create_async_engine(
        TEST_DATABASE_URL,
        echo=False,  # Set True to see SQL queries (useful for debugging)
        future=True
    )
    
    # Import ALL your models here so SQLModel knows about them
    # This is important! Without this, tables won't be created.
    from app.models.user import User
    from app.models.student import Student
    from app.models.organization import Organization
    from app.models.organization_role import OrganizationRole
    from app.models.activity import Activity
    from app.models.activity_session import ActivitySession
    from app.models.stamp_rule import StampRule
    from app.models.attendance_window import AttendanceWindow
    from app.models.attendance_check import AttendanceCheck
    from app.models.activity_registration import ActivityRegistration
    from app.models.registration_waitlist import RegistrationWaitlist
    
    # Create all tables
    async with engine.begin() as conn:
        await conn.run_sync(SQLModel.metadata.create_all)
    
    # 📚 LEARNING: "yield" is like "return" but the code AFTER yield
    # runs when the test is DONE. This is cleanup code.
    yield engine
    
    # Cleanup: Drop all tables
    async with engine.begin() as conn:
        await conn.run_sync(SQLModel.metadata.drop_all)
    
    # Close all connections
    await engine.dispose()


# =============================================================================
# Fixture 3: Database Session
# =============================================================================

@pytest_asyncio.fixture(scope="function")
async def session(async_engine) -> AsyncGenerator[AsyncSession, None]:
    """
    Create a database session for each test.
    
    📚 LEARNING:
    Notice `async_engine` is a parameter — this means this fixture
    DEPENDS on the `async_engine` fixture. Pytest handles the order
    automatically!
    
    Dependency chain: session → async_engine → event_loop
    """
    # Create session factory
    async_session_maker = async_sessionmaker(
        async_engine,
        class_=AsyncSession,
        expire_on_commit=False  # Don't expire objects after commit
    )
    
    # Create and provide session
    async with async_session_maker() as db_session:
        yield db_session


# =============================================================================
# Fixture 4: HTTP Test Client
# =============================================================================

@pytest_asyncio.fixture(scope="function")
async def client(session: AsyncSession) -> AsyncGenerator[AsyncClient, None]:
    """
    Create an HTTP client that talks to your FastAPI app.
    
    📚 LEARNING:
    This is the KEY fixture for integration tests!
    
    It does something clever: it OVERRIDES the real database
    dependency with our test database. So when your endpoint
    calls `get_session()`, it gets our test session instead.
    """
    # Import here to avoid circular imports
    from app.main import app
    from app.api.dependencies.core import get_session
    
    # This function replaces the real get_session
    async def override_get_session():
        yield session
    
    # Tell FastAPI to use our override
    app.dependency_overrides[get_session] = override_get_session
    
    # Create HTTP client
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test"  # Fake URL, doesn't matter
    ) as ac:
        yield ac
    
    # Cleanup: Remove the override
    app.dependency_overrides.clear()


# =============================================================================
# 📚 Data Fixtures — Reusable Test Data
# =============================================================================
# 
# These fixtures create common test objects.
# You'll use these in almost every test.
# =============================================================================

@pytest_asyncio.fixture
async def test_admin_user(session: AsyncSession):
    """
    Create an admin user for testing.
    
    Usage in test:
        async def test_something(test_admin_user):
            # test_admin_user is already created and saved!
            assert test_admin_user.user_type == UserType.ADMIN
    """
    import uuid
    from app.models.user import User
    from app.models.enums import UserType
    
    user = User(
        id=str(uuid.uuid4()),  # UUID for user ID
        email="admin@test.com",
        password_hash="fake_hashed_password",  # Correct field name
        name="Test Admin",  # Required field
        user_type=UserType.ADMIN,
        is_active=True
    )
    session.add(user)
    await session.commit()
    await session.refresh(user)
    
    return user


@pytest_asyncio.fixture
async def test_student_user(session: AsyncSession):
    """
    Create a student user WITH their Student profile.
    
    Returns a tuple: (User, Student)
    
    Usage in test:
        async def test_something(test_student_user):
            user, student = test_student_user
            assert user.user_type == UserType.STUDENT
            assert student.first_name == "Test"
    """
    import uuid
    from app.models.user import User
    from app.models.student import Student
    from app.models.enums import UserType
    
    # Create User first
    user = User(
        id=str(uuid.uuid4()),  # UUID for user ID
        email="student@test.com",
        password_hash="fake_hashed_password",  # Correct field name
        name="Test Student",  # Required field
        user_type=UserType.STUDENT,
        is_active=True
    )
    session.add(user)
    await session.commit()
    await session.refresh(user)
    
    # Create Student profile linked to User
    student = Student(
        user_id=user.id,
        student_id="STU001",
        first_name="Test",
        last_name="Student",
        faculty="Engineering"
    )
    session.add(student)
    await session.commit()
    await session.refresh(student)
    
    return user, student


@pytest_asyncio.fixture
async def test_organization(session: AsyncSession):
    """Create a test organization."""
    from app.models.organization import Organization
    
    org = Organization(
        name="Test Organization",
        description="A test organization for testing",
        is_active=True
    )
    session.add(org)
    await session.commit()
    await session.refresh(org)
    
    return org