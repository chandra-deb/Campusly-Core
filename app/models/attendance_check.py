"""
AttendanceCheck model - Individual QR scan records.
Records when a student successfully scans a QR code at an attendance window.

Design Notes:
- Tracks individual QR scans per student per window
- Prevents duplicate scans (composite unique constraint)
- Includes device_info for anti-cheating validation
- Can be marked as invalid if fraud is detected
"""

from datetime import datetime, timezone
from typing import TYPE_CHECKING, Optional
from sqlmodel import SQLModel, Field, Relationship, Index, Column, func
from sqlalchemy import DateTime, Integer, String, Double, ForeignKey
from app.models.enums import VerificationMode

if TYPE_CHECKING:
    from app.models.student import Student
    from app.models.attendance_window import AttendanceWindow
    from app.models.volunteer_scan_log import VolunteerScanLog


class AttendanceCheck(SQLModel, table=True):
    """
    Records a single QR scan event.
    
    Business Rules:
    - One student can only scan once per window
    - Duplicate scans are rejected
    - device_info helps detect if same device is being shared (anti-cheating)
    
    Example:
    Student scans Window 1 of Session 1:
    - window_id: "win_123"
    - student_id: "std_456"
    - scanned_at: 2025-01-15 09:15:00
    - device_info: "Mozilla/5.0 (Linux; Android 10)..."
    - is_valid: True
    """
    __tablename__ = "attendance_checks"  # type: ignore
    __table_args__ = (
        # CRITICAL: Composite unique - prevents duplicate scans
        Index("idx_attendance_checks_unique_window_student", "window_id", "student_id", unique=True),
        # Performance indexes
        Index("idx_attendance_checks_student_scanned", "student_id", "scanned_at"),
        Index("idx_attendance_checks_window_scanned", "window_id", "scanned_at"),
    )
    
    # Primary Key
    id: int = Field(default=None, primary_key=True)
    
    # Foreign Keys (as per ddesign_FINAL.md)
    window_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("attendance_windows.id", ondelete="CASCADE"),
            index=True,
            nullable=False
        ),
        description="Which attendance window this check belongs to"
    )
    
    student_id: int = Field(
        foreign_key="students.id",
        index=True,
        description="Which student performed this check"
    )
    
    # Scan Details
    scanned_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), server_default=func.now()),
        default_factory=lambda: datetime.now(timezone.utc),
        description="When the QR code was scanned"
    )
    
    device_info: Optional[str] = Field(
        default=None,
        max_length=500,
        description="Device information for anti-cheating (User-Agent, device ID, etc.)"
    )

    # Geofence audit. We store distance and accuracy rather than the student's
    # raw coordinates: enough to investigate a dispute, with less PII.
    distance_m: Optional[float] = Field(
        default=None, sa_column=Column(Double, nullable=True),
        description="Distance from the session geofence center at check-in",
    )
    accuracy_m: Optional[float] = Field(
        default=None, sa_column=Column(Double, nullable=True),
        description="Location accuracy reported by the device",
    )
    location_captured_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True),
        description="When the device captured the check-in location",
    )
    geofence_result: Optional[str] = Field(
        default=None, max_length=16,
        description="PASS, OUTSIDE, INACCURATE, MISSING, STALE or OVERRIDE",
    )
    
    is_valid: bool = Field(
        default=True,
        description="Can be set to False if fraud is detected or check needs to be invalidated"
    )
    
    # Volunteer Verification Fields
    verified_by_student_id: Optional[int] = Field(
        default=None,
        sa_column=Column(
            Integer,
            ForeignKey("students.id", ondelete="SET NULL"),
            nullable=True,
            index=True
        ),
        description="If volunteer-verified, the student ID of the volunteer"
    )
    verification_mode: VerificationMode = Field(
        default=VerificationMode.SELF_SCAN,
        description="How this attendance was verified: SELF_SCAN or VOLUNTEER_VERIFIED"
    )
    
    # Relationships
    student: "Student" = Relationship(
        back_populates="attendance_checks",
        sa_relationship_kwargs={"foreign_keys": "[AttendanceCheck.student_id]"}
    )
    window: "AttendanceWindow" = Relationship(back_populates="attendance_checks")
    verified_by: Optional["Student"] = Relationship(
        sa_relationship_kwargs={"foreign_keys": "[AttendanceCheck.verified_by_student_id]"}
    )
    volunteer_scan_log: Optional["VolunteerScanLog"] = Relationship(
        back_populates="attendance_check",
        sa_relationship_kwargs={"cascade": "all, delete-orphan", "passive_deletes": True}
    )
    
    def __repr__(self) -> str:
        return f"<AttendanceCheck(id={self.id}, student={self.student_id}, window={self.window_id}, valid={self.is_valid})>"
