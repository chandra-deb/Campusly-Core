"""
Volunteer schemas for volunteer assignment and shift management.

Used by:
- Presidents to assign/remove volunteers per session
- Volunteers to start/end shifts and view their scans
- Students to scan volunteer QR codes (handled in attendance schemas)
"""
from datetime import datetime
from typing import Optional, Literal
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


class TimeSyncInfo(BaseModel):
    """Time synchronization check result.
    
    Used to detect clock drift between client device and server.
    Helps volunteers know if their device clock needs adjustment.
    """
    
    server_time: int = Field(..., description="Current server Unix timestamp (UTC)")
    drift_seconds: int = Field(..., description="Drift in seconds (positive = client ahead, negative = behind)")
    is_synced: bool = Field(..., description="True if clock is within acceptable drift (±15s)")
    warning: Optional[str] = Field(None, description="Warning message if clock drift detected")
    hint: Optional[str] = Field(None, description="Actionable hint to fix clock issues")


class TimeSyncCheckRequest(BaseModel):
    """Request to check time synchronization."""
    
    client_timestamp: int = Field(..., description="Client's current Unix timestamp (UTC)")
    
    model_config = {
        "json_schema_extra": {
            "example": {
                "client_timestamp": 1738454400
            }
        }
    }


class StartShiftResponse(BaseModel):
    """Response when volunteer starts their shift.
    
    IMPORTANT FOR QR GENERATION:
    - Use `student_id` (NOT assignment_id) as the 'v' field in QR data
    - The HMAC token must be generated using: payload = f"{student_id}:{window_id}:{interval}"
    - The `assignment_id` is only for internal tracking, NOT for QR codes
    """
    
    assignment_id: int = Field(..., description="SessionVolunteer record ID (internal use only, NOT for QR)")
    student_id: int = Field(
        ..., 
        description="Volunteer's student ID - USE THIS for QR 'v' field and token generation"
    )
    secret_key: str = Field(..., description="64-char secret key for HMAC token generation")
    session_id: int = Field(..., description="Session ID")
    session_number: int = Field(..., description="Session number")
    activity_title: str = Field(..., description="Activity title")
    active_windows: list[ActiveWindowInfo] = Field(..., description="Windows available for verification")
    
    # Phase 4: Time sync and device info
    server_time: int = Field(..., description="Server Unix timestamp (UTC) - use for clock calibration")
    device_warning: Optional[str] = Field(
        None, 
        description="Warning if device changed from previous shift (security alert)"
    )
    
    # Keep deprecated field for backward compatibility
    @property
    def volunteer_id(self) -> int:
        """DEPRECATED: Use assignment_id instead. This was confusingly named."""
        return self.assignment_id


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
    matched_activity_id: Optional[int] = Field(
        default=None, description="Cluster activity ID matched during check-in"
    )
    role_label: Optional[str] = Field(
        default=None, description="Role label of matched activity"
    )


class VolunteerScansListResponse(BaseModel):
    """List of scans performed by a volunteer.
    
    Optimized for polling:
    - Use `since` query param to get only new scans
    - Pass `server_time` as next request's `since` value
    - Poll every ~3 seconds for near-real-time updates
    """
    
    scans: list[VolunteerScanResponse] = Field(..., description="List of scans (newest first)")
    total_count: int = Field(..., description="Total scans this shift")
    has_more: bool = Field(default=False, description="Whether there are more results beyond limit")
    server_time: datetime = Field(..., description="Server timestamp - use as 'since' for next poll")


class VolunteerShiftStatusResponse(BaseModel):
    """Current shift status and statistics for a volunteer.
    
    Used for UI shift indicators showing:
    - Whether volunteer is on shift
    - How long shift has been active
    - Scan rate and total counts
    """
    
    # Identity
    volunteer_id: int = Field(..., description="SessionVolunteer record ID")
    session_id: int = Field(..., description="Session ID")
    session_number: int = Field(..., description="Session number within activity")
    activity_title: str = Field(..., description="Activity title for display")
    
    # Shift state
    is_on_shift: bool = Field(..., description="Whether currently on shift")
    shift_started_at: Optional[datetime] = Field(None, description="When current shift started")
    shift_duration_minutes: Optional[float] = Field(None, description="How long shift has been active")
    
    # Stats
    total_scans: int = Field(..., description="Total scans this shift")
    scans_last_minute: int = Field(..., description="Scans in the last 60 seconds")
    
    # Active windows info
    active_window_count: int = Field(..., description="Number of currently active windows")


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


# ==================== Activity-wide Volunteer Summary ====================

class SessionVolunteerSummary(BaseModel):
    """Summary of volunteer activity for a single session."""
    
    session_id: int = Field(..., description="Session ID")
    session_number: int = Field(..., description="Session number")
    volunteer_count: int = Field(..., description="Number of volunteers assigned")
    total_scans: int = Field(..., description="Total scans in this session")


