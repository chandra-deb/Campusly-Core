"""
AttendanceWindow model - QR code scanning windows within a session.
Multiple windows per session prevent cheating (e.g., check-in, mid-event, check-out).
"""

from datetime import datetime, timezone
from typing import TYPE_CHECKING, Optional
from sqlmodel import SQLModel, Field, Relationship, Index, Column, func
from sqlalchemy import Integer, ForeignKey, DateTime
from app.models.enums import AttendanceMode

if TYPE_CHECKING:
    from app.models.activity_session import ActivitySession
    from app.models.attendance_check import AttendanceCheck


class AttendanceWindow(SQLModel, table=True):
    """
    A time window within a session where students can scan QR code.
    Multiple windows per session enforce actual attendance (anti-cheating).
    
    Example:
    Session 1 (Day 1) has 3 windows:
    - Window 1: 9:00 AM - 9:30 AM (Check-in)
    - Window 2: 12:00 PM - 12:30 PM (Midday check)
    - Window 3: 5:00 PM - 5:30 PM (Check-out)
    
    Student must scan ALL 3 to complete Day 1 attendance.
    """
    __tablename__ = "attendance_windows"  # type: ignore
    __table_args__ = (
        # Indexes for performance
        Index("idx_windows_session_number", "session_id", "window_number"),
        Index("idx_windows_qr_token", "qr_token", unique=True),  # Fast QR code lookup
    )
    
    # Primary Key
    id: Optional[int] = Field(default=None, primary_key=True)
    
    # Foreign Keys
    session_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("activity_sessions.id", ondelete="CASCADE"),
            index=True,
            nullable=False
        ),
        description="References the session this window belongs to"
    )
    
    # Window Info
    window_number: int = Field(
        ge=1,
        description="Order of window within session (1, 2, 3...)"
    )
    qr_token: str = Field(
        unique=True,
        index=True,
        max_length=255,
        description="Unique token for QR code validation"
    )
    
    # Time Window
    opens_at: datetime = Field(
        description="When QR code becomes scannable",
        sa_column=Column(DateTime(timezone=True))
    )
    closes_at: datetime = Field(
        description="When QR code expires",
        sa_column=Column(DateTime(timezone=True))
    )
    
    # Status
    is_active: bool = Field(
        default=True,
        description="Can be deactivated by president"
    )
    attendance_mode: AttendanceMode = Field(
        default=AttendanceMode.STATIC_QR,
        description="How attendance is verified: STATIC_QR or VOLUNTEER"
    )
    
    # Timestamps
    created_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), server_default=func.now()),
        default_factory=lambda: datetime.now(timezone.utc),
        description="When window was created"
    )
    
    # Relationships
    session: "ActivitySession" = Relationship(back_populates="attendance_windows")
    attendance_checks: list["AttendanceCheck"] = Relationship(
        back_populates="window",
        sa_relationship_kwargs={"cascade": "all, delete-orphan"}
    )
    
    def __repr__(self) -> str:
        return f"<AttendanceWindow(id={self.id}, session_id={self.session_id}, window_number={self.window_number}, active={self.is_active})>"
