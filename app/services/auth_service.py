"""
Authentication service - Business logic for user authentication.
Handles registration, login, token creation, email verification, and password reset.
"""
import logging
from datetime import datetime, timezone
import uuid
import redis.asyncio as redis
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession
from app.models.user import User
from app.models.student import Student
from app.models.enums import UserType
from app.core.security import (
    hash_password,
    verify_password,
    create_tokens_for_user,
    verify_token,
    generate_verification_code,
)
from app.core.config import settings
from app.schemas.auth import LoginRequest, RegisterRequest, RegisterAdminRequest
from app.services.email_service import (
    send_verification_email,
    send_password_reset_email,
    send_email_background,
)
from app.exceptions import ConflictError, AuthenticationError, ValidationError, NotFoundError

logger = logging.getLogger(__name__)

# Redis key prefixes for verification codes
VERIFY_EMAIL_PREFIX = "cams:verify_email:"    # cams:verify_email:{user_id} → code
RESET_PASSWORD_PREFIX = "cams:reset_pwd:"     # cams:reset_pwd:{user_id} → code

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
        email_verified=True,
    )
    session.add(user)
    
    # Commit transaction
    await session.commit()
    await session.refresh(user)
    
    return user


async def _delete_unverified_user(session: AsyncSession, user: User) -> None:
    """
    Delete an unverified user and their associated Student record.
    
    This enables re-registration when a user created an account but never
    verified their email (e.g., verification code expired, email not received,
    user navigated away from verification screen).
    
    Safety: Only call this for users where email_verified is False.
    The DB-level CASCADE on students.user_id will clean up the Student row,
    but we delete it explicitly to keep the ORM session consistent.
    """
    assert not user.email_verified, "Cannot delete a verified user account"
    
    # Delete Student profile first (if exists) to avoid FK issues in ORM
    result = await session.exec(
        select(Student).where(Student.user_id == user.id)
    )
    student = result.first()
    if student:
        await session.delete(student)
    
    await session.delete(user)
    await session.flush()  # Flush deletes within the same transaction
    
    logger.info(f"Deleted unverified account for re-registration: {user.email}")


