"""
Attendance schemas for QR window creation and scanning.
Used by presidents to manage attendance and students to check in.
"""
from datetime import datetime
from typing import Optional
from pydantic import BaseModel, Field, field_validator, model_validator
from app.models.enums import AttendanceMode, PlatformType


# ==================== Request Schemas ====================

class AttendanceWindowCreateRequest(BaseModel):
    """
    Create an attendance window for a session.
    Strictly enforces either 'Scheduled' (specific times) OR 'Live' (duration only).
    """
    
    # Mode 1: Scheduled
    opens_at: Optional[datetime] = Field(None, description="Required for scheduled mode")
    closes_at: Optional[datetime] = Field(None, description="Required for scheduled mode")
    
    # Mode 2: Live
    is_live: bool = Field(default=False, description="If True, ignores dates and uses server time")
    duration_minutes: Optional[int] = Field(None, ge=1, le=60, description="Required if is_live is True")
    
    # Attendance verification mode
    attendance_mode: AttendanceMode = Field(
        default=AttendanceMode.STATIC_QR,
        description="How attendance is verified: STATIC_QR (projector) or VOLUNTEER (rotating QR on volunteer phones)"
    )

    @model_validator(mode='after')
    def check_consistency(self) -> 'AttendanceWindowCreateRequest':
        """
        Ensure the request is either strictly Live or strictly Scheduled.
        """
        if self.is_live:
            # LIVE MODE RULES
            if not self.duration_minutes:
                raise ValueError("Live windows must have a 'duration_minutes'")
            if self.opens_at or self.closes_at:
                raise ValueError("Live windows should not have specific start/end times (server sets these)")
        else:
            # SCHEDULED MODE RULES
            if not self.opens_at or not self.closes_at:
                raise ValueError("Scheduled windows must have both 'opens_at' and 'closes_at'")
            if self.closes_at <= self.opens_at:
                raise ValueError("closes_at must be after opens_at")
            
        return self
    
    model_config = {
        "json_schema_extra": {
            "examples": [
                {
                    "opens_at": "2026-01-20T09:00:00",
                    "closes_at": "2026-01-20T09:30:00",
                    "is_live": False,
                    "attendance_mode": "STATIC_QR"
                },
                {
                    "is_live": True,
                    "duration_minutes": 10,
                    "attendance_mode": "VOLUNTEER"
                }
            ]
        }
    }


class QRScanRequest(BaseModel):
    """Student scans a QR code to mark attendance."""
    
    qr_token: str = Field(..., min_length=1, description="The QR code token")
    
    # Optional: Can add geolocation data here if implementing that feature later
    # latitude: Optional[float] = Field(None, description="Student's latitude")
    # longitude: Optional[float] = Field(None, description="Student's longitude")
    
    model_config = {
        "json_schema_extra": {
            "example": {
                "qr_token": "abc123xyz789"
            }
        }
    }


class ExtendWindowRequest(BaseModel):
    """Request to extend a window's closing time."""
    
    additional_minutes: int = Field(
        ...,
        ge=1,
        le=120,
        description="Number of minutes to add to closes_at (1-120)"
    )
    
    model_config = {
        "json_schema_extra": {
            "example": {
                "additional_minutes": 15
            }
        }
    }


# ==================== Response Schemas ====================

class DeleteWindowResponse(BaseModel):
    """Response after deleting a window."""
    message: str = Field(..., description="Success message")
    deleted_window_id: int = Field(..., description="ID of deleted window")
    deleted_checks_count: int = Field(..., description="Number of attendance checks deleted")
    deleted_scan_logs_count: int = Field(..., description="Number of volunteer scan logs deleted")


