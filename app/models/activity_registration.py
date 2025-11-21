# """
# ActivityRegistration model - Student registrations for activities.
# Tracks who registered for which activity, their status, and timestamps.
# """
# from __future__ import annotations

# from datetime import datetime
# from typing import TYPE_CHECKING, Optional
# from sqlmodel import SQLModel, Field, Relationship, Index
# from app.models.enums import RegistrationStatus

# if TYPE_CHECKING:
#     from app.models.student import Student
#     from app.models.activity import Activity
#     from app.models.user import User


# class ActivityRegistration(SQLModel, table=True):
#     """
#     A student's registration for an activity.
#     Tracks registration status, timestamps, and completion.
    
#     Lifecycle:
#     PENDING → CONFIRMED (when payment/approval happens, if needed)
#     CONFIRMED → COMPLETED (when activity ends and student fulfilled requirements)
#     CONFIRMED → CANCELLED (student withdraws)
    
#     Example:
#     - Student 123 registers for Activity "Hackathon 2025"
#     - Status: CONFIRMED
#     - Registered at: 2025-01-10
#     - Activity runs: 2025-01-20 to 2025-01-22
#     - Student attends all days → Status becomes COMPLETED
#     """
    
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
    
#     # Registration Info
#     status: RegistrationStatus = Field(default=RegistrationStatus.PENDING, index=True)
    
#     # Timestamps
#     registered_at: datetime = Field(default_factory=datetime.utcnow)
#     confirmed_at: datetime | None = Field(default=None)  # When moved to CONFIRMED
#     cancelled_at: datetime | None = Field(default=None)  # If student withdraws
#     completed_at: datetime | None = Field(default=None)  # When activity ends successfully
    
#     # Optional: Track who confirmed (admin/president)
#     confirmed_by: str | None = Field(
#         default=None,
#         foreign_key="users.id",
#     )
    
#     # Optional: Cancellation reason
#     cancellation_reason: str | None = Field(default=None, max_length=500)
    
    # Relationships
    # student: "Student" = Relationship(back_populates="registrations")
    # activity: "Activity" = Relationship(back_populates="registrations")
    # confirmed_by_user: Optional["User"] = None
    
#     def __repr__(self) -> str:
#         return f"<ActivityRegistration(id={self.id}, student_id={self.student_id}, activity_id={self.activity_id}, status={self.status.value})>"
