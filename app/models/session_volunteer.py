"""
SessionVolunteer model - Volunteers assigned to verify attendance at sessions.

Design Notes:
- Volunteers are students assigned per-session (not per-activity)
- Each volunteer gets a secret_key when they start their shift
- The secret_key is used to generate TOTP-style rotating QR codes
- Volunteers display QR codes on their phones; students scan to mark attendance
"""

from datetime import datetime, timezone
from typing import TYPE_CHECKING, Optional
from sqlmodel import SQLModel, Field, Relationship, Index, Column, func
from sqlalchemy import Integer, ForeignKey, DateTime, String

if TYPE_CHECKING:
    from app.models.activity_session import ActivitySession
    from app.models.student import Student
    from app.models.user import User
    from app.models.volunteer_scan_log import VolunteerScanLog


class SessionVolunteer(SQLModel, table=True):
    """
    A volunteer assigned to verify attendance at a session.
    
    Business Rules:
    - President assigns volunteers per session (not per activity)
    - Volunteer starts shift → gets secret_key for HMAC token generation
    - Volunteer ends shift → secret_key is cleared
    - A student can only be assigned once per session
    
    Example:
    Session 1 has 3 volunteers assigned:
    - Alice (student_id=101) - started shift at 2:00 PM, 45 scans
    - Bob (student_id=102) - hasn't started yet
    - Carol (student_id=103) - started shift at 2:30 PM, 38 scans
    """
    __tablename__ = "session_volunteers"  # type: ignore
    __table_args__ = (
        # One volunteer assignment per student per session
        Index(
            "idx_session_volunteers_unique",
            "session_id",
            "student_id",
            unique=True
        ),
        # Performance indexes
        Index("idx_session_volunteers_session", "session_id"),
        Index("idx_session_volunteers_student", "student_id"),
        Index("idx_session_volunteers_active", "session_id", "is_active"),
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
        description="Session this volunteer is assigned to"
    )
    student_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("students.id", ondelete="CASCADE"),
            index=True,
            nullable=False
        ),
        description="Student who is the volunteer"
    )
    assigned_by_user_id: str = Field(
        sa_column=Column(
            String,
            ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True
        ),
        description="President who assigned this volunteer"
    )

    # Shift Management
    secret_key: Optional[str] = Field(
        default=None,
        max_length=64,
        description="HMAC secret key (generated on shift start, cleared on end)"
    )
    shift_started_at: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
        description="When volunteer started their current shift"
    )
    shift_device_info: Optional[str] = Field(
        default=None,
        max_length=500,
        description="Device fingerprint for current shift"
    )

    # Status
    is_active: bool = Field(
        default=True,
        description="Can be deactivated by president"
    )

    # Timestamps
    created_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), server_default=func.now()),
        default_factory=lambda: datetime.now(timezone.utc),
        description="When volunteer was assigned"
    )
    updated_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now()),
        default_factory=lambda: datetime.now(timezone.utc),
        description="Last update timestamp"
    )

    # Relationships
    session: "ActivitySession" = Relationship(back_populates="volunteers")
    student: "Student" = Relationship(back_populates="volunteer_assignments")
    assigned_by: Optional["User"] = Relationship()
    scan_logs: list["VolunteerScanLog"] = Relationship(
        back_populates="session_volunteer",
        sa_relationship_kwargs={"cascade": "all, delete-orphan", "passive_deletes": True}
    )

    @property
    def is_on_shift(self) -> bool:
        """Check if volunteer is currently on shift (has active secret_key)."""
        return self.secret_key is not None and self.shift_started_at is not None

    def __repr__(self) -> str:
        return (
            f"<SessionVolunteer(id={self.id}, session_id={self.session_id}, "
            f"student_id={self.student_id}, on_shift={self.is_on_shift})>"
        )
