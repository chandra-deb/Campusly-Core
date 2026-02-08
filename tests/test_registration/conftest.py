"""
🧪 Registration Test Fixtures — Shared helpers for all registration tests.

📚 LEARNING NOTES:
===================

This conftest.py is SCOPED to the test_registration/ directory.
Fixtures here are available to ALL test files in this directory,
but NOT to tests outside this directory.

This is a pytest feature called "conftest layering":
- tests/conftest.py → available everywhere
- tests/test_registration/conftest.py → available only in this folder

We put registration-specific helpers here to keep the root conftest clean.
"""
import json
import pytest_asyncio
from datetime import datetime, timezone, timedelta

from sqlmodel.ext.asyncio.session import AsyncSession

from tests.factories import (
    create_student,
    create_activity,
    create_organization,
    create_registration,
    create_waitlist_entry,
    create_admin,
    assign_president,
    warm_activity_cache,
)
from app.core.security import create_access_token
from app.models.enums import (
    ActivityStatus, ActivityType, Department,
    RegistrationStatus, WaitlistStatus,
)


# =============================================================================
# HELPER: Create a student with their JWT token
# =============================================================================

@pytest_asyncio.fixture
async def student_with_token(db_session):
    """
    Create a student and return (student, token) tuple.
    
    📚 WHY a tuple?
    Registration tests need BOTH:
    - student object (to check DB state after registration)
    - JWT token (to authenticate the HTTP request)
    """
    student = await create_student(db_session)
    token = create_access_token({
        "sub": student.user.id,
        "student_id": student.id,
    })
    return student, token


@pytest_asyncio.fixture
async def second_student_with_token(db_session):
    """Create a second student (for multi-student tests)."""
    student = await create_student(db_session, name="Second Student")
    token = create_access_token({
        "sub": student.user.id,
        "student_id": student.id,
    })
    return student, token


@pytest_asyncio.fixture
async def third_student_with_token(db_session):
    """Create a third student (for waitlist FIFO tests)."""
    student = await create_student(db_session, name="Third Student")
    token = create_access_token({
        "sub": student.user.id,
        "student_id": student.id,
    })
    return student, token


# =============================================================================
# HELPER: Create activity with warmed Redis cache
# =============================================================================

@pytest_asyncio.fixture
async def activity_with_cache(db_session, fake_redis):
    """
    Create a published activity AND warm its Redis cache.
    
    📚 WHY BOTH?
    The atomic registration path reads from Redis (not DB).
    The standard/fallback path reads from DB.
    We set up both so tests can use either path.
    """
    activity = await create_activity(db_session)
    await warm_activity_cache(fake_redis, activity)
    return activity


@pytest_asyncio.fixture
async def full_activity_with_cache(db_session, fake_redis):
    """
    Create an activity at capacity with 2 registered students.
    Both DB records and Redis cache reflect the full state.
    
    📚 SCENARIO: Activity has max_participants=2, 2 students registered.
    Next registration attempt should go to waitlist.
    """
    activity = await create_activity(
        db_session,
        max_participants=2,
        has_waitlist=True,
        waitlist_max=5,
    )
    
    # Register 2 students to fill capacity
    s1 = await create_student(db_session, name="Fill Student 1")
    s2 = await create_student(db_session, name="Fill Student 2")
    await create_registration(db_session, student=s1, activity=activity)
    await create_registration(db_session, student=s2, activity=activity)
    
    # Warm Redis cache with count=2 (reflecting the 2 registered students)
    await warm_activity_cache(fake_redis, activity, current_count=2)
    
    return activity


@pytest_asyncio.fixture
async def draft_activity(db_session):
    """Create a DRAFT activity (not published)."""
    return await create_activity(db_session, status=ActivityStatus.DRAFT)


@pytest_asyncio.fixture
async def closed_registration_activity(db_session, fake_redis):
    """Create an activity where registration has already closed."""
    now = datetime.now(timezone.utc)
    activity = await create_activity(
        db_session,
        registration_open=now - timedelta(days=14),
        registration_close=now - timedelta(hours=1),  # Closed 1 hour ago
    )
    await warm_activity_cache(fake_redis, activity)
    return activity


@pytest_asyncio.fixture
async def not_yet_open_activity(db_session, fake_redis):
    """Create an activity where registration hasn't opened yet."""
    now = datetime.now(timezone.utc)
    activity = await create_activity(
        db_session,
        registration_open=now + timedelta(days=1),  # Opens tomorrow
        registration_close=now + timedelta(days=7),
    )
    await warm_activity_cache(fake_redis, activity)
    return activity


@pytest_asyncio.fixture
async def completed_activity(db_session):
    """Create a COMPLETED activity."""
    return await create_activity(db_session, status=ActivityStatus.COMPLETED)


@pytest_asyncio.fixture
async def cancelled_activity(db_session):
    """Create a CANCELLED activity."""
    return await create_activity(db_session, status=ActivityStatus.CANCELLED)


# =============================================================================
# HELPER: President fixture for cancel tests
# =============================================================================

@pytest_asyncio.fixture
async def president_with_token(db_session):
    """
    Create a president: a student with PRESIDENT role in an organization.
    Returns (student, user, organization, token).
    
    📚 RBAC IN CAMS:
    A president IS a student. The difference is they have an
    OrganizationRole record with role=PRESIDENT.
    This is checked by the ActivityPermissionVerifier dependency.
    """
    # Create admin who owns the org
    admin = await create_admin(db_session)
    org = await create_organization(db_session, admin_user=admin)
    
    # Create a student and make them president
    student = await create_student(db_session, name="President User")
    await assign_president(db_session, student=student, organization=org)
    
    token = create_access_token({
        "sub": student.user.id,
        "student_id": student.id,
    })
    
    return student, student.user, org, token


# =============================================================================
# HELPER: Activity with lockdown (start date very close)
# =============================================================================

@pytest_asyncio.fixture
async def lockdown_activity(db_session, fake_redis):
    """
    Create an activity that starts very soon (within lockdown period).
    
    📚 LOCKDOWN LOGIC:
    WITHDRAWAL_LOCKDOWN_HOURS = 1
    If now >= (start_date - 1 hour), withdrawal is blocked.
    
    We set start_date to 30 minutes from now, so:
    deadline = start_date - 1h = 30 minutes AGO → lockdown active!
    """
    now = datetime.now(timezone.utc)
    activity = await create_activity(
        db_session,
        start_date=now + timedelta(minutes=30),  # Starts in 30 min
        end_date=now + timedelta(hours=3),
        status=ActivityStatus.PUBLISHED,
    )
    await warm_activity_cache(fake_redis, activity)
    return activity


# =============================================================================
# HELPER: Priority activity (with department prioritization)
# =============================================================================

@pytest_asyncio.fixture
async def priority_activity_with_cache(db_session, fake_redis):
    """
    Create an activity with priority departments configured.
    """
    activity = await create_activity(
        db_session,
        priority_departments=["AI", "CST"],
    )
    await warm_activity_cache(fake_redis, activity)
    return activity
