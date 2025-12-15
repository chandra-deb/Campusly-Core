"""
Authentication endpoints - REST API routes for user authentication.
Handles registration, login, token refresh, and user profile retrieval.
"""
from typing import Annotated
from fastapi import APIRouter, Depends, status
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.dependencies.core import get_session
from app.schemas.auth import (
    RegisterRequest,
    RegisterAdminRequest,
    LoginRequest,
    RefreshRequest,
    TokenResponse,
    MessageResponse
)
from app.schemas.user import UserResponse, StudentProfileResponse, MeResponse
from app.services.auth_service import register_student, register_admin
from app.services.user_service import get_me_data
from app.api.dependencies.auth import get_current_user, require_student
from app.models.user import User
from app.models.student import Student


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


@router.post(
    "/register",
    response_model=MessageResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Register a new student account",
)
async def register(
    registration_data: RegisterRequest,
    session: Annotated[AsyncSession, Depends(get_session)]
) -> MessageResponse:
    """Register a new student user."""
    await register_student(registration_data, session)
    return MessageResponse(message="Registration successful! Please login.")


@router.post(
    "/register/admin",
    response_model=MessageResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Register a new admin account",
)
async def register_admin_user(
    registration_data: RegisterAdminRequest,
    session: Annotated[AsyncSession, Depends(get_session)]
) -> MessageResponse:
    """Register a new admin user."""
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
    
    When the access token expires (after 15 minutes), use this endpoint
    to get a new access token without requiring the user to login again.
    
    The refresh token remains valid for 7 days.
    """
)
async def refresh_token(
    refresh_request: RefreshRequest,
    session: Annotated[AsyncSession, Depends(get_session)]
) -> TokenResponse:
    """Refresh access token using refresh token."""
    from app.services.auth_service import refresh_user_tokens
    
    # Validate refresh token and create new access token
    access_token, refresh_token = await refresh_user_tokens(
        refresh_request.refresh_token,
        session
    )
    
    return TokenResponse(
        access_token=access_token,
        refresh_token=refresh_token,
        token_type="bearer"
    )

    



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
