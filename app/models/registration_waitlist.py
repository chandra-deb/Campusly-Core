# """
# RegistrationWaitlist model - Waitlist queue when activities are full.
# Manages queue position and auto-promotion when spots open.
# """
# from __future__ import annotations

# from datetime import datetime
# from typing import TYPE_CHECKING
# from sqlmodel import SQLModel, Field, Relationship, Index
# from app.models.enums import WaitlistStatus

# if TYPE_CHECKING:
#     from app.models.student import Student
#     from app.models.activity import Activity


# class RegistrationWaitlist(SQLModel, table=True):
#     """
#     Waitlist entry for students when activity is at max capacity.
#     FIFO queue - first come, first served.
    
#     Lifecycle:
#     WAITING → PROMOTED (when spot opens, auto-promote next in queue)
#     WAITING → CANCELLED (student cancels waitlist request)
#     WAITING → EXPIRED (registration period closes)
    
#     Example:
#     Activity "AI Workshop" has max 30 participants.
#     Student 123 tries to register when 30/30 full:
#     - Joins waitlist at position 1
#     - Student 456 cancels their registration
#     - System auto-promotes Student 123 → creates ActivityRegistration
#     - Student 123 removed from waitlist (promoted)
#     """
#     __tablename__ = "registration_waitlists" # type: ignore
#     __table_args__ = (
#         # Composite unique constraint: One waitlist entry per student per activity
#         Index("idx_waitlist_unique_student_activity", "student_id", "activity_id", unique=True),
#         # Query performance indexes
#         Index("idx_waitlist_activity_position", "activity_id", "queue_position"),
#         Index("idx_waitlist_student", "student_id"),
#         Index("idx_waitlist_status", "status"),
#     )
    
#     # Primary Key
#     id: str = Field(primary_key=True)
    
#     # Foreign Keys
#     student_id: str = Field(
#         foreign_key="students.id",
#         index=True,
#     )
    
#     activity_id: str = Field(
#         foreign_key="activities.id",
#         index=True,
#     )
    
#     # Waitlist Info
#     queue_position: int = Field(ge=1)  # Position in queue (1 = next to be promoted)
#     status: WaitlistStatus = Field(default=WaitlistStatus.WAITING, index=True)
    
#     # Timestamps
#     joined_at: datetime = Field(default_factory=datetime.utcnow, index=True)  # For FIFO ordering
#     promoted_at: datetime | None = Field(default=None)  # When moved to confirmed registration
#     cancelled_at: datetime | None = Field(default=None)  # If student cancels waitlist
#     expired_at: datetime | None = Field(default=None)  # If registration closes before promotion
    
#     # Optional: Notification tracking
#     notified_of_promotion: bool = Field(default=False)  # Email/SMS sent?
#     notification_sent_at: datetime | None = Field(default=None)
    
#     # Relationships
#     # student: "Student" = Relationship(back_populates="waitlist_entries")
#     # activity: "Activity" = Relationship(back_populates="waitlist_entries")
    
#     def __repr__(self) -> str:
#         return f"<RegistrationWaitlist(id={self.id}, student_id={self.student_id}, activity_id={self.activity_id}, position={self.queue_position}, status={self.status.value})>"
