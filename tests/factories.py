"""
🏭 Test Factories — Create Test Data with Minimal Boilerplate

📚 LEARNING NOTES:
===================

Factory-boy is a library that lets you create test data CLEANLY.

WITHOUT factories (verbose, error-prone):
    user = User(
        id=str(uuid.uuid4()),
        email="test1@test.com",
        password_hash=hash_password("pass"),
        name="Test User 1",
        user_type=UserType.STUDENT,
        is_active=True,
    )
    session.add(user)
    await session.flush()
    student = Student(user_id=user.id, student_id="STU-001", department=Department.CST, year=2)
    session.add(student)
    await session.flush()

WITH factories (clean, 1 line):
    student = await create_student(session)

Key principle: Factories provide SENSIBLE DEFAULTS.
You only override what matters for your specific test.
"""
import uuid
from datetime import datetime, timezone, timedelta
from typing import Optional

from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.security import hash_password
from app.models.user import User
from app.models.student import Student
from app.models.organization import Organization
from app.models.organization_role import OrganizationRole
from app.models.activity import Activity
from app.models.registration_track import RegistrationTrack
from app.models.activity_registration import ActivityRegistration
from app.models.registration_waitlist import RegistrationWaitlist
from app.models.enums import (
    UserType, Department, ActivityStatus, ActivityType,
    OrgRole, RegistrationStatus, WaitlistStatus,
)


# =============================================================================
# COUNTERS — Ensure unique values across factory calls
# =============================================================================
# 📚 WHY counters?
# Each test might create multiple users/students. We need unique emails,
# student IDs, etc. A simple counter ensures uniqueness without UUID noise.

_counter = {"value": 0}


def _next_id() -> int:
    """Get next unique counter value."""
    _counter["value"] += 1
    return _counter["value"]


def reset_counters():
    """Reset counters between tests if needed."""
    _counter["value"] = 0


# =============================================================================
# USER FACTORIES
# =============================================================================

async def create_user(
    session: AsyncSession,
    *,
    email: Optional[str] = None,
    name: Optional[str] = None,
    user_type: UserType = UserType.STUDENT,
    password: str = "password123",
    is_active: bool = True,
) -> User:
    """
    Create a User in the test database.
    
    Args:
        session: Test database session
        email: Custom email (auto-generated if None)
        name: Custom name (auto-generated if None)  
        user_type: ADMIN or STUDENT
        password: Plain text password (hashed automatically)
        is_active: Whether user is active
    
    Returns:
        User object with ID populated
    """
    n = _next_id()
    user = User(
        id=str(uuid.uuid4()),
        email=email or f"user_{n}@test.com",
        password_hash=hash_password(password),
        name=name or f"Test User {n}",
        user_type=user_type,
        is_active=is_active,
    )
    session.add(user)
    await session.flush()
    return user


async def create_admin(session: AsyncSession, **kwargs) -> User:
    """Shorthand to create an admin user."""
    kwargs.setdefault("user_type", UserType.ADMIN)
    kwargs.setdefault("name", "Admin User")
    return await create_user(session, **kwargs)


# =============================================================================
# STUDENT FACTORIES
# =============================================================================

async def create_student(
    session: AsyncSession,
    *,
    user: Optional[User] = None,
    student_id: Optional[str] = None,
    department: Department = Department.CST,
    year: int = 2,
    email: Optional[str] = None,
    name: Optional[str] = None,
) -> Student:
    """
    Create a Student (and its associated User if not provided).
    
    📚 IMPORTANT: A Student ALWAYS needs a User parent.
    If you don't provide a user, this factory creates one automatically.
    
    Args:
        session: Test database session
        user: Existing User to link to (created if None)
        student_id: University student ID (auto-generated if None)
        department: Student's department
        year: Student's year
        email: Custom email for auto-created user
        name: Custom name for auto-created user
    
    Returns:
        Student object with user relationship set
    """
    # Create parent User if not provided
    if user is None:
        user = await create_user(
            session,
            email=email,
            name=name,
            user_type=UserType.STUDENT,
        )
    
    n = _next_id()
    student = Student(
        user_id=user.id,
        student_id=student_id or f"STU-{n:04d}",
        department=department,
        year=year,
    )
    session.add(student)
    await session.flush()
    
    # Attach bidirectional reference for convenience
    student.user = user
    return student