class AttendanceWindowResponse(BaseModel):
    """Response for an attendance window."""
    
    id: int = Field(..., description="Window ID")
    session_id: int = Field(..., description="Parent session ID")
    window_number: int = Field(..., description="Window number within session")
    qr_token: str = Field(..., description="QR token for scanning")
    opens_at: datetime = Field(..., description="Window opens at")
    closes_at: datetime = Field(..., description="Window closes at")
    is_active: bool = Field(..., description="Whether window is active")
    attendance_mode: AttendanceMode = Field(
        ..., 
        description="How attendance is verified: STATIC_QR or VOLUNTEER"
    )
    created_at: datetime = Field(..., description="Creation timestamp")
    
    model_config = {"from_attributes": True}


class QRScanSuccessResponse(BaseModel):
    """
    Successful QR scan response (200 OK).
    
    Errors are returned via HTTP status codes:
    - 400: Window closed or QR expired
    - 403: Not registered for activity
    - 404: Invalid QR code
    - 409: Already scanned this window
    """
    
    message: str = Field(
        default="Attendance recorded successfully!",
        description="Success message"
    )
    attendance_check_id: int = Field(..., description="Attendance check record ID")
    
    model_config = {
        "json_schema_extra": {
            "example": {
                "message": "Attendance recorded successfully!",
                "attendance_check_id": 123
            }
        }
    }


# ==================== Mobile App Attendance Schemas ====================

class AttendanceEligibilityResponse(BaseModel):
    """
    Response for attendance eligibility check (GET /attendance/check).
    
    Used by mobile app to determine what UI to show based on `status`:
    - "ready": Show "Mark Attendance" button
    - "completed": Show success state with timestamp
    - Other statuses: Show appropriate error message
    """
    
    status: str = Field(
        ..., 
        description="Status code: ready, completed, window_closed, window_not_open, not_enrolled, invalid_token"
    )
    marked_at: Optional[datetime] = Field(
        default=None, 
        description="When attendance was marked (only present when status='completed')"
    )
    message: Optional[str] = Field(
        default=None, 
        description="Human-readable message (for error states)"
    )
    
    model_config = {
        "json_schema_extra": {
            "examples": [
                {
                    "status": "ready",
                    "marked_at": None,
                    "message": None
                },
                {
                    "status": "completed",
                    "marked_at": "2026-01-07T14:05:23Z",
                    "message": None
                },
                {
                    "status": "window_closed",
                    "marked_at": None,
                    "message": "The attendance window has closed."
                }
            ]
        }
    }


class AttendanceMarkRequest(BaseModel):
    """
    Request to mark attendance (POST /attendance/mark).
    
    Supports two modes:
    1. Standard mode: Frontend sends JWT token after math puzzle
    2. Volunteer mode: Frontend sends volunteer QR data (type="volunteer")
    
    For standard mode, just provide 'token'.
    For volunteer mode, provide type, window_id, volunteer_id, and token.
    """
    
    # Standard mode - JWT token from static QR
    token: str = Field(..., min_length=1, description="JWT token (standard) or HMAC token (volunteer)")
    
    # Volunteer mode - additional fields
    type: Optional[str] = Field(
        default=None, 
        description="Scan type: 'volunteer' for volunteer mode, None for standard"
    )
    window_id: Optional[int] = Field(
        default=None, 
        description="Window ID (required for volunteer mode)"
    )
    volunteer_id: Optional[int] = Field(
        default=None, 
        description="Volunteer's STUDENT ID from QR 'v' field (NOT the SessionVolunteer.id!)"
    )
    
    @model_validator(mode='after')
    def check_volunteer_mode_fields(self) -> 'AttendanceMarkRequest':
        """Validate that volunteer mode has required fields."""
        if self.type == "volunteer":
            if not self.window_id:
                raise ValueError("window_id is required for volunteer mode")
            if not self.volunteer_id:
                raise ValueError("volunteer_id is required for volunteer mode")
        return self
    
    model_config = {
        "json_schema_extra": {
            "examples": [
                {
                    "token": "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9..."
                },
                {
                    "type": "volunteer",
                    "window_id": 123,
                    "volunteer_id": 456,
                    "token": "a1b2c3d4e5f6g7h8"
                }
            ]
        }
    }


