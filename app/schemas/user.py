"""
User schemas for response validation.
These represent how user data is returned to clients.
"""
import uuid
from datetime import datetime
from pydantic import BaseModel, EmailStr, Field
from app.models.enums import UserType, OrgRole


# =============================================================================
# /me Endpoint Schemas (Enhanced user profile for Flutter)
# =============================================================================

class MeStudentProfile(BaseModel):
    """Minimal student profile for /me endpoint (excludes phone for privacy)."""
    
    student_id: str = Field(..., description="University student ID")
    department: str = Field(..., description="Department name")
    year: int = Field(..., description="Current year")
    
    model_config = {
        "from_attributes": True,
        "json_schema_extra": {
            "example": {
                "student_id": "STU2024001",
                "department": "Computer Science",
                "year": 3
            }
        }
    }


class MeOrganizationRole(BaseModel):
    """Organization role info for /me endpoint."""
    
    org_id: int = Field(..., description="Organization ID")
    org_name: str = Field(..., description="Organization name")
    role: OrgRole = Field(..., description="Role type (PRESIDENT, VICE_PRESIDENT, MEMBER)")
    is_active: bool = Field(..., description="Whether role is currently active")
    
    model_config = {
        "from_attributes": True,
        "json_schema_extra": {
            "example": {
                "org_id": 5,
                "org_name": "Tech Club",
                "role": "PRESIDENT",
                "is_active": True
            }
        }
    }


class MeResponse(BaseModel):
    """
    Enhanced /me response with all user context for Flutter.
    
    This response allows Flutter to determine which UI to show:
    - user_type == "ADMIN" → Admin Dashboard
    - user_type == "STUDENT" + organization_roles contains PRESIDENT → President View
    - user_type == "STUDENT" without PRESIDENT role → Student Dashboard
    """
    
    # Basic user info
    id: str = Field(..., description="User UUID")
    email: EmailStr = Field(..., description="Email address")
    name: str = Field(..., description="Full name")
    user_type: UserType = Field(..., description="User type (ADMIN or STUDENT)")
    is_active: bool = Field(..., description="Account status")
    created_at: datetime = Field(..., description="Account creation timestamp")
    last_login: datetime | None = Field(None, description="Last login timestamp")
    avatar_url: str | None = Field(None, description="Public profile avatar URL")
    avatar_media_asset_id: uuid.UUID | None = Field(None, description="Media asset ID linked as avatar")
    
    # Student profile (only if user_type == STUDENT)
    student_profile: MeStudentProfile | None = Field(
        None, 
        description="Student profile (if user is STUDENT)"
    )
    
    # Organization roles (only if student has org memberships)
    organization_roles: list[MeOrganizationRole] = Field(
        default_factory=list,
        description="List of active organization roles (PRESIDENT, VICE_PRESIDENT, MEMBER)"
    )
    
    model_config = {
        "from_attributes": True,
        "json_schema_extra": {
            "example": {
                "id": "550e8400-e29b-41d4-a716-446655440000",
                "email": "president@university.edu",
                "name": "Jane Smith",
                "user_type": "STUDENT",
                "is_active": True,
                "created_at": "2024-01-15T10:00:00",
                "last_login": "2024-12-03T09:30:00",
                "avatar_url": "https://cdn.example.edu/users/123/avatar.jpg",
                "avatar_media_asset_id": "7be8f3ab-9b4c-40a2-b95a-497e983b8cd1",
                "student_profile": {
                    "student_id": "STU2024002",
                    "department": "Business",
                    "year": 4
                },
                "organization_roles": [
                    {
                        "org_id": 5,
                        "org_name": "Tech Club",
                        "role": "PRESIDENT",
                        "is_active": True
                    }
                ]
            }
        }
    }


# =============================================================================
# Other User Schemas
# =============================================================================

class StudentProfileResponse(BaseModel):
    """Student profile information."""
    
    id: str = Field(..., description="Student UUID")
    student_id: str = Field(..., description="University student ID")
    department: str = Field(..., description="Department name")
    year: int = Field(..., description="Current year")
    phone: str | None = Field(None, description="Phone number")
    created_at: datetime = Field(..., description="Profile creation timestamp")
    
    model_config = {
        "from_attributes": True,  # Enable ORM mode for SQLModel compatibility
        "json_schema_extra": {
            "example": {
                "id": "550e8400-e29b-41d4-a716-446655440000",
                "student_id": "STU2024001",
                "department": "Computer Science",
                "year": 3,
                "phone": "+1234567890",
                "created_at": "2024-01-15T10:30:00"
            }
        }
    }


class UserResponse(BaseModel):
    """User account information (returned after login or /me)."""
    
    id: str = Field(..., description="User UUID")
    email: EmailStr = Field(..., description="Email address")
    name: str = Field(..., description="Full name")
    user_type: UserType = Field(..., description="User role (ADMIN or STUDENT)")
    is_active: bool = Field(..., description="Account status")
    created_at: datetime = Field(..., description="Account creation timestamp")
    last_login: datetime | None = Field(None, description="Last login timestamp")
    avatar_url: str | None = Field(None, description="Public profile avatar URL")
    avatar_media_asset_id: uuid.UUID | None = Field(None, description="Media asset ID linked as avatar")
    
    # Include student profile if user is a student
    student_profile: StudentProfileResponse | None = Field(None, description="Student profile (if user is STUDENT)")
    
    model_config = {
        "from_attributes": True,  # Enable ORM mode for SQLModel compatibility
        "json_schema_extra": {
            "example": {
                "id": "550e8400-e29b-41d4-a716-446655440000",
                "email": "student@university.edu",
                "name": "John Doe",
                "user_type": "STUDENT",
                "is_active": True,
                "created_at": "2024-01-15T10:00:00",
                "last_login": "2024-01-20T14:30:00",
                "avatar_url": "https://cdn.example.edu/users/123/avatar.jpg",
                "avatar_media_asset_id": "7be8f3ab-9b4c-40a2-b95a-497e983b8cd1",
                "student_profile": {
                    "id": "660e8400-e29b-41d4-a716-446655440000",
                    "student_id": "STU2024001",
                    "department": "Computer Science",
                    "year": 3,
                    "phone": "+1234567890",
                    "created_at": "2024-01-15T10:30:00"
                }
            }
        }
    }


class UpdateMyAvatarRequest(BaseModel):
    """Request body for binding a READY media asset as current user's avatar."""

    media_asset_id: uuid.UUID = Field(..., description="Confirmed READY media asset ID")

    model_config = {
        "json_schema_extra": {
            "example": {
                "media_asset_id": "7be8f3ab-9b4c-40a2-b95a-497e983b8cd1"
            }
        }
    }