async def register_student(
    # TODO: make RegisterRequest align with User and Student models
    registration_data: RegisterRequest,
    session: AsyncSession,
    redis_client: redis.Redis,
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
        if existing_user.email_verified:
            raise ConflictError("Email already registered")
        # Unverified account — delete the stale rows so we can re-create cleanly.
        # This handles: verification code expired, email never arrived, user swiped
        # back from verification screen, etc.
        await _delete_unverified_user(session, existing_user)
    
    # Check if student_id already exists
    result = await session.exec(
        select(Student).where(Student.student_id == registration_data.student_id)
    )
    existing_student = result.first()
    if existing_student:
        # Load the owning user to check verification status
        result = await session.exec(
            select(User).where(User.id == existing_student.user_id)
        )
        owner = result.first()
        if owner and owner.email_verified:
            raise ConflictError("Student ID already registered")
        # Unverified owner — delete the stale rows
        if owner:
            await _delete_unverified_user(session, owner)
    
    # Create User record
    user_id = str(uuid.uuid4())
    user = User(
        id=user_id,
        email=registration_data.email,
        password_hash=hash_password(registration_data.password),
        name=registration_data.name,
        user_type=UserType.STUDENT,
        email_verified=False,  # Must verify email before login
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
    
    # Optionally send verification code/email during registration.
    # When disabled, account remains unverified but login can still work
    # if REQUIRE_EMAIL_VERIFICATION_FOR_LOGIN is False.
    if settings.SEND_VERIFICATION_EMAIL_ON_REGISTER:
        code = generate_verification_code()
        await redis_client.setex(
            f"{VERIFY_EMAIL_PREFIX}{user.id}",
            settings.EMAIL_VERIFICATION_EXPIRE_MINUTES * 60,  # TTL in seconds
            code,
        )
        send_email_background(send_verification_email(user.email, code))
    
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
    
    # Optionally enforce email verification at login.
    # Keep user.email_verified status unchanged even when enforcement is off.
    if settings.REQUIRE_EMAIL_VERIFICATION_FOR_LOGIN and not user.email_verified:
        raise AuthenticationError(
            "Email not verified. Please check your inbox and verify your email before logging in."
        )
    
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
    student_email = user.email
    if user.user_type == UserType.STUDENT:
        result = await session.exec(
            select(Student.id).where(Student.user_id == user.id)
        )
        student_id = result.first()
    
    # Create tokens
    access_token, refresh_token = create_tokens_for_user(
        user.id, student_id, student_email, user.password_hash
    )
    
    return access_token, refresh_token


async def refresh_user_tokens(
    refresh_token: str,
    session: AsyncSession,
    redis_client: redis.Redis
) -> tuple[str, str]:
    """
    Validate refresh token and issue new access token.
    
    Args:
        refresh_token: JWT refresh token
        session: Database session
        redis_client: Redis client for token blacklisting
    
    Returns:
        Tuple of (new_access_token, new_refresh_token)
    
    Raises:
        AuthenticationError: If refresh token is invalid or user not found
    """
    # Verify refresh token
    payload = verify_token(refresh_token, expected_type="refresh")
    
    import hashlib
    import time
    
    # Check if the token has been blacklisted (revoked)
    token_hash = hashlib.sha256(refresh_token.encode()).hexdigest()
    blacklist_key = f"cams:blacklist:refresh:{token_hash}"
    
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

    from app.core.security import password_version
    import hmac
    version = payload.get("password_version")
    if not isinstance(version, str) or not hmac.compare_digest(version, password_version(user.password_hash)):
        raise AuthenticationError("Refresh token is no longer valid; please log in again")
    
    # Fetch student_id if user is a student
    student_id = None
    student_email = user.email
    if user.user_type == UserType.STUDENT:
        result = await session.exec(
            select(Student.id).where(Student.user_id == user.id)
        )
        student_id = result.first()
    
    # Atomically consume the old token before returning a replacement.
    exp_timestamp = payload.get("exp")
    ttl = int(exp_timestamp) - int(time.time()) if exp_timestamp else 0
    if ttl <= 0 or not await redis_client.set(blacklist_key, "1", ex=ttl, nx=True):
        raise AuthenticationError("Refresh token has been revoked or already used")

    # Create new access token and new refresh token (token rotation)
    access_token, new_refresh_token = create_tokens_for_user(
        user.id, student_id, student_email, user.password_hash
    )
    
    return access_token, new_refresh_token


# --- Email Verification ---


async def verify_email(
    email: str,
    code: str, 
    session: AsyncSession,
    redis_client: redis.Redis,
) -> None:
    """
    Verify a user's email using the 6-digit code sent to their inbox.
    
    Flow:
        1. Find user by email
        2. Check Redis for stored code matching this user
        3. Compare codes
        4. Set email_verified = True
        5. Delete the code from Redis
    
    Args:
        email: The user's email address
        code: The 6-digit verification code entered by the user
        session: Database session
        redis_client: Redis client
    
    Raises:
        AuthenticationError: If code is invalid or expired
        NotFoundError: If user doesn't exist
        ValidationError: If email is already verified
    """
    # Find the user by email
    result = await session.exec(select(User).where(User.email == email))
    user = result.first()
    if not user:
        raise NotFoundError("No account found with this email")
    
    # Check if already verified
    if user.email_verified:
        raise ValidationError("Email is already verified. You can log in.")
    
    # Get the stored code from Redis
    redis_key = f"{VERIFY_EMAIL_PREFIX}{user.id}"
    stored_code = await redis_client.get(redis_key)
    
    if not stored_code:
        raise AuthenticationError("Verification code has expired. Please request a new one.")
    
    if stored_code != code:
        raise AuthenticationError("Invalid verification code")
    
    # Code matches — mark email as verified
    user.email_verified = True
    session.add(user)
    await session.commit()
    
    # Delete the code from Redis (one-time use)
    await redis_client.delete(redis_key)
    
    logger.info(f"Email verified for user {user.email}")


async def resend_verification_email(
    email: str,
    session: AsyncSession,
    redis_client: redis.Redis,
) -> None:
    """
    Resend the verification code to a user who hasn't verified yet.
    
    Generates a new 6-digit code, stores in Redis, and sends via email.
    Security: Always returns successfully to prevent email enumeration.
    
    Args:
        email: The email address to resend verification to
        session: Database session
        redis_client: Redis client
    """
    result = await session.exec(select(User).where(User.email == email))
    user = result.first()
    
    # Silently do nothing if user doesn't exist or is already verified
    if not user or user.email_verified:
        logger.info(f"Resend verification for {email} — no action (not found or already verified)")
        return
    
    # Generate new code and store in Redis (overwrites any existing code)
    code = generate_verification_code()
    await redis_client.setex(
        f"{VERIFY_EMAIL_PREFIX}{user.id}",
        settings.EMAIL_VERIFICATION_EXPIRE_MINUTES * 60,
        code,
    )
    send_email_background(send_verification_email(user.email, code))
    
    logger.info(f"Verification code resent to {user.email}")


# --- Password Reset ---


async def request_password_reset(
    email: str,
    session: AsyncSession,
    redis_client: redis.Redis,
) -> None:
    """
    Request a password reset code for the given email.
    
    Generates a 6-digit code, stores in Redis (1hr TTL), sends via email.
    Security: Always returns successfully to prevent email enumeration.
    
    Args:
        email: The email address requesting password reset
        session: Database session
        redis_client: Redis client
    """
    result = await session.exec(select(User).where(User.email == email))
    user = result.first()
    
    # Silently do nothing if user doesn't exist or is inactive.
    # Only require verified email when verification enforcement is enabled.
    if (
        not user
        or not user.is_active
        or (settings.REQUIRE_EMAIL_VERIFICATION_FOR_LOGIN and not user.email_verified)
    ):
        logger.info(f"Password reset requested for {email} — no action taken")
        return
    
    # Generate code and store in Redis as "code:hash_fragment"
    # The hash fragment (first 8 chars of password hash) is used for defense-in-depth:
    # if the password is changed by another mechanism (admin reset, future change-password
    # feature) while this code is still alive in Redis, the hash fragment won't match
    # and the code becomes invalid — even though it's still in Redis.
    code = generate_verification_code()
    compound_value = f"{code}:{user.password_hash[:8]}"
    await redis_client.setex(
        f"{RESET_PASSWORD_PREFIX}{user.id}",
        settings.PASSWORD_RESET_EXPIRE_HOURS * 3600,
        compound_value,
    )
    send_email_background(send_password_reset_email(user.email, code))
    
    logger.info(f"Password reset code sent to {user.email}")


async def reset_password(
    email: str,
    code: str,
    new_password: str,
    session: AsyncSession,
    redis_client: redis.Redis,
) -> None:
    """
    Reset a user's password using a valid 6-digit code.
    
    Flow:
        1. Find user by email
        2. Check Redis for stored compound value (code:hash_fragment)
        3. Compare codes
        4. Verify password hash fragment (defense-in-depth)
        5. Update password hash
        6. Delete the code from Redis (one-time use)
    
    Args:
        email: The user's email address
        code: The 6-digit reset code from the email
        new_password: The new password (already validated by schema)
        session: Database session
        redis_client: Redis client
    
    Raises:
        AuthenticationError: If code is invalid, expired, or password was changed since code was issued
        NotFoundError: If user doesn't exist
    """
    # Find the user
    result = await session.exec(select(User).where(User.email == email))
    user = result.first()
    if not user:
        raise NotFoundError("No account found with this email")
    
    # Get the stored compound value from Redis (format: "code:hash_fragment")
    redis_key = f"{RESET_PASSWORD_PREFIX}{user.id}"
    stored_value = await redis_client.get(redis_key)
    
    if not stored_value:
        raise AuthenticationError("Reset code has expired. Please request a new one.")
    
    # Parse compound value
    try:
        stored_code, stored_hash_fragment = stored_value.rsplit(":", 1)
    except ValueError:
        # Corrupted value — treat as expired
        await redis_client.delete(redis_key)
        raise AuthenticationError("Reset code has expired. Please request a new one.")
    
    if stored_code != code:
        raise AuthenticationError("Invalid reset code")
    
    # Defense-in-depth: verify password hasn't been changed since the code was issued.
    # If the password was changed by another mechanism (admin reset, etc.),
    # the hash fragment won't match and we reject the code.
    if user.password_hash[:8] != stored_hash_fragment:
        await redis_client.delete(redis_key)  # Clean up the now-invalid code
        raise AuthenticationError(
            "This reset code is no longer valid because your password was recently changed"
        )
    
    # Code matches and hash is valid — update password
    user.password_hash = hash_password(new_password)
    session.add(user)
    await session.commit()
    
    # Delete the code from Redis (one-time use)
    await redis_client.delete(redis_key)
    
    logger.info(f"Password reset successfully for user {user.email}")