class ManualMarkRequest(BaseModel):
    """
    Request for a volunteer to manually mark attendance for a student.

    Used when a student cannot scan the QR code themselves (dead phone, failed
    camera, no data, etc.). The volunteer types the student's university ID.
    """

    student_number: str = Field(
        ...,
        min_length=1,
        max_length=50,
        description="University student ID (e.g., STU-2023-0042)"
    )

    model_config = {
        "json_schema_extra": {
            "example": {
                "student_number": "STU-2023-0042"
            }
        }
    }


class AttendanceMarkResponse(BaseModel):
    """
    Response after successfully marking attendance (POST /attendance/mark).
    
    Simple success response - frontend will show success animation.
    For volunteer-verified attendance, includes volunteer name.
    """
    
    success: bool = Field(default=True, description="Always true on success")
    marked_at: datetime = Field(..., description="Server timestamp when attendance was recorded")
    message: str = Field(default="Attendance marked successfully!", description="Success message")
    verified_by: Optional[str] = Field(
        default=None, 
        description="Volunteer's name if verified by volunteer, None for self-scan"
    )
    matched_activity_id: Optional[int] = Field(
        default=None,
        description="Cluster activity ID that authorized this check-in",
    )
    role_label: Optional[str] = Field(
        default=None,
        description="Role label of the matched activity (if clustered)",
    )
    session_number: Optional[int] = Field(
        default=None,
        description="1-indexed session number for this check-in",
    )
    window_number: Optional[int] = Field(
        default=None,
        description="1-indexed attendance window number within the session",
    )
    
    model_config = {
        "json_schema_extra": {
            "example": {
                "success": True,
                "marked_at": "2026-01-07T14:05:23Z",
                "message": "Attendance marked successfully!"
            }
        }
    }


# Kept for backwards compatibility - may be removed in future
class QRScanResponse(BaseModel):
    """
    Legacy response schema (deprecated).
    Use QRScanSuccessResponse for success, exceptions for errors.
    """
    
    success: bool = Field(..., description="Whether scan was successful")
    message: str = Field(..., description="Human-readable message")
    attendance_check_id: Optional[int] = Field(None, description="Attendance check record ID if successful")
    session_number: Optional[int] = Field(None, description="Which session this was for")
    window_number: Optional[int] = Field(None, description="Which window within the session")


class AttendanceCheckResponse(BaseModel):
    """Response for a single attendance check record."""
    
    id: int = Field(..., description="Check ID")
    window_id: int = Field(..., description="Window ID")
    student_id: int = Field(..., description="Student ID")
    scanned_at: datetime = Field(..., description="When student scanned")
    
    model_config = {"from_attributes": True}


# ==================== Progress Response Schemas ====================

class WindowAttendanceDetail(BaseModel):
    """Detail for a single window in attendance progress."""
    
    window_id: int = Field(..., description="Window ID")
    window_number: int = Field(..., description="Window number within session")
    attended: bool = Field(..., description="Whether student attended this window")
    scanned_at: Optional[datetime] = Field(None, description="When student scanned (if attended)")


class SessionAttendanceDetail(BaseModel):
    """Detail for a single session in attendance progress."""
    
    session_id: int = Field(..., description="Session ID")
    session_number: int = Field(..., description="Session number (1, 2, 3...)")
    session_date: str = Field(..., description="Date of the session")
    start_time: datetime = Field(..., description="Session start time")
    end_time: datetime = Field(..., description="Session end time")

    total_windows: int = Field(..., description="Total windows in this session")
    attended_windows: int = Field(..., description="Windows attended by student")
    is_complete: bool = Field(..., description="Whether all windows were attended")
    windows: list[WindowAttendanceDetail] = Field(..., description="Per-window details")


