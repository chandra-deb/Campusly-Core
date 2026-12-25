"""
Authentication dependencies for FastAPI dependency injection.
Provides middleware for protected endpoints and role-based access control.
"""
from typing import Annotated
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.dependencies.core import get_session
from app.exceptions import NotFoundError, AuthenticationError, AuthorizationError
from app.models.user import User
from app.models.student import Student
from app.models.enums import UserType, OrgRole
from app.models.organization_role import OrganizationRole
from app.services.permission_service import PermissionService
from sqlmodel import select

from app.core.security import verify_token
from app.models.organization import Organization

security = HTTPBearer()


async def get_current_user(
    credentials: Annotated[HTTPAuthorizationCredentials, Depends(security)],
    session: Annotated[AsyncSession, Depends(get_session)]
) -> User:
    """
    Get current authenticated user from JWT Bearer token.
    
    Extracts JWT from Authorization header, verifies it, and fetches user from database.
    
    Args:
        credentials: HTTP Bearer credentials containing JWT token
        session: Database session
    
    Returns:
        Authenticated User object
    
    Raises:
        AuthenticationError: If token is invalid or user not found
    """
    # Verify and decode JWT token
    payload = verify_token(credentials.credentials, expected_type="access")
    
    # Extract user ID from token payload
    user_id: str | None = payload.get("sub")
    if not user_id:
        raise AuthenticationError("Invalid token payload")
    
    # Fetch user from database
    user = await session.get(User, user_id)
    if not user:
        raise AuthenticationError("User not found")
    
    # Check if user is active
    if not user.is_active:
        raise AuthenticationError("User account is inactive")
    
    return user


async def get_current_user_with_student_profile(
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)]
) -> tuple[User, Student | None]:
    """
    Get current user with their student profile loaded (if they're a student).
    
    Args:
        current_user: Current authenticated user
        session: Database session
    
    Returns:
        Tuple of (User, Student or None)
    
    Usage:
        ```python
        @router.get("/me")
        async def get_profile(
            user_data: Annotated[tuple[User, Student | None], Depends(get_current_user_with_student_profile)]
        ):
            user, student = user_data
            return {"user": user, "student": student}
        ```
    """
    student_profile = None
    
    if current_user.user_type == UserType.STUDENT:
        result = await session.exec(
            select(Student).where(Student.user_id == current_user.id)
        )
        student_profile = result.first()
    
    return current_user, student_profile


async def require_admin(
    current_user: Annotated[User, Depends(get_current_user)]
) -> User:
    """
    Require current user to be an ADMIN.
    
    Use this dependency for admin-only endpoints.
    
    Args:
        current_user: Current authenticated user
    
    Returns:
        Current user (verified as admin)
    
    Raises:
        HTTPException: If user is not an admin
    
    Usage:
        ```python
        @router.get("/admin/dashboard")
        async def admin_dashboard(
            admin: Annotated[User, Depends(require_admin)]
        ):
            return {"message": "Admin only"}
        ```
    """
    if current_user.user_type != UserType.ADMIN:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin access required"
        )
    return current_user


async def require_student(
    current_user: Annotated[User, Depends(get_current_user)]
) -> User:
    """
    Require current user to be a STUDENT.
    
    Use this dependency for student-only endpoints.
    
    Args:
        current_user: Current authenticated user
    
    Returns:
        Current user (verified as student)
    
    Raises:
        HTTPException: If user is not a student
    
    Usage:
        ```python
        @router.get("/student/dashboard")
        async def student_dashboard(
            student: Annotated[User, Depends(require_student)]
        ):
            return {"message": "Student only"}
        ```
    """
    if current_user.user_type != UserType.STUDENT:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Student access required"
        )
    return current_user


