"""
Volunteer schemas for volunteer assignment and shift management.

Used by:
- Presidents to assign/remove volunteers per session
- Volunteers to start/end shifts and view their scans
- Students to scan volunteer QR codes (handled in attendance schemas)
"""
from datetime import datetime
from typing import Optional
from pydantic import BaseModel, Field


# ==================== Request Schemas ====================

class AssignVolunteersRequest(BaseModel):
    """
    Request to assign volunteers to a session.
    
    President provides a list of student IDs to assign as volunteers.
    """
    student_ids: list[int] = Field(
        ...,
        min_length=1,
        max_length=50,
        description="List of student IDs to assign as volunteers"
    )

    model_config = {
        "json_schema_extra": {
            "example": {
                "student_ids": [101, 102, 103]
            }
        }
    }


# ==================== Response Schemas ====================

class VolunteerInfoResponse(BaseModel):
    """Basic information about a volunteer."""
    
    volunteer_id: int = Field(..., description="SessionVolunteer record ID")
    student_id: int = Field(..., description="Student ID")
    university_student_id: str = Field(..., description="University student ID (e.g., STU-2023-0042)")
    name: str = Field(..., description="Volunteer's name")
    
    model_config = {"from_attributes": True}


class AssignVolunteersResponse(BaseModel):
    """Response after assigning volunteers."""
    
    message: str = Field(..., description="Success message")
    session_id: int = Field(..., description="Session ID")
    volunteers: list[VolunteerInfoResponse] = Field(..., description="Assigned volunteers")


class VolunteerDetailResponse(BaseModel):
    """Detailed information about a volunteer including shift status."""
    
    volunteer_id: int = Field(..., description="SessionVolunteer record ID")
    student_id: int = Field(..., description="Student ID")
    university_student_id: str = Field(..., description="University student ID")
    name: str = Field(..., description="Volunteer's name")
    is_active: bool = Field(..., description="Whether volunteer is active")
    is_on_shift: bool = Field(..., description="Whether volunteer has started shift")
    shift_started_at: Optional[datetime] = Field(None, description="When shift started")
    total_scans: int = Field(0, description="Total scans performed")
    
    model_config = {"from_attributes": True}


class VolunteerListResponse(BaseModel):
    """List of volunteers for a session."""
    
    session_id: int = Field(..., description="Session ID")
    session_number: int = Field(..., description="Session number")
    activity_title: str = Field(..., description="Activity title")
    volunteers: list[VolunteerDetailResponse] = Field(..., description="List of volunteers")


class ActiveWindowInfo(BaseModel):
    """Information about an active window for volunteer verification."""
    
    id: int = Field(..., description="Window ID")
    window_number: int = Field(..., description="Window number within session")
    opens_at: datetime = Field(..., description="When window opens")
    closes_at: datetime = Field(..., description="When window closes")
    
    model_config = {"from_attributes": True}


class StartShiftResponse(BaseModel):
    """Response when volunteer starts their shift."""
    
    volunteer_id: int = Field(..., description="SessionVolunteer record ID")
    student_id: int = Field(..., description="Volunteer's student ID")
    secret_key: str = Field(..., description="64-char secret key for HMAC token generation")
    session_id: int = Field(..., description="Session ID")
    session_number: int = Field(..., description="Session number")
    activity_title: str = Field(..., description="Activity title")
    active_windows: list[ActiveWindowInfo] = Field(..., description="Windows available for verification")


class ShiftStatsInfo(BaseModel):
    """Statistics for a completed shift."""
    
    duration_minutes: int = Field(..., description="How long the shift lasted")
    total_scans: int = Field(..., description="Number of students verified")


class EndShiftResponse(BaseModel):
    """Response when volunteer ends their shift."""
    
    message: str = Field(..., description="Success message")
    stats: ShiftStatsInfo = Field(..., description="Shift statistics")


class VolunteerScanResponse(BaseModel):
    """A single scan performed by a volunteer."""
    
    student_name: str = Field(..., description="Name of scanned student")
    university_student_id: str = Field(..., description="University ID of scanned student")
    scanned_at: datetime = Field(..., description="When the scan occurred")
    window_number: int = Field(..., description="Which window was used")


class VolunteerScansListResponse(BaseModel):
    """List of scans performed by a volunteer."""
    
    scans: list[VolunteerScanResponse] = Field(..., description="List of scans")
    total_count: int = Field(..., description="Total number of scans")


class RemoveVolunteerResponse(BaseModel):
    """Response after removing a volunteer."""
    
    message: str = Field(..., description="Success message")


# ==================== Volunteer Stats (President Analytics) ====================

class VolunteerStatsResponse(BaseModel):
    """Statistics for a single volunteer in a session."""
    
    student_id: int = Field(..., description="Student ID")
    name: str = Field(..., description="Volunteer's name")
    scans_count: int = Field(..., description="Number of scans performed")
    first_scan_at: Optional[datetime] = Field(None, description="First scan timestamp")
    last_scan_at: Optional[datetime] = Field(None, description="Last scan timestamp")
    windows_worked: list[int] = Field(..., description="Window numbers worked")


class SessionVolunteerStatsResponse(BaseModel):
    """Volunteer statistics for a session."""
    
    session_id: int = Field(..., description="Session ID")
    session_number: int = Field(..., description="Session number")
    activity_title: str = Field(..., description="Activity title")
    total_volunteer_scans: int = Field(..., description="Total scans by all volunteers")
    volunteers: list[VolunteerStatsResponse] = Field(..., description="Per-volunteer stats")