class AttendanceSummary(BaseModel):
    """Summary of overall attendance progress."""
    
    total_sessions: int = Field(..., description="Total sessions in activity")
    completed_sessions: int = Field(..., description="Sessions fully attended")
    total_windows: int = Field(..., description="Total windows across all sessions")
    attended_windows: int = Field(..., description="Total windows attended")


# ==================== Student Stamp Status Schemas ====================

class StudentRuleStatus(BaseModel):
    """
    Eligibility status for a single stamp rule from the student's perspective.
    Includes progress message showing what's needed to qualify.
    """
    
    rule_id: int = Field(..., description="Stamp rule ID")
    rule_name: str = Field(..., description="Rule name (e.g., 'Full Attendance')")
    rule_type: str = Field(..., description="Rule type (ALL_SESSIONS, SESSION_RANGE, PER_SESSION, MANUAL)")
    is_eligible: bool = Field(..., description="Whether student meets this rule's requirements")
    is_issued: bool = Field(..., description="Whether stamp has already been issued for this rule")
    stamp_id: Optional[int] = Field(None, description="Stamp ID if issued")
    earned_on: Optional[datetime] = Field(None, description="When stamp was earned (if issued)")
    reason: str = Field(..., description="Eligibility explanation")
    progress_message: str = Field(..., description="Human-readable progress (e.g., 'Attended 2/4 sessions. Need 2 more')")
    
    # For PER_SESSION rules
    eligible_session_numbers: Optional[list[int]] = Field(
        None, 
        description="Session numbers eligible for stamps (PER_SESSION rule only)"
    )
    per_session_stamps_issued: int = Field(0, description="Number of per-session stamps already issued")
    per_session_stamps_pending: int = Field(0, description="Number of per-session stamps pending")


class StudentStampStatus(BaseModel):
    """
    Complete stamp status for a student in an activity.
    Summarizes eligibility across all rules with deduplication.
    """
    
    # Summary stats
    has_rules: bool = Field(..., description="Whether activity has any stamp rules")
    total_stamps_earned: int = Field(0, description="Total stamps already earned")
    total_stamps_pending: int = Field(0, description="Total stamps eligible but not yet issued")
    
    # General stamp (max 1 from ALL_SESSIONS, SESSION_RANGE, MANUAL rules)
    general_stamp_eligible: bool = Field(False, description="Eligible for a general stamp")
    general_stamp_issued: bool = Field(False, description="General stamp already issued")
    general_stamp_id: Optional[int] = Field(None, description="General stamp ID if issued")
    general_stamp_rule_name: Optional[str] = Field(None, description="Rule name for general stamp")
    general_stamp_earned_on: Optional[datetime] = Field(None, description="When general stamp was earned")
    
    # Per-session stamps
    per_session_stamps_eligible: int = Field(0, description="Sessions eligible for stamps")
    per_session_stamps_issued: int = Field(0, description="Per-session stamps already issued")
    per_session_stamps_pending: int = Field(0, description="Per-session stamps pending issuance")
    
    # Full rule breakdown (so student understands requirements)
    rules: list[StudentRuleStatus] = Field(
        default_factory=list, 
        description="All stamp rules with eligibility status"
    )


class AttendanceProgressResponse(BaseModel):
    """
    Full attendance progress for a student in an activity.
    Shows per-session and per-window attendance status, plus stamp eligibility.
    """
    
    activity_id: int = Field(..., description="Activity ID")
    activity_title: str = Field(..., description="Activity title")
    is_competition: bool = Field(False, description="Whether the activity is a competition")
    required_platform: Optional[PlatformType] = Field(None, description="Required platform for the competition, if any")
    sessions: list[SessionAttendanceDetail] = Field(..., description="Per-session details")
    summary: AttendanceSummary = Field(..., description="Overall summary")
    
    # NEW: Stamp eligibility status (None if activity has no stamp rules)
    stamp_status: Optional[StudentStampStatus] = Field(
        None,
        description="Stamp eligibility status. None if activity has no stamp rules."
    )


