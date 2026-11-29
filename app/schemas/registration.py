"""
Registration schemas - Request/Response schemas for activity registration.
Handles student registration, waitlist, and related operations.
"""
from datetime import datetime
from typing import Optional
from pydantic import BaseModel, Field

from app.models.enums import ActivityEntryMode, RegistrationSource, RegistrationStatus, WaitlistStatus, ActivityStatus, AcademicLevel


# =============================================================================
# REQUEST SCHEMAS
# =============================================================================

class RegistrationApplicationRequest(BaseModel):
    """Request schema for submitting a questionnaire application."""
    questionnaire_answers: dict = Field(
        ...,
        description="The student's answers to the activity's questionnaire schema"
    )

class QuestionnaireAnswersResponse(BaseModel):
    """Response schema for retrieving questionnaire answers."""
    questionnaire_answers: Optional[dict] = Field(
        None,
        description="The student's answers to the activity's questionnaire schema"
    )

class ApplicationReviewRequest(BaseModel):
    """Request schema for a president to approve or reject an application."""
    is_approved: bool = Field(..., description="True to approve, False to reject")
    review_note: Optional[str] = Field(None, max_length=1000)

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
    source: RegistrationSource = RegistrationSource.REGISTRATION
    registered_at: datetime
    withdrawn_at: Optional[datetime] = None
    cancelled_at: Optional[datetime] = None
    cancellation_reason: Optional[str] = None
    
    ticket_number: Optional[int] = None
    final_position_at: Optional[datetime] = None
    allocation_finalized: bool = False
    priority_finalized_at: Optional[datetime] = None

    # Questionnaire Application
    questionnaire_answers: Optional[dict] = None
    review_note: Optional[str] = None
    
    # Member invite tracking
    used_member_invite: bool = Field(
        default=False,
        description="Whether registration used org member invite link for priority"
    )
    
    # Activity info (included for convenience)
    activity_title: Optional[str] = None
    activity_status: Optional[ActivityStatus] = None
    activity_start_date: Optional[datetime] = None
    activity_end_date: Optional[datetime] = None

    model_config = {"from_attributes": True}


class RegistrationWaitlistResponse(BaseModel):
    """
    Response schema for a waitlist entry (from review_application).
    Returned when a pending application is approved but activity is at capacity.
    """
    id: int
    activity_id: int
    student_id: int
    status: WaitlistStatus
    joined_at: datetime
    promoted_at: Optional[datetime] = None
    questionnaire_answers: Optional[dict] = None

    model_config = {"from_attributes": True}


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

    model_config = {"from_attributes": True}
        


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


class RegistrationAtomicResponse(BaseModel):
    """
    Response schema for atomic registration results.
    Returned immediately after the Lua script executes.
    
    For priority activities, status may be 'PENDING_PRIORITY' indicating
    allocation is scheduled for registration close + 60 seconds.
    """
    status: str = Field(
        description="REGISTERED, WAITLIST, or PENDING_PRIORITY (for priority activities)"
    )
    ticket_number: int
    waitlist_position: Optional[int] = Field(
        None, 
        description="Initial waitlist position (only if status is WAITLIST)"
    )
    registered_at: datetime
    activity_id: int
    student_id: int
    message: str
    
    # Priority activity fields
    is_priority_activity: bool = Field(
        default=False,
        description="True if this activity uses major or academic-level prioritization"
    )
    is_student_priority: bool = Field(
        default=False,
        description="True if student's department is prioritized"
    )
    final_position_at: Optional[datetime] = Field(
        default=None,
        description="Scheduled allocation time (registration_close + 60 seconds)"
    )
    
    allocation_finalized: bool = False
    priority_finalized_at: Optional[datetime] = None
    is_student_level_priority: bool = False

    # Member invite fields
    used_member_invite: bool = Field(
        default=False,
        description="True if registration used org member invite link for priority"
    )


class RegistrationQueuedResponse(BaseModel):
    """
    Response when registration is queued via Redis Stream.
    Student must poll for final status.
    """
    success: bool = True
    message: str = "Registration request queued. Please wait while we process your spot."
    request_id: str
    status: str = "PENDING"


class MyRegistrationsResponse(BaseModel):
    team_registrations: list[dict] = Field(default_factory=list)
    """
    Response for /me/registrations endpoint.
    Contains both confirmed registrations and waitlist entries.
    """
    registrations: list[RegistrationResponse] = Field(
        default_factory=list,
        description="Registrations and priority applications/outcomes; inspect each status"
    )
    waitlist_entries: list[WaitlistPositionResponse] = Field(
        default_factory=list,
        description="Pending waitlist entries (WAITING status)"
    )
    
    # Summary counts
    total_registered: int = 0
    total_waitlisted: int = 0
    total_pending_priority: int = 0


