"""
Registration schemas - Request/Response schemas for activity registration.
Handles student registration, waitlist, and related operations.
"""
from datetime import datetime
from typing import Optional
from pydantic import BaseModel, Field

from app.models.enums import RegistrationStatus, WaitlistStatus, ActivityStatus


# =============================================================================
# RESPONSE SCHEMAS
# =============================================================================

class RegistrationResponse(BaseModel):
    """
    Response schema for a single registration.
    Returned when a student registers or views their registration.
    """
    id: int
    activity_id: int
    student_id: int
    status: RegistrationStatus
    registered_at: datetime
    withdrawn_at: Optional[datetime] = None
    cancelled_at: Optional[datetime] = None
    cancellation_reason: Optional[str] = None
    
    # Activity info (included for convenience)
    activity_title: Optional[str] = None
    activity_status: Optional[ActivityStatus] = None
    activity_start_date: Optional[datetime] = None
    activity_end_date: Optional[datetime] = None

    class Config:
        from_attributes = True


class WaitlistPositionResponse(BaseModel):
    """
    Response schema for a waitlist entry.
    Returned when a student is added to waitlist or views their position.
    """
    id: int
    activity_id: int
    student_id: int
    position: int
    status: WaitlistStatus
    joined_at: datetime
    promoted_at: Optional[datetime] = None
    
    # Activity info (included for convenience)
    activity_title: Optional[str] = None
    activity_status: Optional[ActivityStatus] = None

    class Config:
        from_attributes = True


class RegistrationResultResponse(BaseModel):
    """
    Response after attempting to register.
    Either registered successfully or added to waitlist.
    """
    success: bool
    message: str
    registration: Optional[RegistrationResponse] = None
    waitlist_entry: Optional[WaitlistPositionResponse] = None
    
    # True if registered, False if on waitlist
    is_registered: bool = Field(
        description="True if student got a spot, False if added to waitlist"
    )


class MyRegistrationsResponse(BaseModel):
    """
    Response for /me/registrations endpoint.
    Contains both confirmed registrations and waitlist entries.
    """
    registrations: list[RegistrationResponse] = Field(
        default_factory=list,
        description="Confirmed registrations (REGISTERED status)"
    )
    waitlist_entries: list[WaitlistPositionResponse] = Field(
        default_factory=list,
        description="Pending waitlist entries (WAITING status)"
    )
    
    # Summary counts
    total_registered: int = 0
    total_waitlisted: int = 0


class ActivityRegistrationInfo(BaseModel):
    """
    Registration info with student details for president/admin view.
    """
    id: int
    student_id: int
    student_name: str
    student_university_id: str| None  # University student ID But we dont have multi university system yet
    student_department: str
    status: RegistrationStatus
    registered_at: datetime
    withdrawn_at: Optional[datetime] = None
    cancelled_at: Optional[datetime] = None
    cancellation_reason: Optional[str] = None

    class Config:
        from_attributes = True


class ActivityWaitlistInfo(BaseModel):
    """
    Waitlist info with student details for president/admin view.
    """
    id: int
    student_id: int
    student_name: str
    student_university_id: str
    student_department: str
    position: int
    status: WaitlistStatus
    joined_at: datetime

    class Config:
        from_attributes = True


class ActivityRegistrationsResponse(BaseModel):
    """
    Response for GET /activities/{id}/registrations (president/admin view).
    Lists all registrations and waitlist entries for an activity.
    """
    activity_id: int
    activity_title: str
    max_participants: Optional[int] = None
    has_waitlist: bool
    waitlist_max: Optional[int] = None
    
    registrations: list[ActivityRegistrationInfo] = Field(default_factory=list)
    waitlist_entries: list[ActivityWaitlistInfo] = Field(default_factory=list)
    
    # Summary counts
    registered_count: int = 0
    withdrawn_count: int = 0
    cancelled_count: int = 0
    waitlist_count: int = 0
    available_spots: Optional[int] = None  # None if unlimited


class WithdrawResponse(BaseModel):
    """Response after successful withdrawal."""
    success: bool = True
    message: str = "Successfully withdrawn from activity"
    registration_id: int


class CancelRegistrationRequest(BaseModel):
    """Request body for president/admin to cancel a registration."""
    reason: str = Field(
        min_length=5,
        max_length=500,
        description="Reason for cancellation (required)"
    )


class CancelRegistrationResponse(BaseModel):
    """Response after president/admin cancels a registration."""
    success: bool = True
    message: str
    registration_id: int
    student_id: int
    cancelled_by: str
    reason: str
