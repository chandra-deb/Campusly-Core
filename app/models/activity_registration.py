"""
ActivityRegistration model - Student registrations for activities.
Tracks who registered for which activity, their status, and timestamps.
"""

from datetime import datetime, timezone
from typing import TYPE_CHECKING, Optional
from sqlmodel import SQLModel, Field, Relationship, UniqueConstraint, Index, Column, func
from sqlalchemy import Integer, String, ForeignKey, DateTime, ForeignKeyConstraint
from sqlalchemy.dialects.postgresql import JSONB
from app.models.enums import RegistrationStatus

if TYPE_CHECKING:
    from app.models.student import Student
    from app.models.activity import Activity
    from app.models.registration_track import RegistrationTrack
    from app.models.user import User


class ActivityRegistration(SQLModel, table=True):
    """
    A student's registration for an activity.
    Tracks registration status, timestamps, and cancellation info.
    
    Lifecycle per ERD:
    REGISTERED → WITHDRAWN (student withdraws voluntarily)
    REGISTERED → CANCELLED (cancelled by admin/president)
    
    Example:
    - Student 123 registers for Activity "Hackathon 2025"
    - Status: REGISTERED
    - Registered at: 2025-01-10
    - Activity runs: 2025-01-20 to 2025-01-22
    - Student can withdraw or be cancelled
    """
    __tablename__ = "activity_registrations" # type: ignore
    __table_args__ = (
        # Composite unique constraint: one student can only register once per activity
        UniqueConstraint("activity_id", "student_id", name="uq_activity_student"),
        ForeignKeyConstraint(
            ["activity_id", "track_id"],
            ["registration_tracks.activity_id", "registration_tracks.id"],
            name="fk_activity_registrations_activity_track",
            ondelete="RESTRICT",
        ),
        # Performance index for registration queries
        Index("idx_registrations_activity_student_status", "activity_id", "student_id", "status"),
        Index("idx_registrations_student_status", "student_id", "status"),
        Index("idx_registrations_activity_status", "activity_id", "status"),
        Index("idx_registrations_activity_track_status", "activity_id", "track_id", "status"),
        Index("idx_registrations_pending_track", "track_id", "status", "registered_at"),
    )
    
    # Primary Key
    id: Optional[int] = Field(default=None, primary_key=True)
    
    # Foreign Keys
    student_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("students.id", ondelete="CASCADE"),
            index=True,
            nullable=False
        )
    )
    
    activity_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("activities.id", ondelete="RESTRICT"),
            index=True,
            nullable=False
        )
    )

    track_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("registration_tracks.id", ondelete="RESTRICT"),
            index=True,
            nullable=False,
        )
    )
    
    # Registration Info
    status: RegistrationStatus = Field(
        default=RegistrationStatus.REGISTERED, 
        index=True,
        sa_column_kwargs={"nullable": False}
    )
    
    # Timestamps
    registered_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), server_default=func.now()),
        default_factory=lambda: datetime.now(timezone.utc)
    )
    withdrawn_at: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True)
    )  # When student withdrew
    cancelled_at: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True)
    )  # When cancelled by admin/president
    
    # Track who cancelled (admin/president) - SET NULL on delete
    cancelled_by: Optional[str] = Field(
        default=None,
        sa_column=Column(
            String,
            ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True
        )
    )
    
    # Cancellation reason
    cancellation_reason: Optional[str] = Field(default=None, max_length=500)

    # Questionnaire answers snapshot (JSONB)
    questionnaire_answers: Optional[dict] = Field(
        default=None,
        sa_column=Column(JSONB, nullable=True),
    )
    questionnaire_submitted_at: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    questionnaire_updated_at: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )

    # Approval/review metadata
    reviewed_by: Optional[str] = Field(
        default=None,
        sa_column=Column(
            String,
            ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    reviewed_at: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    review_note: Optional[str] = Field(default=None, max_length=1000)
    
    # Priority Registration
    # Cached at registration time - True if student's department was in activity's priority_departments
    # This snapshot prevents gaming by changing department after registration
    is_priority: bool = Field(default=False)
    
    # Member Invite Link
    # True if registration used org member invite link for priority access
    used_member_invite: bool = Field(
        default=False,
        description="Whether registration used org member invite link"
    )
    
    # Relationships
    student: Optional["Student"] = Relationship(back_populates="registrations")
    activity: Optional["Activity"] = Relationship(back_populates="registrations")
    track: Optional["RegistrationTrack"] = Relationship(
        back_populates="registrations",
        sa_relationship_kwargs={"foreign_keys": "[ActivityRegistration.track_id]"},
    )
    cancelled_by_user: Optional["User"] = Relationship(
        sa_relationship_kwargs={
            "foreign_keys": "[ActivityRegistration.cancelled_by]",
            "lazy": "joined"
        }
    )
    reviewed_by_user: Optional["User"] = Relationship(
        sa_relationship_kwargs={
            "foreign_keys": "[ActivityRegistration.reviewed_by]",
            "lazy": "joined",
        }
    )
    
    def __repr__(self) -> str:
        return (
            f"<ActivityRegistration(id={self.id}, student_id={self.student_id}, "
            f"activity_id={self.activity_id}, track_id={self.track_id}, status={self.status.value})>"
        )
