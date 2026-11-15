"""
Authentication endpoints - REST API routes for user authentication.
Handles registration, login, token refresh, and user profile retrieval.
"""
from typing import Annotated
from fastapi import APIRouter, Depends, status
import redis.asyncio as redis
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.dependencies.core import get_session, get_redis
from app.schemas.auth import (
    RegisterRequest,
    RegisterAdminRequest,
    LoginRequest,
    RefreshRequest,
    TokenResponse,
    MessageResponse,
    VerifyEmailRequest,
    ForgotPasswordRequest,
    ResetPasswordRequest,
    ResendVerificationRequest,
)
from app.schemas.user import (
    UserResponse,
    StudentProfileResponse,
    MeResponse,
    UpdateProfileRequest,
)
from app.services.auth_service import register_student, register_admin
from app.services.user_service import get_me_data, update_user_profile
from app.api.dependencies.auth import get_current_user, require_admin, require_student
from app.models.user import User
from app.models.student import Student
from app.core.config import settings


router = APIRouter(prefix="/auth", tags=["Authentication"])


@router.get(
    "/me",
    response_model=MeResponse,
    summary="Get current user profile with role context"
)
async def get_me(
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)]
) -> MeResponse:
    """
    Get the authenticated user's profile with all context needed for Flutter UI.
    
    Returns:
    - Basic user info (id, email, name, user_type, is_active, timestamps)
    - Student profile if STUDENT (student_id, department, year)
    - List of organization roles if student has any (org_id, org_name, role)
    
    Flutter UI Logic:
    - user_type == "ADMIN" → Show Admin Dashboard
    - user_type == "STUDENT" with organization_roles containing "PRESIDENT" → Show President View
    - user_type == "STUDENT" without PRESIDENT role → Show Student Dashboard
    """
    return await get_me_data(current_user, session)


@router.patch(
    "/me",
    response_model=MeResponse,
    summary="Update current user profile"
)
async def update_me(
    request: UpdateProfileRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)]
) -> MeResponse:
    """
    Update the authenticated user's profile.

    Supports `name` (display name) and `phone` (used for SMS notifications).
    PATCH semantics: send only what you want to change; send `"phone": null`
    to clear a stored number.

    Returns the same payload as `GET /auth/me`, so clients can replace their
    cached profile with the response.
    """
    updated_user = await update_user_profile(
        current_user,
        session,
        new_name=request.name,
        new_phone=request.phone,
        phone_provided="phone" in request.model_fields_set,
    )
    return await get_me_data(updated_user, session)


@router.post(
    "/register",
    response_model=MessageResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Register a new student account",
)
async def register(
    registration_data: RegisterRequest,
    session: Annotated[AsyncSession, Depends(get_session)],
    redis_client: Annotated[redis.Redis, Depends(get_redis)],
) -> MessageResponse:
    """Register a new student user. A verification code will be sent to your email."""
    await register_student(registration_data, session, redis_client)
    if settings.SEND_VERIFICATION_EMAIL_ON_REGISTER:
        message = "Registration successful! Please check your email for your verification code."
    else:
        message = "Registration successful! Your account is currently unverified, but login is allowed temporarily."
    return MessageResponse(
        message=message
    )


@router.post(
    "/register/admin",
    response_model=MessageResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Register a new admin account (active administrators only)",
)
async def register_admin_user(
    registration_data: RegisterAdminRequest,
    current_admin: Annotated[User, Depends(require_admin)],
    session: Annotated[AsyncSession, Depends(get_session)]
) -> MessageResponse:
    """Provision an admin as an existing active admin; never public bootstrap."""
    await register_admin(registration_data, session)
    return MessageResponse(message="Admin registration successful! Please login.")


@router.post(
    "/login",
    response_model=TokenResponse,
    summary="Login with email and password",
    description="""
    Authenticate a user and receive JWT tokens.
    
    This endpoint:
    - Validates email and password
    - Checks if account is active
    - Updates last_login timestamp
    - Returns access token (15 min expiry) and refresh token (7 day expiry)
    
    Use the access token in the Authorization header: `Bearer <token>`
    """
)
async def login(
    login_data: LoginRequest,
    session: Annotated[AsyncSession, Depends(get_session)]
) -> TokenResponse:
    """Login and receive JWT tokens."""
    from app.services.auth_service import authenticate_and_create_tokens
    
    # Authenticate user and create tokens
    access_token, refresh_token = await authenticate_and_create_tokens(login_data, session)
    
    return TokenResponse(
        access_token=access_token,
        refresh_token=refresh_token,
        token_type="bearer"
    )


