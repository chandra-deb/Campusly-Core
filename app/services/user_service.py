"""
User Service - Business logic for user management.
"""
from sqlalchemy.orm import selectinload
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.exceptions import NotFoundError, ValidationError
from app.models.user import User
from app.models.student import Student
from app.models.organization_role import OrganizationRole
from app.models.enums import UserType
from app.schemas.user import MeResponse, MeStudentProfile, MeOrganizationRole


async def get_user_by_id(user_id: str, session: AsyncSession) -> User:
    """
    Get a user by their ID.
    
    Args:
        user_id: The ID of the user to retrieve
        session: Database session
        
    Returns:
        User object if found
        
    Raises:
        NotFoundError: If user is not found
    """
    result = await session.exec(select(User).where(User.id == user_id))
    user = result.first()
    
    if not user:
        raise NotFoundError(f"User with ID {user_id} not found")
    
    return user


async def get_user_by_email(email: str, session: AsyncSession) -> User:
    """
    Get a user by their email address.
    
    Args:
        email: The email of the user to retrieve
        session: Database session
        
    Returns:
        User object if found
        
    Raises:
        NotFoundError: If user is not found
    """
    result = await session.exec(select(User).where(User.email == email))
    user = result.first()
    
    if not user:
        raise NotFoundError(f"User with email '{email}' not found")
    
    return user


async def update_user_name(
    user: User,
    new_name: str,
    session: AsyncSession,
) -> User:
    """
    Update a user's display name (username shown on their profile).

    Args:
        user: Authenticated User object
        new_name: New display name
        session: Database session

    Returns:
        Updated User object

    Raises:
        ValidationError: If the name is blank or outside the allowed length
    """
    normalized_name = " ".join(new_name.split())
    
    

    if len(normalized_name) < 2:
        raise ValidationError("Name must be at least 2 characters long")
    if len(normalized_name) > 100:
        raise ValidationError("Name must be at most 100 characters long")

    if user.name == normalized_name:
        return user

    user.name = normalized_name
    session.add(user)
    await session.commit()
    await session.refresh(user)

    return user


async def get_me_data(user: User, session: AsyncSession) -> MeResponse:
    """
    Get enhanced user profile for /me endpoint.
    
    Includes:
    - Basic user info (id, email, name, user_type, is_active, timestamps)
    - Student profile if STUDENT (student_id, department, year - NOT phone)
    - All active organization roles if student has any
    
    Args:
        user: Authenticated User object
        session: Database session
    
    Returns:
        MeResponse with all user context for Flutter to determine UI
    
    Usage:
        ```python
        @router.get("/me", response_model=MeResponse)
        async def get_me(
            current_user: Annotated[User, Depends(get_current_user)],
            session: Annotated[AsyncSession, Depends(get_session)]
        ):
            return await get_me_data(current_user, session)
        ```
    """
    student_profile: MeStudentProfile | None = None
    organization_roles: list[MeOrganizationRole] = []
    
    if user.user_type == UserType.STUDENT:
        # 1. Get student profile
        result = await session.exec(
            select(Student).where(Student.user_id == user.id)
        )
        student = result.first()
        
        if student:
            # Build minimal student profile (no phone for privacy)
            student_profile = MeStudentProfile(
                student_id=student.student_id,
                department=student.department,
                year=student.year
            )
            
            # 2. Get all active organization roles with org details
            assert student.id is not None, "Student ID should not be None for existing student"
            
            role_stmt = (
                select(OrganizationRole)
                .options(selectinload(OrganizationRole.organization))
                .where(
                    OrganizationRole.student_id == student.id,
                    OrganizationRole.is_active == True,
                )
            )
            role_result = await session.exec(role_stmt)
            roles = role_result.all()
            
            # Build list of organization roles
            for role in roles:
                organization_roles.append(
                    MeOrganizationRole(
                        org_id=role.org_id,
                        org_name=role.organization.name,
                        role=role.role,
                        is_active=role.is_active
                    )
                )
    
    return MeResponse(
        id=user.id,
        email=user.email,
        name=user.name,
        user_type=user.user_type,
        is_active=user.is_active,
        email_verified=user.email_verified,
        created_at=user.created_at,
        last_login=user.last_login,
        student_profile=student_profile,
        organization_roles=organization_roles
    )
