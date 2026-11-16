"""
Attendance dependencies for permission checking.
Ensures only presidents can manage attendance windows for their activities.
"""
from typing import Annotated
from fastapi import Depends
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.dependencies.core import get_session
from app.api.dependencies.auth import get_current_user, get_student_profile
from app.models.user import User
from app.models.student import Student
from app.models.organization_role import OrganizationRole
from app.models.activity import Activity
from app.models.activity_session import ActivitySession
from app.models.attendance_window import AttendanceWindow
from app.models.activity_registration import ActivityRegistration
from app.models.enums import OrgRole, UserType, RegistrationStatus
from app.exceptions import AuthorizationError, NotFoundError


async def get_session_for_president(
    session_id: int,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_session)]
) -> ActivitySession:
    """
    Fetch an ActivitySession and verify the current user is president of 
    the organization that owns the activity.
    
    Args:
        session_id: ActivitySession ID from path
        current_user: Current authenticated user
        db: Database session
        
    Returns:
        ActivitySession if user has permission
        
    Raises:
        NotFoundError: If session doesn't exist
        AuthorizationError: If user is not president of the org
    """
    # 1. Fetch the session
    activity_session = await db.get(ActivitySession, session_id)
    if not activity_session:
        raise NotFoundError(f"Session with id {session_id} not found")
    
    # 2. Fetch the activity to get org_id
    activity = await db.get(Activity, activity_session.activity_id)
    if not activity:
        raise NotFoundError(f"Activity not found for session {session_id}")
    
    # 3. Admin override
    if current_user.user_type == UserType.ADMIN:
        return activity_session
        
    # 3a. Fast path: Reviewer email override
    if current_user.email in activity.reviewer_emails:
        return activity_session
    
    # 4. Must be a student
    stmt = select(Student).where(Student.user_id == current_user.id)
    result = await db.exec(stmt)
    student = result.first()
    
    if not student:
        raise AuthorizationError("User is not a student")
    
    # 5. Check Organization Role - must be president
    stmt = select(OrganizationRole).where(
        OrganizationRole.student_id == student.id,
        OrganizationRole.org_id == activity.org_id,
        OrganizationRole.role == OrgRole.PRESIDENT,
        OrganizationRole.is_active == True  # noqa: E712
    )
    result = await db.exec(stmt)
    role = result.first()
    
    if not role:
        raise AuthorizationError(
            "You must be the President of the organization to manage attendance windows."
        )
    
    return activity_session


async def get_window_for_president(
    window_id: int,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_session)]
) -> AttendanceWindow:
    """
    Fetch an AttendanceWindow and verify the current user is president of 
    the organization that owns the activity.
    
    Args:
        window_id: AttendanceWindow ID from path
        current_user: Current authenticated user
        db: Database session
        
    Returns:
        AttendanceWindow if user has permission
        
    Raises:
        NotFoundError: If window doesn't exist
        AuthorizationError: If user is not president of the org
    """
    # 1. Fetch the window
    window = await db.get(AttendanceWindow, window_id)
    if not window:
        raise NotFoundError(f"Window with id {window_id} not found")
    
    # 2. Fetch the session to get activity
    activity_session = await db.get(ActivitySession, window.session_id)
    if not activity_session:
        raise NotFoundError(f"Session not found for window {window_id}")
    
    # 3. Fetch the activity to get org_id
    activity = await db.get(Activity, activity_session.activity_id)
    if not activity:
        raise NotFoundError(f"Activity not found for window {window_id}")
    
    # 4. Admin override
    if current_user.user_type == UserType.ADMIN:
        return window
        
    # 4a. Fast path: Reviewer email override
    if current_user.email in activity.reviewer_emails:
        return window
    
    # 5. Must be a student
    stmt = select(Student).where(Student.user_id == current_user.id)
    result = await db.exec(stmt)
    student = result.first()
    
    if not student:
        raise AuthorizationError("User is not a student")
    
    # 6. Check Organization Role - must be president
    stmt = select(OrganizationRole).where(
        OrganizationRole.student_id == student.id,
        OrganizationRole.org_id == activity.org_id,
        OrganizationRole.role == OrgRole.PRESIDENT,
        OrganizationRole.is_active == True  # noqa: E712
    )
    result = await db.exec(stmt)
    role = result.first()
    
    if not role:
        raise AuthorizationError(
            "You must be the President of the organization to manage this attendance window."
        )
    
    return window