# ==================== Window Statistics Response Schemas ====================

class RoleAttendanceBreakdown(BaseModel):
    """Per-role attendance summary for clustered window & session stats."""

    activity_id: int = Field(..., description="Role activity ID")
    role_label: Optional[str] = Field(None, description="Role label")
    total_registered: int = Field(0, description="Total registered students in this role")
    total_attended: int = Field(0, description="Total attended students in this role")


class StudentScanStatus(BaseModel):
    """Student scan status for a specific attendance window."""
    
    student_id: int = Field(..., description="Student ID")
    student_number: str = Field(..., description="Student number")
    name: str = Field(..., description="Student name")
    activity_id: int = Field(..., description="Role activity ID the student is registered in")
    role_label: Optional[str] = Field(None, description="Role label for clustered activities")
    scanned: bool = Field(..., description="Whether student scanned this window")
    scanned_at: Optional[datetime] = Field(None, description="When student scanned (None if not scanned)")


class WindowAttendanceStatsResponse(BaseModel):
    """
    Attendance statistics for a specific window.
    Shows all registered students and their scan status.
    """
    
    # Window information
    window_id: int = Field(..., description="Window ID")
    window_number: int = Field(..., description="Window number within session")
    opens_at: datetime = Field(..., description="Window opens at")
    closes_at: datetime = Field(..., description="Window closes at")
    is_active: bool = Field(..., description="True if window is currently open")
    is_expired: bool = Field(..., description="True if window has closed")
    
    # Activity context
    activity_id: int = Field(..., description="Activity ID")
    activity_name: str = Field(..., description="Activity name")
    session_number: int = Field(..., description="Session number")
    
    # Statistics
    total_registered: int = Field(..., description="Total students registered for activity")
    total_scanned: int = Field(..., description="Total students who scanned this window")
    role_breakdown: list[RoleAttendanceBreakdown] = Field(
        default_factory=list,
        description="Per-role attendance totals across eligible cluster roles",
    )
    
    # Detailed student list
    students: list[StudentScanStatus] = Field(..., description="All registered students with scan status")


# ==================== Session Statistics Response Schemas ====================

class WindowSummary(BaseModel):
    """Summary statistics for a single attendance window (no student names)."""
    
    window_id: int = Field(..., description="Window ID")
    window_number: int = Field(..., description="Window number within session")
    opens_at: datetime = Field(..., description="Window opens at")
    closes_at: datetime = Field(..., description="Window closes at")
    is_active: bool = Field(..., description="True if window is currently open")
    is_expired: bool = Field(..., description="True if window has closed")
    total_scanned: int = Field(..., description="Total students who scanned this window")
    scan_percentage: float = Field(..., description="Percentage of registered students who scanned")


class SessionCompletionStats(BaseModel):
    """Aggregate completion statistics for a session."""
    
    completed_all: int = Field(..., description="Students who attended ALL windows")
    completed_partial: int = Field(..., description="Students who attended SOME windows (1 to n-1)")
    completed_none: int = Field(..., description="Students who attended NO windows")


class SessionAttendanceStatsResponse(BaseModel):
    """
    Session-level attendance statistics (aggregate only, no student names).
    Presidents use this for session overview before drilling into window details.
    """
    
    # Session info
    session_id: int = Field(..., description="Session ID")
    session_number: int = Field(..., description="Session number (1, 2, 3...)")
    session_date: str = Field(..., description="Session date (ISO format)")
    location: Optional[str] = Field(None, description="Session location")
    start_time: datetime = Field(..., description="Session start time")
    end_time: datetime = Field(..., description="Session end time")
    
    # Activity context
    activity_id: int = Field(..., description="Activity ID")
    activity_name: str = Field(..., description="Activity name")
    
    # Aggregate stats
    total_registered: int = Field(..., description="Total students registered for activity")
    total_windows: int = Field(..., description="Total attendance windows in this session")
    completion_stats: SessionCompletionStats = Field(..., description="Completion breakdown")
    
    # Per-window breakdown (helps identify problem windows)
    windows: list[WindowSummary] = Field(..., description="Per-window attendance summary")
    role_breakdown: list[RoleAttendanceBreakdown] = Field(
        default_factory=list,
        description="Per-role session completion totals across eligible cluster roles",
    )


