"""
Authentication dependencies for FastAPI dependency injection.
Provides middleware for protected endpoints and role-based access control.
"""
from typing import Annotated
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.database import get_session
from app.exceptions import NotFoundError
from app.models.user import User
from app.models.student import Student
from app.models.enums import UserType
from sqlmodel import select

from app.schemas.auth import LoginRequest
from app.services.auth_service import authenticate_user
from app.models.organization import Organization

security = HTTPBasic() 


async def get_current_user(
    credentials: Annotated[HTTPBasicCredentials, Depends(security)],
    session: Annotated[AsyncSession, Depends(get_session)]
) -> User:
    login_data = LoginRequest(
        name=credentials.username,
        password=credentials.password
    )
    user = await authenticate_user(login_data=login_data, session=session)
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
