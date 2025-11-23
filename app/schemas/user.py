"""
User schemas for response validation.
These represent how user data is returned to clients.
"""
from datetime import datetime
from pydantic import BaseModel, EmailStr, Field
from app.models.enums import UserType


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