async def get_session_with_activity_verification(
    activity_id: int,
    session_id: int,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_session)]
) -> ActivitySession:
    """
    Fetch an ActivitySession and verify it belongs to the specified activity.
    Also verifies the current user is president of the organization that owns the activity.
    
    This prevents presidents from accessing sessions of other activities
    by verifying the session → activity chain.
    
    Args:
        activity_id: Activity ID from path (must match session's activity)
        session_id: ActivitySession ID from path
        current_user: Current authenticated user
        db: Database session
        
    Returns:
        ActivitySession if ownership is verified
        
    Raises:
        NotFoundError: If session doesn't exist or doesn't belong to this activity
        AuthorizationError: If user is not president of the org
    """
    # 1. Fetch session
    activity_session = await db.get(ActivitySession, session_id)
    if not activity_session:
        raise NotFoundError(f"Session with id {session_id} not found")
    
    # 2. Verify session belongs to the specified activity
    if activity_session.activity_id != activity_id:
        raise NotFoundError(
            f"Session {session_id} does not belong to activity {activity_id}"
        )
    
    # 3. Fetch the activity to get org_id
    activity = await db.get(Activity, activity_id)
    if not activity:
        raise NotFoundError(f"Activity with id {activity_id} not found")
    
    # 4. Admin override
    if current_user.user_type == UserType.ADMIN:
        return activity_session
    
    # 5. Must be a student
    stmt = select(Student).where(Student.user_id == current_user.id)
    result = await db.exec(stmt)
    student = result.first()
    
    if not student:
        raise AuthorizationError("User is not a student")
    
    # 6. Check Organization Role - must be president
    stmt = select(OrganizationRole).where(
        OrganizationRole.student_id == student.id,
        OrganizationRole.org_id == activity.org_id,
        OrganizationRole.role == OrgRole.PRESIDENT,
        OrganizationRole.is_active == True  # noqa: E712
    )
    result = await db.exec(stmt)
    role = result.first()
    
    if not role:
        raise AuthorizationError(
            "You must be the President of the organization to access this session's statistics."
        )
    
    return activity_session


async def get_activity_for_registered_student(
    activity_id: int,
    student: Annotated[Student, Depends(get_student_profile)],
    db: Annotated[AsyncSession, Depends(get_session)]
) -> Activity:
    """
    Fetch an Activity and verify the current student is registered for it.
    
    Use this for endpoints where students view their attendance progress.
    
    Args:
        activity_id: Activity ID from path
        student: Current student profile
        db: Database session
        
    Returns:
        Activity if student is registered
        
    Raises:
        NotFoundError: If activity doesn't exist
        AuthorizationError: If student is not registered
    """
    from app.services.team_registration_service import ensure_team_registration_current
    await ensure_team_registration_current(db, activity_id)
    # 1. Fetch the activity
    activity = await db.get(Activity, activity_id)
    if not activity:
        raise NotFoundError(f"Activity with id {activity_id} not found")
    
    # 2. Check registration
    stmt = select(ActivityRegistration).where(
        ActivityRegistration.student_id == student.id,
        ActivityRegistration.activity_id == activity_id,
        ActivityRegistration.status == RegistrationStatus.REGISTERED
    )
    result = await db.exec(stmt)
    registration = result.first()
    
    if not registration:
        raise AuthorizationError(
            "You are not registered for this activity."
        )
    
    return activity


async def get_window_with_activity_verification(
    activity_id: int,
    window_id: int,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_session)]
) -> AttendanceWindow:
    """
    Fetch an AttendanceWindow and verify it belongs to the specified activity.
    Also verifies the current user is president of the organization that owns the activity.
    
    This prevents presidents from accessing attendance windows of other activities
    by verifying the window → session → activity chain.
    
    Args:
        activity_id: Activity ID from path (must match window's activity)
        window_id: AttendanceWindow ID from path
        current_user: Current authenticated user
        db: Database session
        
    Returns:
        AttendanceWindow if ownership is verified
        
    Raises:
        NotFoundError: If window doesn't exist or doesn't belong to this activity
        AuthorizationError: If user is not president of the org
    """
    # Fetch window with joins to verify chain
    from sqlalchemy.orm import selectinload
    
    stmt = (
        select(AttendanceWindow)
        .options(
            selectinload(AttendanceWindow.session)
            .selectinload(ActivitySession.activity)
        )
        .where(AttendanceWindow.id == window_id)
    )
    result = await db.exec(stmt)
    window = result.first()
    
    if not window:
        raise NotFoundError(f"Window with id {window_id} not found")
    
    # Verify window belongs to the specified activity
    if window.session.activity_id != activity_id:
        raise NotFoundError(
            f"Window {window_id} does not belong to activity {activity_id}"
        )
    
    activity = window.session.activity
    
    # Admin override
    if current_user.user_type == UserType.ADMIN:
        return window
    
    # Must be a student
    stmt = select(Student).where(Student.user_id == current_user.id)
    result = await db.exec(stmt)
    student = result.first()
    
    if not student:
        raise AuthorizationError("User is not a student")
    
    # Check Organization Role - must be president
    stmt = select(OrganizationRole).where(
        OrganizationRole.student_id == student.id,
        OrganizationRole.org_id == activity.org_id,
        OrganizationRole.role == OrgRole.PRESIDENT,
        OrganizationRole.is_active == True  # noqa: E712
    )
    result = await db.exec(stmt)
    role = result.first()
    
    if not role:
        raise AuthorizationError(
            "You must be the President of the organization to access this window."
        )
    
    return window
