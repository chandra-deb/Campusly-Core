"""
Attendance schemas for QR window creation and scanning.
Used by presidents to manage attendance and students to check in.
"""
from datetime import datetime
from typing import Optional
from pydantic import BaseModel, Field, field_validator, model_validator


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
                    "is_live": False
                },
                {
                    "is_live": True,
                    "duration_minutes": 10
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


# ==================== Response Schemas ====================

class AttendanceWindowResponse(BaseModel):
    """Response for an attendance window."""
    
    id: int = Field(..., description="Window ID")
    session_id: int = Field(..., description="Parent session ID")
    window_number: int = Field(..., description="Window number within session")
    qr_token: str = Field(..., description="QR token for scanning")
    opens_at: datetime = Field(..., description="Window opens at")
    closes_at: datetime = Field(..., description="Window closes at")
    is_active: bool = Field(..., description="Whether window is active")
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
    
    Frontend sends the token after user solves the math puzzle.
    Puzzle validation is done on frontend - we just need the token.
    """
    
    token: str = Field(..., min_length=1, description="The signed JWT token from QR code")
    
    model_config = {
        "json_schema_extra": {
            "example": {
                "token": "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9..."
            }
        }
    }


class AttendanceMarkResponse(BaseModel):
    """
    Response after successfully marking attendance (POST /attendance/mark).
    
    Simple success response - frontend will show success animation.
    """
    
    success: bool = Field(default=True, description="Always true on success")
    marked_at: datetime = Field(..., description="Server timestamp when attendance was recorded")
    message: str = Field(default="Attendance marked successfully!", description="Success message")
    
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


class AttendanceProgressResponse(BaseModel):
    """
    Full attendance progress for a student in an activity.
    Shows per-session and per-window attendance status.
    """
    
    activity_id: int = Field(..., description="Activity ID")
    activity_title: str = Field(..., description="Activity title")
    sessions: list[SessionAttendanceDetail] = Field(..., description="Per-session details")
    summary: AttendanceSummary = Field(..., description="Overall summary")


# ==================== Window Statistics Response Schemas ====================

class StudentScanStatus(BaseModel):
    """Student scan status for a specific attendance window."""
    
    student_id: int = Field(..., description="Student ID")
    student_number: str = Field(..., description="Student number")
    name: str = Field(..., description="Student name")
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