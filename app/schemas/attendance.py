"""
Attendance schemas for QR window creation and scanning.
Used by presidents to manage attendance and students to check in.
"""
from datetime import datetime
from typing import Optional
from pydantic import BaseModel, Field, field_validator


# ==================== Request Schemas ====================

class AttendanceWindowCreateRequest(BaseModel):
    """
    Create an attendance window for a session.
    Supports both pre-scheduled and live/ad-hoc creation.
    """
    
    # For scheduled windows, provide both times
    opens_at: Optional[datetime] = Field(None, description="When window opens (leave empty for 'now')")
    closes_at: Optional[datetime] = Field(None, description="When window closes")
    
    # For live windows, just provide duration
    is_live: bool = Field(default=False, description="Create window starting now")
    duration_minutes: Optional[int] = Field(None, ge=1, le=60, description="Duration in minutes (for live windows)")
    
    @field_validator('closes_at')
    @classmethod
    def validate_window_times(cls, v: Optional[datetime], info) -> Optional[datetime]:
        """Ensure closes_at is after opens_at."""
        if v is not None and 'opens_at' in info.data:
            opens = info.data['opens_at']
            if opens is not None and v <= opens:
                raise ValueError("closes_at must be after opens_at")
        return v
    
    model_config = {
        "json_schema_extra": {
            "examples": [
                {
                    "description": "Scheduled window",
                    "value": {
                        "opens_at": "2025-01-20T09:00:00",
                        "closes_at": "2025-01-20T09:30:00",
                        "is_live": False
                    }
                },
                {
                    "description": "Live window (create now, 10 min duration)",
                    "value": {
                        "is_live": True,
                        "duration_minutes": 10
                    }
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
    
    id: str = Field(..., description="Window UUID")
    session_id: str = Field(..., description="Parent session ID")
    window_number: int = Field(..., description="Window number within session")
    qr_token: str = Field(..., description="QR token for scanning")
    opens_at: datetime = Field(..., description="Window opens at")
    closes_at: datetime = Field(..., description="Window closes at")
    is_active: bool = Field(..., description="Whether window is active")
    created_at: datetime = Field(..., description="Creation timestamp")
    
    model_config = {"from_attributes": True}


class QRScanResponse(BaseModel):
    """Response after a student scans a QR code."""
    
    success: bool = Field(..., description="Whether scan was successful")
    message: str = Field(..., description="Human-readable message")
    attendance_check_id: Optional[str] = Field(None, description="Attendance check record ID if successful")
    
    # Helpful context
    session_number: Optional[int] = Field(None, description="Which session this was for")
    window_number: Optional[int] = Field(None, description="Which window within the session")
    
    model_config = {
        "json_schema_extra": {
            "examples": [
                {
                    "description": "Successful scan",
                    "value": {
                        "success": True,
                        "message": "Attendance recorded successfully!",
                        "attendance_check_id": "check_123",
                        "session_number": 1,
                        "window_number": 2
                    }
                },
                {
                    "description": "Failed scan (already scanned)",
                    "value": {
                        "success": False,
                        "message": "You have already scanned this QR code.",
                        "attendance_check_id": None,
                        "session_number": 1,
                        "window_number": 2
                    }
                }
            ]
        }
    }


class AttendanceCheckResponse(BaseModel):
    """Response for a single attendance check record."""
    
    id: str = Field(..., description="Check UUID")
    window_id: str = Field(..., description="Window ID")
    student_id: str = Field(..., description="Student ID")
    scanned_at: datetime = Field(..., description="When student scanned")
    
    model_config = {"from_attributes": True}
