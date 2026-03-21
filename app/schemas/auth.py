"""
Authentication schemas for request/response validation.
These are the Pydantic models for the API layer (separate from database models).
"""
from pydantic import BaseModel, EmailStr, Field, field_validator
from app.models.enums import UserType, Department
from app.core.config import settings


def normalize_and_validate_university_email(value: str) -> str:
    """Normalize email and enforce configured university domain."""
    normalized_email = value.strip().lower()
    expected_domain = settings.UNIVERSITY_EMAIL_DOMAIN.lower()

    email_parts = normalized_email.rsplit("@", 1)
    if len(email_parts) != 2 or email_parts[1] != expected_domain:
        raise ValueError(f"Only @{expected_domain} email addresses are allowed")

    return normalized_email


class RegisterRequest(BaseModel):
    """Request schema for student registration."""
    
    # User info
    email: EmailStr = Field(..., description="University email address")
    password: str = Field(..., min_length=8, max_length=72, description="Password (8-72 characters)")
    name: str = Field(..., min_length=2, max_length=100, description="Full name (max 100 characters)")
    
    # Student info
    student_id: str = Field(..., min_length=5, max_length=50, description="University student ID")
    department: Department = Field(..., description="Department (must be a valid Department enum value)")
    year: int = Field(..., ge=1, le=10, description="Current year (1-10)")
    phone: str | None = Field(None, max_length=20, description="Phone number (optional)")
    
    @field_validator('password')
    @classmethod
    def validate_password(cls, v: str) -> str:
        """Validate password strength and bcrypt compatibility."""
        # Check character length
        if len(v) < 8:
            raise ValueError("Password must be at least 8 characters long")
        
        # Check byte length (bcrypt has 72-byte limit)
        password_bytes = v.encode('utf-8')
        if len(password_bytes) > 72:
            raise ValueError("Password is too long (max 72 bytes in UTF-8)")
        
        # Check password strength
        if not any(char.isdigit() for char in v):
            raise ValueError("Password must contain at least one digit")
        if not any(char.isalpha() for char in v):
            raise ValueError("Password must contain at least one letter")
        
        return v
    
    @field_validator('email')
    @classmethod
    def validate_email(cls, v: str) -> str:
        """Ensure email is lowercase and university-scoped."""
        return normalize_and_validate_university_email(v)


class LoginRequest(BaseModel):
    """Request schema for user login."""
    
    email: EmailStr = Field(..., description="Email address")
    password: str = Field(..., description="Password")
    
    @field_validator('email')
    @classmethod
    def validate_email(cls, v: str) -> str:
        """Ensure email is lowercase and university-scoped."""
        return normalize_and_validate_university_email(v)


class RefreshRequest(BaseModel):
    """Request schema for refreshing access token."""
    
    refresh_token: str = Field(..., description="Refresh token")


class TokenResponse(BaseModel):
    """Response schema for login/refresh endpoints."""
    
    access_token: str = Field(..., description="JWT access token (15 min expiry)")
    refresh_token: str = Field(..., description="JWT refresh token (7 day expiry)")
    token_type: str = Field(default="bearer", description="Token type")
    
    model_config = {
        "json_schema_extra": {
            "example": {
                "access_token": "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9...",
                "refresh_token": "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9...",
                "token_type": "bearer"
            }
        }
    }


class MessageResponse(BaseModel):
    """Generic message response."""
    
    message: str = Field(..., description="Response message")
    
    model_config = {
        "json_schema_extra": {
            "example": {
                "message": "Registration successful! Please login."
            }
        }
    }


# --- Email Verification & Password Reset Schemas ---


class VerifyEmailRequest(BaseModel):
    """Request schema for email verification with 6-digit code."""
    email: EmailStr = Field(..., description="Email address that was registered")
    code: str = Field(..., min_length=6, max_length=6, description="6-digit verification code from email")
    
    @field_validator('email')
    @classmethod
    def validate_email(cls, v: str) -> str:
        return normalize_and_validate_university_email(v)
    
    @field_validator('code')
    @classmethod
    def validate_code(cls, v: str) -> str:
        if not v.isdigit():
            raise ValueError("Code must contain only digits")
        return v


class ForgotPasswordRequest(BaseModel):
    """Request schema for forgot password (step 1: request reset code)."""
    email: EmailStr = Field(..., description="Email address of the account")
    
    @field_validator('email')
    @classmethod
    def validate_email(cls, v: str) -> str:
        return normalize_and_validate_university_email(v)


class ResetPasswordRequest(BaseModel):
    """Request schema for password reset (step 2: set new password with code)."""
    email: EmailStr = Field(..., description="Email address of the account")
    code: str = Field(..., min_length=6, max_length=6, description="6-digit reset code from email")
    new_password: str = Field(..., min_length=8, max_length=72, description="New password (8-72 characters)")
    
    @field_validator('email')
    @classmethod
    def validate_email(cls, v: str) -> str:
        return normalize_and_validate_university_email(v)
    
    @field_validator('code')
    @classmethod
    def validate_code(cls, v: str) -> str:
        if not v.isdigit():
            raise ValueError("Code must contain only digits")
        return v
    
    @field_validator('new_password')
    @classmethod
    def validate_password(cls, v: str) -> str:
        if len(v) < 8:
            raise ValueError("Password must be at least 8 characters long")
        if len(v.encode('utf-8')) > 72:
            raise ValueError("Password is too long (max 72 bytes in UTF-8)")
        if not any(char.isdigit() for char in v):
            raise ValueError("Password must contain at least one digit")
        if not any(char.isalpha() for char in v):
            raise ValueError("Password must contain at least one letter")
        return v


class ResendVerificationRequest(BaseModel):
    """Request schema for resending verification email."""
    email: EmailStr = Field(..., description="Email address to resend verification to")
    
    @field_validator('email')
    @classmethod
    def validate_email(cls, v: str) -> str:
        return normalize_and_validate_university_email(v)


class RegisterAdminRequest(BaseModel):
    """Request schema for admin registration."""
    
    # User info
    email: EmailStr = Field(..., description="Admin email address")
    password: str = Field(..., min_length=8, max_length=72, description="Password (8-72 characters)")
    name: str = Field(..., min_length=2, max_length=255, description="Full name")
    
    @field_validator('password')
    @classmethod
    def validate_password(cls, v: str) -> str:
        """Validate password strength and bcrypt compatibility."""
        if len(v) < 8:
            raise ValueError("Password must be at least 8 characters long")
        if not any(char.isdigit() for char in v):
            raise ValueError("Password must contain at least one digit")
        if not any(char.isalpha() for char in v):
            raise ValueError("Password must contain at least one letter")
        # Bcrypt has a 72-byte limit
        if len(v.encode('utf-8')) > 72:
            raise ValueError("Password is too long (max 72 bytes)")
        return v
    
    @field_validator('email')
    @classmethod
    def validate_email(cls, v: str) -> str:
        """Ensure email is lowercase and university-scoped."""
        return normalize_and_validate_university_email(v)