async def get_org_for_admin(
    org_id: int,
    current_user: Annotated[User, Depends(require_admin)],
    session: Annotated[AsyncSession, Depends(get_session)]
) -> Organization:
    """
    Dependency to fetch an organization and verify the current admin owns it.
    """
    org = await session.get(Organization, org_id)
    if not org:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Organization not found"
        )
    
    if org.created_by != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have permission to manage this organization"
        )
    
    return org


async def get_current_student_id_from_token(
    credentials: Annotated[HTTPAuthorizationCredentials, Depends(security)]
) -> int:
    """
    Get the student_id directly from the JWT token (Fast Lane).
    
    This dependency avoids database queries entirely by trusting the
    'student_id' claim baked into the Access Token.
    
    Args:
        credentials: HTTP Bearer credentials
    
    Returns:
        student_id (int)
    
    Raises:
        AuthenticationError: If token is invalid or student_id is missing (forcing re-login)
    """
    # Verify token
    payload = verify_token(credentials.credentials, expected_type="access")
    
    # Extract student_id
    student_id = payload.get("student_id")
    
    if student_id is None:
        # Token is valid but missing student_id (e.g., old token or not a student)
        # We raise 401 to force the client to refresh/re-login and get a new token
        raise AuthenticationError(
            "Student ID missing from token. Please log in again."
        )
        
    return int(student_id)


async def get_student_profile(
    current_user: Annotated[User, Depends(require_student)],
    session: Annotated[AsyncSession, Depends(get_session)]
) -> Student:
    """
    Get the Student profile for the authenticated student user.
    
    This dependency chains after require_student to also fetch the Student
    record from the database. Use this when you need the student.id for
    database operations (e.g., registrations).
    
    Args:
        current_user: Current authenticated user (verified as student)
        session: Database session
    
    Returns:
        Student profile object
    
    Raises:
        HTTPException 404: If student profile doesn't exist (data integrity issue)
    
    Usage:
        ```python
        @router.post("/activities/{activity_id}/register")
        async def register_for_activity(
            activity_id: int,
            student: Annotated[Student, Depends(get_student_profile)],
            session: Annotated[AsyncSession, Depends(get_session)]
        ):
            # student.id is available for registration
            return await registration_service.register(session, activity_id, student.id)
        ```
    """
    result = await session.exec(
        select(Student).where(Student.user_id == current_user.id)
    )
    student = result.first()
    
    if not student:
        # This shouldn't happen if data integrity is maintained
        # Every STUDENT user should have a Student profile
        raise NotFoundError(
            message="Student profile not found for the current user"
        )
    
    return student


# =============================================================================
# President Role Dependencies
# =============================================================================

async def require_president(
    student: Annotated[Student, Depends(get_student_profile)],
    session: Annotated[AsyncSession, Depends(get_session)]
) -> tuple[Student, OrganizationRole]:
    """
    Require current user to be a president of ANY organization.
    
    This dependency chains after get_student_profile and verifies the student
    has an active PRESIDENT role in at least one organization.
    
    Args:
        student: Current student profile (verified as student user)
        session: Database session
    
    Returns:
        Tuple of (Student, OrganizationRole) - the student and their president role
    
    Raises:
        HTTPException 403: If student is not a president of any organization
    
    Usage:
        ```python
        @router.get("/president/dashboard")
        async def president_dashboard(
            president_data: Annotated[tuple[Student, OrganizationRole], Depends(require_president)]
        ):
            student, role = president_data
            return {"org_id": role.org_id, "student_id": student.id}
        ```
    """
    assert student.id is not None, "Student ID should not be None for existing student"
    
    result = await session.exec(
        select(OrganizationRole).where(
            OrganizationRole.student_id == student.id,
            OrganizationRole.role == OrgRole.PRESIDENT,
            OrganizationRole.is_active == True,
        )
    )
    role = result.first()
    
    if not role:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="President access required. You are not a president of any organization."
        )
    
    return student, role


