"""
Authentication service - Business logic for user authentication.
Handles registration, login, token creation, and validation.
"""
import logging
from datetime import datetime, timezone
import uuid
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession
from app.models.user import User
from app.models.student import Student
from app.models.enums import UserType
from app.core.security import hash_password, verify_password, create_tokens_for_user, verify_token
from app.schemas.auth import LoginRequest, RegisterRequest, RegisterAdminRequest
from app.exceptions import ConflictError, AuthenticationError

logger = logging.getLogger(__name__)

async def register_admin(
    registration_data: RegisterAdminRequest,
    session: AsyncSession
) -> User:
    """
    Register a new admin user.
    
    Args:
        registration_data: Registration form data
        session: Database session
    
    Returns:
        Created User object
    
    Raises:
        ConflictError: If email already exists
    """
    # Check if email already exists
    result = await session.exec(
        # TODO: change to email when email field is later auth oauth2 setup
        select(User).where(User.name == registration_data.name)
    )
    existing_user = result.first()
    if existing_user:
        raise ConflictError("Name already registered")
    
    # Create User record
    user_id = str(uuid.uuid4())
    user = User(
        id=user_id,
        email=registration_data.email,
        password_hash=hash_password(registration_data.password),
        name=registration_data.name,
        user_type=UserType.ADMIN,
    )
    session.add(user)
    
    # Commit transaction
    await session.commit()
    await session.refresh(user)
    
    return user


async def register_student(
    # TODO: make RegisterRequest align with User and Student models
    registration_data: RegisterRequest,
    session: AsyncSession
) -> User:
    """
    Register a new student user.
    
    Creates both User and Student records in a transaction.
    
    Args:
        registration_data: Registration form data
        session: Database session
    
    Returns:
        Created User object
    
    Raises:
        ConflictError: If email or student_id already exists
    """
    # Check if email already exists
    result = await session.exec(
        select(User).where(User.email == registration_data.email)
    )
    existing_user = result.first()
    if existing_user:
        raise ConflictError("Email already registered")
    
    # Check if student_id already exists
    result = await session.exec(
        select(Student).where(Student.student_id == registration_data.student_id)
    )
    existing_student = result.first()
    if existing_student:
        raise ConflictError("Student ID already registered")
    
    # Create User record
    user_id = str(uuid.uuid4())
    user = User(
        id=user_id,
        email=registration_data.email,
        password_hash=hash_password(registration_data.password),
        name=registration_data.name,
        user_type=UserType.STUDENT,
    )
    session.add(user)
    
    # Create Student profile
    student = Student(
        user_id=user_id,
        student_id=registration_data.student_id,
        department=registration_data.department,
        year=registration_data.year,
        phone=registration_data.phone
    )
    session.add(student)
    
    # Commit transaction
    await session.commit()
    await session.refresh(user)
    
    return user


async def authenticate_user(
    login_data: LoginRequest,
    session: AsyncSession
) -> User:
    """
    Authenticate a user with email and password.
    
    Args:
        login_data: Login credentials
        session: Database session
    
    Returns:
        Authenticated User object
    
    Raises:
        AuthenticationError: If credentials are invalid or account is inactive
    """
    # Find user by email
    result = await session.exec(
        select(User).where(User.email == login_data.email)
    )
    user: User|None = result.first()
    
    # Verify user exists and password is correct
    if not user or not verify_password(login_data.password, user.password_hash):
        raise AuthenticationError("Incorrect email or password")
    
    # Check if account is active
    if not user.is_active:
        raise AuthenticationError("Account is inactive")
    
    # Update last_login timestamp (non-blocking - don't fail auth if this fails)
    # This can fail under high concurrency, especially with SQLite which only allows one writer.
    # Authentication should still succeed even if timestamp update fails.
    # We use a separate try-except to isolate the update from the main auth flow.
    last_login_time = datetime.now(timezone.utc)
    try:
        user.last_login = last_login_time
        session.add(user)
        await session.commit()
    except Exception as e:
        # Log the error but don't fail authentication
        # The last_login update is not critical for authentication to succeed
        logger.warning(f"Failed to update last_login for user {user.email}: {e}")
        try:
            # Rollback the failed transaction
            await session.rollback()
            # Expire the user object to detach it from the failed transaction
            # This prevents the session from being in a bad state
            # Note: We don't refresh here as that would try to use the session again
            # and could trigger PendingRollbackError. FastAPI will clean up the session.
            session.expire(user)
        except Exception as cleanup_error:
            # If cleanup fails, log it but continue - authentication should still work
            # The session will be cleaned up by FastAPI's dependency injection
            logger.debug(f"Session cleanup failed for user {user.email} (non-critical): {cleanup_error}")
    
    return user


async def authenticate_and_create_tokens(
    login_data: LoginRequest,
    session: AsyncSession
) -> tuple[str, str]:
    """
    Authenticate user and create JWT tokens.
    
    Args:
        login_data: Login credentials
        session: Database session
    
    Returns:
        Tuple of (access_token, refresh_token)
    
    Raises:
        AuthenticationError: If authentication fails
    """
    # Authenticate user
    user = await authenticate_user(login_data, session)
    
    # Fetch student_id if user is a student
    student_id = None
    if user.user_type == UserType.STUDENT:
        result = await session.exec(
            select(Student.id).where(Student.user_id == user.id)
        )
        student_id = result.first()
    
    # Create tokens
    access_token, refresh_token = create_tokens_for_user(user.id, student_id)
    
    return access_token, refresh_token


async def refresh_user_tokens(
    refresh_token: str,
    session: AsyncSession
) -> tuple[str, str]:
    """
    Validate refresh token and issue new access token.
    
    Args:
        refresh_token: JWT refresh token
        session: Database session
    
    Returns:
        Tuple of (new_access_token, same_refresh_token)
    
    Raises:
        AuthenticationError: If refresh token is invalid or user not found
    """
    # Verify refresh token
    payload = verify_token(refresh_token, expected_type="refresh")
    
    # Extract user ID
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
    
    # Fetch student_id if user is a student
    student_id = None
    if user.user_type == UserType.STUDENT:
        result = await session.exec(
            select(Student.id).where(Student.user_id == user.id)
        )
        student_id = result.first()
    
    # Create new access token (keep same refresh token)
    access_token, _ = create_tokens_for_user(user.id, student_id)
    
    return access_token, refresh_token