# =============================================================================
# ORGANIZATION FACTORIES
# =============================================================================

async def create_organization(
    session: AsyncSession,
    *,
    name: Optional[str] = None,
    created_by: Optional[str] = None,
    admin_user: Optional[User] = None,
) -> Organization:
    """
    Create an Organization.
    
    If no admin_user or created_by is provided, creates an admin user.
    """
    if created_by is None:
        if admin_user is None:
            admin_user = await create_admin(session)
        created_by = admin_user.id
    
    n = _next_id()
    org = Organization(
        name=name or f"Test Org {n}",
        description=f"Test organization {n}",
        created_by=created_by,
        is_active=True,
    )
    session.add(org)
    await session.flush()
    return org


async def assign_president(
    session: AsyncSession,
    *,
    student: Student,
    organization: Organization,
) -> OrganizationRole:
    """
    Assign a student as president of an organization.
    
    📚 In CAMS, a president is a Student with an OrganizationRole
    record where role=PRESIDENT. This is your RBAC pattern.
    """
    role = OrganizationRole(
        student_id=student.id,
        org_id=organization.id,
        role=OrgRole.PRESIDENT,
        is_active=True,
    )
    session.add(role)
    await session.flush()
    return role


# =============================================================================
# ACTIVITY FACTORIES
# =============================================================================

async def create_activity(
    session: AsyncSession,
    *,
    org: Optional[Organization] = None,
    created_by: Optional[str] = None,
    title: Optional[str] = None,
    status: ActivityStatus = ActivityStatus.PUBLISHED,
    max_participants: Optional[int] = 30,
    has_waitlist: bool = True,
    waitlist_max: Optional[int] = 10,
    registration_open: Optional[datetime] = None,
    registration_close: Optional[datetime] = None,
    start_date: Optional[datetime] = None,
    end_date: Optional[datetime] = None,
    activity_type: ActivityType = ActivityType.GENERAL,
    priority_departments: Optional[list[str]] = None,
    member_invite_token: Optional[str] = None,
) -> Activity:
    """
    Create an Activity with sensible defaults for testing.
    
    Defaults create a PUBLISHED activity with:
    - Registration window open (yesterday to next week)
    - Starts in 14 days (no lockdown issues)
    - 30 max participants with waitlist of 10
    
    Override any field to test specific scenarios.
    """
    now = datetime.now(timezone.utc)
    
    # Create org if not provided
    if org is None:
        org = await create_organization(session)
    
    if created_by is None:
        created_by = org.created_by  # type: ignore
    
    n = _next_id()
    activity = Activity(
        org_id=org.id,  # type: ignore
        created_by=created_by,  # type: ignore
        title=title or f"Test Activity {n}",
        description=f"Test activity description {n}",
        type=activity_type,
        max_participants=max_participants,
        has_waitlist=has_waitlist,
        waitlist_max=waitlist_max,
        registration_open=registration_open or (now - timedelta(days=1)),
        registration_close=registration_close or (now + timedelta(days=7)),
        start_date=start_date or (now + timedelta(days=14)),
        end_date=end_date or (now + timedelta(days=14, hours=3)),
        status=status,
        published_at=now if status == ActivityStatus.PUBLISHED else None,
        priority_departments=priority_departments or [],
        member_invite_token=member_invite_token,
    )
    session.add(activity)
    await session.flush()

    # Keep tests aligned with production behavior: every activity has a default track.
    default_track = RegistrationTrack(
        activity_id=activity.id,  # type: ignore[arg-type]
        name="General",
        description="Factory default track",
        display_order=1,
        is_active=True,
        requires_approval=False,
        max_participants=max_participants,
        has_waitlist=has_waitlist,
        waitlist_max=waitlist_max,
        questionnaire_schema={},
    )
    session.add(default_track)
    await session.flush()

    return activity


async def _get_or_create_default_track(
    session: AsyncSession,
    activity: Activity,
) -> RegistrationTrack:
    """Return the activity's default track, creating one if needed."""
    assert activity.id is not None, "Activity must be persisted before creating track"

    stmt = select(RegistrationTrack).where(
        RegistrationTrack.activity_id == activity.id,
        RegistrationTrack.name == "General",
    )
    result = await session.exec(stmt)
    track = result.first()
    if track:
        return track

    track = RegistrationTrack(
        activity_id=activity.id,
        name="General",
        description="Auto-created default track",
        display_order=1,
        is_active=True,
        requires_approval=False,
        max_participants=activity.max_participants,
        has_waitlist=activity.has_waitlist,
        waitlist_max=activity.waitlist_max,
        questionnaire_schema={},
    )
    session.add(track)
    await session.flush()
    return track