async def require_president_of_org(
    org_id: int,
    student: Annotated[Student, Depends(get_student_profile)],
    session: Annotated[AsyncSession, Depends(get_session)]
) -> tuple[Student, OrganizationRole, Organization]:
    """
    Require current user to be president of a SPECIFIC organization.
    
    Use this for endpoints that operate on a specific organization's resources,
    like creating activities or managing attendance for that org.
    
    Args:
        org_id: The organization ID from the path parameter
        student: Current student profile (verified as student user)
        session: Database session
    
    Returns:
        Tuple of (Student, OrganizationRole, Organization)
    
    Raises:
        HTTPException 404: If organization doesn't exist
        HTTPException 403: If student is not president of this organization
    
    Usage:
        ```python
        @router.post("/organizations/{org_id}/activities")
        async def create_activity(
            org_id: int,
            president_data: Annotated[
                tuple[Student, OrganizationRole, Organization], 
                Depends(require_president_of_org)
            ],
            session: Annotated[AsyncSession, Depends(get_session)]
        ):
            student, role, org = president_data
            # Create activity for org
        ```
    """
    # 1. Verify organization exists
    org = await session.get(Organization, org_id)
    if not org:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Organization not found"
        )
    
    # 2. Verify student is president of THIS organization
    assert student.id is not None, "Student ID should not be None for existing student"
    
    result = await session.exec(
        select(OrganizationRole).where(
            OrganizationRole.student_id == student.id,
            OrganizationRole.org_id == org_id,
            OrganizationRole.role == OrgRole.PRESIDENT,
            OrganizationRole.is_active == True,
        )
    )
    role = result.first()
    
    if not role:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"You are not the president of this organization"
        )
    
    return student, role, org


async def require_real_president_of_org(
    org_id: int,
    student: Annotated[Student, Depends(get_student_profile)],
    session: Annotated[AsyncSession, Depends(get_session)]
) -> tuple[Student, OrganizationRole, Organization]:
    """
    Require current user to be the real (non-acting) president of an organization.

    Used only for granting/revoking acting-president authority so an acting
    delegate cannot delegate further or revoke themselves.
    """
    org = await session.get(Organization, org_id)
    if not org:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Organization not found"
        )

    assert student.id is not None, "Student ID should not be None for existing student"

    result = await session.exec(
        select(OrganizationRole).where(
            OrganizationRole.student_id == student.id,
            OrganizationRole.org_id == org_id,
            OrganizationRole.role == OrgRole.PRESIDENT,
            OrganizationRole.is_active == True,
            OrganizationRole.is_acting == False,
        )
    )
    role = result.first()

    if not role:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the president of this organization can manage the acting president",
        )

    return student, role, org


async def require_org_team_viewer(
    org_id: int,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> tuple[User, Organization]:
    """Require real PRESIDENT, Acting President, or org-owning ADMIN of active `org_id`.

    Built on `get_current_user` (never `require_student`) so org-owning admins have
    read access alongside student presidents.
    """
    org = await session.get(Organization, org_id)
    if org is None:
        raise NotFoundError(
            "Organization not found",
            details={"code": "organization_not_found"},
        )

    if not await PermissionService.can_view_org_team(session, current_user, org_id):
        raise AuthorizationError(
            "You do not have permission to view this organization's team",
            details={"code": "permission_denied"},
        )

    return current_user, org


async def require_org_team_manager(
    org_id: int,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> tuple[User, Organization]:
    """Require real (non-acting) PRESIDENT or org-owning ADMIN of active `org_id`.

    Built on `get_current_user` (never `require_student`); rejects Acting Presidents
    and all regular/powered MEMBERs.
    """
    org = await session.get(Organization, org_id)
    if org is None:
        raise NotFoundError(
            "Organization not found",
            details={"code": "organization_not_found"},
        )

    if not await PermissionService.can_manage_org_members(session, current_user, org_id):
        raise AuthorizationError(
            "Only the organization's president or owning admin can manage organization members",
            details={"code": "permission_denied"},
        )

    return current_user, org