class ActivityRegistrationInfo(BaseModel):
    """
    Registration info with student details for president/admin view.
    """
    id: int
    student_id: int
    student_name: str
    student_university_id: str| None  # University student ID But we dont have multi university system yet
    student_department: str
    student_academic_level: Optional[AcademicLevel] = None
    status: RegistrationStatus
    source: RegistrationSource = RegistrationSource.REGISTRATION
    registered_at: datetime
    withdrawn_at: Optional[datetime] = None
    cancelled_at: Optional[datetime] = None
    cancellation_reason: Optional[str] = None
    questionnaire_answers: Optional[dict] = None
    
    # Member invite tracking (for president analytics)
    used_member_invite: bool = Field(
        default=False,
        description="Whether registration used org member invite link"
    )

    model_config = {"from_attributes": True}
        


class ActivityWaitlistInfo(BaseModel):
    """
    Waitlist info with student details for president/admin view.
    """
    id: int
    student_id: int
    student_name: str
    student_university_id: str
    student_department: str
    student_academic_level: Optional[AcademicLevel] = None
    position: int
    status: WaitlistStatus
    joined_at: datetime
    questionnaire_answers: Optional[dict] = None

    model_config = {"from_attributes": True}
        


class ActivityRegistrationsResponse(BaseModel):
    registration_mode: str = "INDIVIDUAL"
    entry_mode: ActivityEntryMode = ActivityEntryMode.REGISTERED
    """
    Response for GET /activities/{id}/registrations (president/admin view).
    Lists all registrations and waitlist entries for an activity.
    """
    activity_id: int
    activity_title: str
    max_participants: Optional[int] = None
    has_waitlist: bool
    waitlist_max: Optional[int] = None
    questionnaire_schema: Optional[dict] = None
    
    registrations: list[ActivityRegistrationInfo] = Field(default_factory=list)
    waitlist_entries: list[ActivityWaitlistInfo] = Field(default_factory=list)
    
    # Summary counts
    pending_priority_count: int = 0
    allocation_finalized: bool = False
    priority_finalized_at: Optional[datetime] = None
    final_position_at: Optional[datetime] = None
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


class LeaveWaitlistResponse(BaseModel):
    """Response after successfully leaving the waitlist."""
    success: bool = True
    message: str = "Successfully left the waitlist"
    waitlist_entry_id: int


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


# =============================================================================
# PUBLIC/STUDENT-FACING PARTICIPANT SCHEMAS
# =============================================================================


class PublicParticipantInfo(BaseModel):
    """
    Public info about a participant (minimal, privacy-conscious).
    
    Does NOT include:
    - student_university_id (sensitive)
    - phone/email (sensitive)
    """
    student_name: str = Field(..., description="Participant's name")
    student_department: Optional[str] = Field(None, description="Department (optional)")
    student_academic_level: Optional[AcademicLevel] = None
    registered_at: datetime = Field(..., description="High-precision registration time (for transparency)")

    model_config = {"from_attributes": True}
        


class PublicWaitlistEntry(BaseModel):
    """
    Public info about a waitlist entry (for transparency during testing).
    
    Shows position so students can see the queue order.
    """
    position: int = Field(..., description="Position in waitlist (1 = first)")
    student_name: str = Field(..., description="Student's name")
    student_department: Optional[str] = Field(None, description="Department (optional)")
    student_academic_level: Optional[AcademicLevel] = None
    joined_at: datetime = Field(..., description="High-precision join time (for transparency)")
    status: str = Field(default="WAITING", description="Status (WAITING or EXPIRED)")

    model_config = {"from_attributes": True}
        


class ActivityParticipantsResponse(BaseModel):
    registration_mode: str = "INDIVIDUAL"
    entry_mode: ActivityEntryMode = ActivityEntryMode.REGISTERED
    capacity_unit: str = "PERSON"
    max_teams: Optional[int] = None
    max_waitlisted_teams: Optional[int] = None
    confirmed_team_count: int = 0
    waitlisted_team_count: int = 0
    registered_member_count: int = 0
    """
    Public-facing participants list for any authenticated user.
    
    This endpoint is accessible by ANY logged-in student (not just presidents).
    Returns minimal data for privacy while maintaining transparency.
    
    Use case: Students want to see "who's attending" before deciding to register.
    """
    activity_id: int
    activity_title: str
    max_participants: Optional[int] = None
    
    # Confirmed participants (REGISTERED status only)
    participants: list[PublicParticipantInfo] = Field(
        default_factory=list,
        description="List of confirmed participants (names + department only)"
    )
    participant_count: int = Field(0, description="Number of confirmed participants")
    is_priority_activity: bool = False
    pending_priority: list[PublicParticipantInfo] = Field(default_factory=list)
    pending_priority_count: int = 0
    
    # Waitlist transparency (for testing phase)
    waitlist_enabled: bool = Field(False, description="Whether activity has waitlist")
    waitlist: list[PublicWaitlistEntry] = Field(
        default_factory=list,
        description="Waitlist entries with positions (for transparency)"
    )
    waitlist_count: int = Field(0, description="Number of students on waitlist")
    
    # Capacity info
    available_spots: Optional[int] = Field(
        None,
        description="Remaining spots (None if unlimited)"
    )
    is_full: bool = Field(False, description="Whether activity is at capacity")
