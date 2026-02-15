"""
Authentication schemas for request/response validation.
These are the Pydantic models for the API layer (separate from database models).
"""
from pydantic import BaseModel, EmailStr, Field, field_validator
from app.models.enums import UserType, Department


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
    phone: str = Field(max_length=20, description="Phone number is required")
    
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
        """Ensure email is lowercase."""
        return v.lower()


class LoginRequest(BaseModel):
    """Request schema for user login."""
    
    email: EmailStr = Field(..., description="Email address")
    password: str = Field(..., description="Password")
    
    @field_validator('email')
    @classmethod
    def validate_email(cls, v: str) -> str:
        """Ensure email is lowercase."""
        return v.lower()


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
        """Ensure email is lowercase."""
        return v.lower()