@router.post(
    "/refresh",
    response_model=TokenResponse,
    summary="Refresh access token",
    description="""
    Generate a new access token using a refresh token.
    
    This endpoint:
    - Validates the refresh token
    - Creates a new access token
    - Generates a new refresh token (token rotation for better security)
    - Invalidates the old refresh token so it cannot be reused
    """
)
async def refresh_token(
    refresh_request: RefreshRequest,
    session: Annotated[AsyncSession, Depends(get_session)],
    redis_client: Annotated[redis.Redis, Depends(get_redis)]
) -> TokenResponse:
    """Refresh access token using refresh token."""
    from app.services.auth_service import refresh_user_tokens
    
    # Validate refresh token and create new access token
    access_token, refresh_token = await refresh_user_tokens(
        refresh_request.refresh_token,
        session,
        redis_client
    )
    
    return TokenResponse(
        access_token=access_token,
        refresh_token=refresh_token,
        token_type="bearer"
    )


# --- Email Verification & Password Reset Endpoints ---


@router.post(
    "/verify-email",
    response_model=MessageResponse,
    summary="Verify email address with 6-digit code",
)
async def verify_email(
    request: VerifyEmailRequest,
    session: Annotated[AsyncSession, Depends(get_session)],
    redis_client: Annotated[redis.Redis, Depends(get_redis)],
) -> MessageResponse:
    """
    Verify a user's email using the 6-digit code from their inbox.
    
    The code is sent to the user's email during registration.
    Once verified, the user can log in.
    """
    from app.services.auth_service import verify_email as verify_email_service
    
    await verify_email_service(request.email, request.code, session, redis_client)
    return MessageResponse(message="Email verified successfully! You can now log in.")


@router.post(
    "/resend-verification",
    response_model=MessageResponse,
    summary="Resend verification code",
)
async def resend_verification(
    request: ResendVerificationRequest,
    session: Annotated[AsyncSession, Depends(get_session)],
    redis_client: Annotated[redis.Redis, Depends(get_redis)],
) -> MessageResponse:
    """
    Resend the email verification code.
    
    Use this if the original code was lost or expired.
    For security, this endpoint always returns success regardless of
    whether the email exists.
    """
    from app.services.auth_service import resend_verification_email
    
    await resend_verification_email(request.email, session, redis_client)
    return MessageResponse(
        message="If this email is registered and not yet verified, a new verification code has been sent."
    )


@router.post(
    "/forgot-password",
    response_model=MessageResponse,
    summary="Request password reset code",
)
async def forgot_password(
    request: ForgotPasswordRequest,
    session: Annotated[AsyncSession, Depends(get_session)],
    redis_client: Annotated[redis.Redis, Depends(get_redis)],
) -> MessageResponse:
    """
    Request a password reset code.
    
    Sends a 6-digit code to the user's email if the account exists.
    For security, this endpoint always returns the same response
    regardless of whether the email exists (prevents email enumeration).
    """
    from app.services.auth_service import request_password_reset
    
    await request_password_reset(request.email, session, redis_client)
    return MessageResponse(
        message="If this email is registered, a password reset code has been sent."
    )


@router.post(
    "/reset-password",
    response_model=MessageResponse,
    summary="Reset password with code",
)
async def reset_password(
    request: ResetPasswordRequest,
    session: Annotated[AsyncSession, Depends(get_session)],
    redis_client: Annotated[redis.Redis, Depends(get_redis)],
) -> MessageResponse:
    """
    Reset password using the 6-digit code from the reset email.
    
    The code is single-use — once the password is changed,
    the same code cannot be used again.
    """
    from app.services.auth_service import reset_password as reset_password_service
    
    await reset_password_service(request.email, request.code, request.new_password, session, redis_client)
    return MessageResponse(message="Password reset successfully! You can now log in with your new password.")


# @router.get(
#     "/me",
#     response_model=UserResponse,
#     summary="Get current user profile",
#     description="""
#     Retrieve the authenticated user's profile information.
    
#     This is a protected endpoint that requires a valid access token
#     in the Authorization header.
    
#     For students, the response includes the student profile with
#     department, year, and other student-specific information.
#     """
# )
# async def get_current_user_profile(
#     user_data: Annotated[
#         tuple[User, Student | None],
#         Depends(get_current_user_with_student_profile)
#     ]
# ) -> UserResponse:
#     """Get current authenticated user's profile."""
#     user, student_profile = user_data
    
#     # Build response
#     response = UserResponse.model_validate(user)
    
#     # Add student profile if exists
#     if student_profile:
#         response.student_profile = StudentProfileResponse.model_validate(student_profile)
    
#     return response
