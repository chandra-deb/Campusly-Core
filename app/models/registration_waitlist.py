"""
RegistrationWaitlist model - Waitlist queue when activities are full.
Manages queue position and auto-promotion when spots open.
"""

from datetime import datetime, timezone
from typing import TYPE_CHECKING, Optional
from sqlmodel import SQLModel, Field, Relationship, Index, Column, func
from sqlalchemy import Integer, ForeignKey, DateTime, ForeignKeyConstraint
from app.models.enums import WaitlistStatus

if TYPE_CHECKING:
    from app.models.student import Student
    from app.models.activity import Activity
    from app.models.registration_track import RegistrationTrack


class RegistrationWaitlist(SQLModel, table=True):
    """
    Waitlist entry for students when activity is at max capacity.
    FIFO queue - first come, first served.
    
    Lifecycle:
    WAITING → PROMOTED (when spot opens, auto-promote next in queue)
    WAITING → CANCELLED (student cancels waitlist request)
    WAITING → EXPIRED (registration period closes)
    
    Example:
    Activity "AI Workshop" has max 30 participants.
    Student 123 tries to register when 30/30 full:
    - Joins waitlist (joined_at timestamp recorded)
    - Student 456 cancels their registration
    - System auto-promotes Student 123 (earliest joined_at) → creates ActivityRegistration
    - Student 123 removed from waitlist (promoted)
    
    Position is calculated dynamically based on joined_at ordering (FIFO).
    """
    __tablename__ = "registration_waitlist"  # type: ignore
    __table_args__ = (
        ForeignKeyConstraint(
            ["activity_id", "track_id"],
            ["registration_tracks.activity_id", "registration_tracks.id"],
            name="fk_registration_waitlist_activity_track",
            ondelete="RESTRICT",
        ),
        # Composite unique constraint: One waitlist entry per student per activity
        Index("idx_waitlist_activity_student", "activity_id", "student_id", unique=True),
        # Query performance index for FIFO ordering
        Index("idx_waitlist_activity_joined", "activity_id", "joined_at"),
        Index("idx_waitlist_activity_track_joined", "activity_id", "track_id", "joined_at"),
    )
    
    # Primary Key
    id: Optional[int] = Field(default=None, primary_key=True)
    
    # Foreign Keys
    activity_id: int = Field(
        foreign_key="activities.id",
        index=True,
        description="Activity this waitlist entry is for"
    )

    track_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("registration_tracks.id", ondelete="RESTRICT"),
            index=True,
            nullable=False
        ),
        description="Track this waitlist entry belongs to"
    )
    
    student_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("students.id", ondelete="CASCADE"),
            index=True,
            nullable=False
        ),
        description="Student on the waitlist"
    )
    
    # Timestamps
    joined_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), server_default=func.now()),
        default_factory=lambda: datetime.now(timezone.utc),
        description="When student joined waitlist (for FIFO ordering)"
    )
    promoted_at: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
        description="When moved to confirmed registration"
    )
    
    # Status
    status: WaitlistStatus = Field(
        default=WaitlistStatus.WAITING,
        description="Current status (WAITING, PROMOTED, EXPIRED, CANCELLED)"
    )
    
    # Relationships
    activity: "Activity" = Relationship(back_populates="waitlist_entries")
    student: "Student" = Relationship(back_populates="waitlist_entries")
    track: "RegistrationTrack" = Relationship(
        back_populates="waitlist_entries",
        sa_relationship_kwargs={"foreign_keys": "[RegistrationWaitlist.track_id]"},
    )
    
    def __repr__(self) -> str:
        return f"<RegistrationWaitlist(id={self.id}, student_id={self.student_id}, activity_id={self.activity_id}, joined_at={self.joined_at}, status={self.status.value})>"
