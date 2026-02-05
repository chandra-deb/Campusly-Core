"""
VolunteerScanLog model - Logs of attendance verified by volunteers.

Design Notes:
- Tracks which volunteer verified which student's attendance
- Used for post-event analytics and audit trails
- One log entry per attendance check that was volunteer-verified
"""

from datetime import datetime, timezone
from typing import TYPE_CHECKING, Optional
from sqlmodel import SQLModel, Field, Relationship, Index, Column, func
from sqlalchemy import Integer, ForeignKey, DateTime

if TYPE_CHECKING:
    from app.models.session_volunteer import SessionVolunteer
    from app.models.attendance_check import AttendanceCheck
    from app.models.attendance_window import AttendanceWindow
    from app.models.student import Student


class VolunteerScanLog(SQLModel, table=True):
    """
    Log entry for a volunteer-verified attendance check.
    
    Business Rules:
    - One log entry per attendance_check that was volunteer-verified
    - Tracks which volunteer verified which student
    - Includes token_interval for debugging and fraud detection
    
    Example:
    Volunteer Alice verified student John at Window 1:
    - session_volunteer_id: 1 (Alice's assignment)
    - attendance_check_id: 123 (John's attendance record)
    - window_id: 789
    - scanned_student_id: 456 (John's student ID)
    - token_interval: 167234567 (TOTP interval used)
    """
    __tablename__ = "volunteer_scan_logs"  # type: ignore
    __table_args__ = (
        # One log per attendance check
        Index(
            "idx_volunteer_scan_logs_attendance_check",
            "attendance_check_id",
            unique=True
        ),
        # Performance indexes for analytics
        Index("idx_volunteer_scan_logs_volunteer", "session_volunteer_id"),
        Index("idx_volunteer_scan_logs_window", "window_id"),
        Index("idx_volunteer_scan_logs_scanned_at", "scanned_at"),
    )

    # Primary Key
    id: Optional[int] = Field(default=None, primary_key=True)

    # Foreign Keys
    session_volunteer_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("session_volunteers.id", ondelete="CASCADE"),
            index=True,
            nullable=False
        ),
        description="Volunteer who performed the verification"
    )
    attendance_check_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("attendance_checks.id", ondelete="CASCADE"),
            index=True,
            nullable=False
        ),
        description="The attendance check this log belongs to"
    )
    window_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("attendance_windows.id", ondelete="CASCADE"),
            index=True,
            nullable=False
        ),
        description="Window where verification occurred"
    )
    scanned_student_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("students.id", ondelete="CASCADE"),
            index=True,
            nullable=False
        ),
        description="Student who was verified"
    )

    # Scan Details
    scanned_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), server_default=func.now()),
        default_factory=lambda: datetime.now(timezone.utc),
        description="When the verification occurred"
    )
    token_interval: Optional[int] = Field(
        default=None,
        description="TOTP interval used for the token (for debugging)"
    )

    # Relationships
    session_volunteer: "SessionVolunteer" = Relationship(back_populates="scan_logs")
    attendance_check: "AttendanceCheck" = Relationship(back_populates="volunteer_scan_log")
    window: "AttendanceWindow" = Relationship()
    scanned_student: "Student" = Relationship()

    def __repr__(self) -> str:
        return (
            f"<VolunteerScanLog(id={self.id}, volunteer={self.session_volunteer_id}, "
            f"student={self.scanned_student_id}, window={self.window_id})>"
        )