# ==================== Stamp Eligibility Response Schemas ====================

class StampRuleEligibility(BaseModel):
    """Evaluation result for a single stamp rule."""
    
    rule_id: int = Field(..., description="Stamp rule ID")
    rule_name: str = Field(..., description="Rule name")
    rule_type: str = Field(..., description="Rule type (SESSION_RANGE, ALL_SESSIONS, PER_SESSION, MANUAL)")
    rule_description: Optional[str] = Field(None, description="Rule description for students")
    
    # Eligibility status
    is_eligible: bool = Field(..., description="True if student meets this rule's requirements")
    reason: str = Field(..., description="Why eligible or not (e.g., 'Attended 3 of 5 required sessions')")
    
    # For PER_SESSION rules: which sessions are eligible
    eligible_session_numbers: Optional[list[int]] = Field(None, description="For PER_SESSION: sessions attended")


class StudentStampEligibility(BaseModel):
    """
    Complete stamp eligibility data for one student.
    Shows all rules, but deduplication ensures only one general stamp + per-session stamps.
    """
    
    # Student identity
    student_id: int = Field(..., description="Student ID")
    student_name: str = Field(..., description="Student full name")
    registration_status: str = Field(..., description="CONFIRMED, WAITLISTED, or other")
    
    # All rules this student was evaluated against
    all_rules_evaluated: list[StampRuleEligibility] = Field(..., description="All rule evaluations")
    
    # General stamp (SESSION_RANGE, ALL_SESSIONS, MANUAL) - max 1
    general_stamp_status: str = Field(..., description="'issued', 'pending', or 'not_eligible'")
    general_stamp_id: Optional[int] = Field(None, description="Stamp ID if already issued")
    general_stamp_rule_id: Optional[int] = Field(None, description="Which rule will/did issue the stamp (first created eligible rule)")
    general_eligible_rules: list[int] = Field(default_factory=list, description="All general rule IDs student is eligible for")
    
    # Per-session stamps - one per session attended
    per_session_stamp_status: str = Field(..., description="'issued', 'pending', or 'not_eligible'")
    per_session_stamps_issued_count: int = Field(default=0, description="How many per-session stamps already issued")
    per_session_stamps_pending_count: int = Field(default=0, description="How many per-session stamps can be issued")
    per_session_rule_id: Optional[int] = Field(None, description="Which PER_SESSION rule to use (first created)")
    per_session_eligible_sessions: list[int] = Field(default_factory=list, description="Session numbers eligible for per-session stamps")


class ActivityStampEligibilityResponse(BaseModel):
    """
    Complete stamp eligibility overview for an activity.
    Presidents use this to review who's eligible and bulk-issue stamps.
    """
    
    # Activity context
    activity_id: int = Field(..., description="Activity ID")
    activity_name: str = Field(..., description="Activity name")
    total_registered: int = Field(..., description="Total students registered")
    
    # Stamp rules configured
    stamp_rules: list[StampRuleEligibility] = Field(..., description="All stamp rules for this activity (just definitions)")
    
    # Student-by-student eligibility
    students: list[StudentStampEligibility] = Field(..., description="Eligibility data for each registered student")
    
    # Summary stats
    general_stamps_issued: int = Field(..., description="How many general stamps already issued")
    general_stamps_pending: int = Field(..., description="How many general stamps eligible but not issued")
    per_session_stamps_issued: int = Field(..., description="How many per-session stamps already issued")
    per_session_stamps_pending: int = Field(..., description="How many per-session stamps eligible but not issued")