async def create_draft_activity(session: AsyncSession, **kwargs) -> Activity:
    """Shorthand to create a DRAFT activity."""
    kwargs["status"] = ActivityStatus.DRAFT
    return await create_activity(session, **kwargs)


async def create_full_activity(
    session: AsyncSession,
    *,
    max_participants: int = 2,
    **kwargs,
) -> Activity:
    """
    Create a published activity that is at capacity.
    Useful for testing waitlist scenarios.
    """
    return await create_activity(
        session,
        max_participants=max_participants,
        has_waitlist=True,
        **kwargs,
    )


# =============================================================================
# REGISTRATION FACTORIES
# =============================================================================

async def create_registration(
    session: AsyncSession,
    *,
    student: Student,
    activity: Activity,
    track: Optional[RegistrationTrack] = None,
    status: RegistrationStatus = RegistrationStatus.REGISTERED,
    used_member_invite: bool = False,
    is_priority: bool = False,
) -> ActivityRegistration:
    """
    Create an ActivityRegistration record.
    
    📚 In the real flow, registrations come from Redis → background worker → DB.
    In tests, we skip that pipeline and create directly in DB.
    This is fine because we're testing business logic, not the Redis pipeline.
    """
    if track is None:
        track = await _get_or_create_default_track(session, activity)

    registration = ActivityRegistration(
        student_id=student.id,  # type: ignore
        activity_id=activity.id,  # type: ignore
        track_id=track.id,  # type: ignore[arg-type]
        status=status,
        registered_at=datetime.now(timezone.utc),
        is_priority=is_priority,
        used_member_invite=used_member_invite,
    )
    session.add(registration)
    await session.flush()
    return registration


async def create_waitlist_entry(
    session: AsyncSession,
    *,
    student: Student,
    activity: Activity,
    track: Optional[RegistrationTrack] = None,
    status: WaitlistStatus = WaitlistStatus.WAITING,
    joined_at: Optional[datetime] = None,
) -> RegistrationWaitlist:
    """
    Create a RegistrationWaitlist entry.
    
    📚 joined_at is critical for FIFO ordering.
    If you need to test promotion order, set explicit joined_at values:
      entry_a = await create_waitlist_entry(session, ..., joined_at=T+0)
      entry_b = await create_waitlist_entry(session, ..., joined_at=T+1)
    Then entry_a should be promoted first.
    """
    if track is None:
        track = await _get_or_create_default_track(session, activity)

    entry = RegistrationWaitlist(
        student_id=student.id,  # type: ignore
        activity_id=activity.id,  # type: ignore
        track_id=track.id,  # type: ignore[arg-type]
        status=status,
        joined_at=joined_at or datetime.now(timezone.utc),
    )
    session.add(entry)
    await session.flush()
    return entry


# =============================================================================
# REDIS CACHE HELPERS
# =============================================================================

async def warm_activity_cache(
    redis_client,
    activity: Activity,
    current_count: int = 0,
) -> None:
    """
    Pre-populate Redis with activity config for atomic registration.
    
    📚 WHY THIS EXISTS:
    Your register_atomic() reads config from Redis, not DB.
    In tests, we need to set up this cache manually since we're
    not going through the full publish flow.
    
    This mirrors what ActivityService.warm_activity_cache() does
    in production when an activity is published.
    """
    import json
    
    config_key = f"activity:{activity.id}:config"
    count_key = f"activity:{activity.id}:count"
    
    await redis_client.hset(config_key, mapping={
        "max_participants": str(activity.max_participants if activity.max_participants is not None else -1),
        "waitlist_max": str(activity.waitlist_max if activity.waitlist_max is not None else -1),
        "has_waitlist": "1" if activity.has_waitlist else "0",
        "registration_open": activity.registration_open.isoformat() if activity.registration_open else "",
        "registration_close": activity.registration_close.isoformat() if activity.registration_close else "",
        "priority_departments": json.dumps(activity.priority_departments or []),
    })
    
    await redis_client.set(count_key, str(current_count))