class ActivityVolunteerSummaryResponse(BaseModel):
    """Activity-wide volunteer summary across all sessions."""
    
    activity_id: int = Field(..., description="Activity ID")
    activity_title: str = Field(..., description="Activity title")
    sessions: list[SessionVolunteerSummary] = Field(..., description="Per-session summaries")
    total_volunteer_scans: int = Field(..., description="Total scans across all sessions")


# ==================== Student Search Schemas ====================

class StudentSearchResult(BaseModel):
    """A student result from search."""
    
    student_id: int = Field(..., description="Student table ID (use this for volunteer assignment)")
    university_id: str = Field(..., description="University student ID (e.g., STU-2023-0042)")
    name: str = Field(..., description="Student's full name")
    department: str = Field(..., description="Department name")
    year: int = Field(..., description="Current year")
    activity_id: Optional[int] = Field(default=None, description="Matched role activity ID")
    role_label: Optional[str] = Field(default=None, description="Matched role label")
    is_walk_in_candidate: bool = Field(
        default=False,
        description="True when student is an unregistered walk-in candidate for an eligible walk-in role",
    )
    
    model_config = {"from_attributes": True}


class StudentSearchResponse(BaseModel):
    """Response for student search."""
    
    query: str = Field(..., description="The search query used")
    results: list[StudentSearchResult] = Field(..., description="Matching students")
    total: int = Field(..., description="Total number of results")


# ==================== Volunteer Home Window (Me) ====================

class VolunteerWindowInfo(BaseModel):
    """Attendance window info for volunteer home quick access."""

    id: int = Field(..., description="Window ID")
    starts_at: datetime = Field(..., description="Window start time (UTC)")
    ends_at: datetime = Field(..., description="Window end time (UTC)")

    model_config = {"from_attributes": True}


class VolunteerHomeWindowResponse(BaseModel):
    """Volunteer home quick access response."""

    status: Literal["ready", "upcoming", "none"] = Field(
        ..., description="Volunteer window status"
    )
    session_id: Optional[int] = Field(default=None, description="Session ID")
    student_id: Optional[int] = Field(default=None, description="Student ID")
    activity_title: Optional[str] = Field(default=None, description="Activity title")
    org_name: Optional[str] = Field(default=None, description="Organization name")
    session_number: Optional[int] = Field(default=None, description="Session sequence number")
    window: Optional[VolunteerWindowInfo] = Field(
        default=None, description="Active or upcoming window"
    )
    message: Optional[str] = Field(default=None, description="User-friendly message")


# ==================== Current Volunteer Assignment (Me) ====================

class CurrentAssignmentAttendanceInfo(BaseModel):
    """Attendance availability for the selected current assignment.

    ``ready``  - an active volunteer-mode window is open (inclusive bounds)
    ``upcoming`` - an active volunteer-mode window exists but has not opened
    ``none``   - no usable volunteer window; ``window`` is null
    """

    status: Literal["ready", "upcoming", "none"] = Field(
        ..., description="Attendance window state for this session"
    )
    window: Optional[VolunteerWindowInfo] = Field(
        default=None, description="Selected ready/upcoming window (null for 'none')"
    )


class CurrentAssignmentSpecialCheckInfo(BaseModel):
    """Activity-wide Special Check availability for the selected assignment."""

    window_open: bool = Field(
        ..., description="Whether an open Special Check window exists for the activity"
    )


class CurrentAssignmentInfo(BaseModel):
    """The single current assignment discovered for the volunteer.

    Contains both attendance and Special Check context for the *same*
    activity/session pair. Never carries a shift secret.
    """

    activity_id: int = Field(..., description="Activity ID")
    activity_title: str = Field(..., description="Activity title")
    org_name: str = Field(..., description="Organization name")
    session_id: int = Field(..., description="Selected session ID")
    session_number: int = Field(..., description="Selected session sequence number")
    activity_ends_at: datetime = Field(
        ..., description="End of the whole activity (UTC), used for the discovery cutoff"
    )
    attendance: CurrentAssignmentAttendanceInfo = Field(
        ..., description="Attendance state for the selected session"
    )
    special_check: CurrentAssignmentSpecialCheckInfo = Field(
        ..., description="Special Check state for the selected activity"
    )


class CurrentAssignmentResponse(BaseModel):
    """Response for current volunteer assignment discovery.

    ``server_time`` is always present, even when ``assignment`` is null, so the
    client can base countdowns on server time rather than its device clock.
    """

    server_time: datetime = Field(..., description="Server time in UTC")
    assignment: Optional[CurrentAssignmentInfo] = Field(
        default=None, description="The current assignment, or null when none is eligible"
    )
