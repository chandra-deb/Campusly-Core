"""
User schemas for response validation.
These represent how user data is returned to clients.
"""
import re
from datetime import datetime
from pydantic import BaseModel, EmailStr, Field, field_validator, model_validator
from app.models.enums import UserType, OrgRole, AcademicLevel
from app.core.config import settings

_PHONE_DIGITS = 13  # + country code, e.g. +8615301593392 (14 chars total)


# =============================================================================
# /me Endpoint Schemas (Enhanced user profile for Flutter)
# =============================================================================

class MeStudentProfile(BaseModel):
    """Student profile for the /me endpoint."""

    student_id: str = Field(..., description="University student ID")
    academic_level: AcademicLevel | None = None
    department: str = Field(..., description="Department name")
    year: int = Field(..., description="Current year")
    phone: str | None = Field(
        None,
        description="Phone number used for SMS notifications (null if not set)",
    )

    model_config = {
        "from_attributes": True,
        "json_schema_extra": {
            "example": {
                "student_id": "STU2024001",
                "department": "Computer Science",
                "year": 3,
                "phone": "+8613812345678",
            }
        }
    }


class MeOrganizationRole(BaseModel):
    """Organization role info for /me endpoint."""
    
    org_id: int = Field(..., description="Organization ID")
    org_name: str = Field(..., description="Organization name")
    role: OrgRole = Field(..., description="Role type (PRESIDENT, MEMBER)")
    is_active: bool = Field(..., description="Whether role is currently active")
    is_acting: bool = Field(
        False,
        description="True when this PRESIDENT role is a temporary acting delegation",
    )
    display_title: str | None = Field(
        default=None,
        description="Optional cosmetic title within the organization",
    )
    powers: list[str] = Field(
        default_factory=list,
        description="Alphabetically sorted effective powers held in this organization",
    )
    can_manage_members: bool = Field(
        default=False,
        description="True only for the real (non-acting) president of this organization",
    )
    
    model_config = {
        "from_attributes": True,
        "json_schema_extra": {
            "example": {
                "org_id": 5,
                "org_name": "Tech Club",
                "role": "PRESIDENT",
                "is_active": True,
                "is_acting": False,
                "display_title": None,
                "powers": [
                    "activity.create",
                    "activity.edit",
                    "activity.publish",
                    "activity.read_internal",
                    "attendance.manage",
                    "attendance.read_stats",
                    "group_assistant.manage",
                    "personal_assistant.use",
                    "registration.read",
                    "registration.review",
                    "volunteer.manage",
                ],
                "can_manage_members": True,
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
    email_verified: bool = Field(
        ...,
        description="Whether the user's email address has been verified"
    )
    created_at: datetime = Field(..., description="Account creation timestamp")
    last_login: datetime | None = Field(None, description="Last login timestamp")
    
    # Student profile (only if user_type == STUDENT)
    student_profile: MeStudentProfile | None = Field(
        None, 
        description="Student profile (if user is STUDENT)"
    )
    
    # Organization roles (only if student has org memberships)
    organization_roles: list[MeOrganizationRole] = Field(
        default_factory=list,
        description=(
            "List of active organization roles (PRESIDENT, MEMBER); "
            "acting presidents appear as PRESIDENT with is_acting=true"
        )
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
                        "is_active": True,
                        "is_acting": False
                    }
                ]
            }
        }
    }


class UpdateProfileRequest(BaseModel):
    """Payload for updating the authenticated user's profile. PATCH semantics."""

    name: str | None = Field(
        None,
        min_length=2,
        max_length=100,
        description="New display name (2-100 characters). Omit to leave unchanged.",
    )
    phone: str | None = Field(
        None,
        max_length=20,
        description=(
            "Phone number for SMS notifications. Must be 14 characters with "
            "country code, e.g. '+8615301593392'. Send null to clear. Omit to "
            "leave unchanged."
        ),
    )

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = " ".join(value.split())
        if len(normalized) < 2:
            raise ValueError("Name must be at least 2 characters long")
        return normalized

    @field_validator("phone")
    @classmethod
    def normalize_phone(cls, value: str | None) -> str | None:
        if value is None:
            return None

        trimmed = value.strip()
        if not trimmed:
            return None

        digits = re.sub(r"\D", "", trimmed)
        country = re.sub(r"\D", "", settings.SMS_DEFAULT_COUNTRY_CODE)

        # Accept a local number without the country code and add it.
        if (
            len(digits) == _PHONE_DIGITS - len(country)
            and not digits.startswith(country)
        ):
            digits = country + digits

        if len(digits) != _PHONE_DIGITS:
            raise ValueError(
                f"Phone number must be {_PHONE_DIGITS} digits including the "
                f"country code, e.g. +8615301593392"
            )

        return f"+{digits}"

    @model_validator(mode="after")
    def require_at_least_one_field(self) -> "UpdateProfileRequest":
        if not self.model_fields_set:
            raise ValueError("Provide at least one field to update: name or phone")
        return self

    model_config = {
        "json_schema_extra": {
            "example": {
                "name": "Chandra Deb",
                "phone": "+8615301593392",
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
    academic_level: AcademicLevel | None = None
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
