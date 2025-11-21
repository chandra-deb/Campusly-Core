# """
# AttendanceCheck model - Individual QR scan records.
# Records when a student successfully scans a QR code at an attendance window.
# """
# from __future__ import annotations

# from datetime import datetime
# from typing import TYPE_CHECKING
# from sqlmodel import SQLModel, Field, Relationship, Index

# if TYPE_CHECKING:
#     from app.models.student import Student
#     from app.models.activity import Activity
#     from app.models.attendance_window import AttendanceWindow


# class AttendanceCheck(SQLModel, table=True):
#     """
#     A single QR scan record.
#     Tracks when a student scanned which window.
    
#     Example:
#     Student ID 123 scans Window 1 of Session 1:
#     - student_id: "123"
#     - window_id: "window_1"
#     - checked_in_at: 2025-01-15 09:15:00
#     - is_valid: True
    
#     Multiple checks from same student for same window = INVALID (duplicate check)
#     """
#     __tablename__ = "attendance_checks" # type: ignore
#     __table_args__ = (
#         # Composite unique constraint: One check per student per window
#         Index("idx_checks_unique_student_window", "student_id", "window_id", unique=True),
#         # Query performance indexes
#         Index("idx_checks_student", "student_id"),
#         Index("idx_checks_window", "window_id"),
#         Index("idx_checks_activity", "activity_id"),  # For analytics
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
    
#     window_id: str = Field(
#         foreign_key="attendance_windows.id",
#         index=True,
#     )
    
#     # Check Details
#     checked_in_at: datetime = Field(default_factory=datetime.utcnow)  # When QR was scanned
#     is_valid: bool = Field(default=True)  # Can be invalidated if duplicate/fraud detected
    
#     # Metadata (optional - for analytics/debugging)
#     scanned_from_ip: str | None = Field(default=None, max_length=45)  # IPv4 or IPv6
#     user_agent: str | None = Field(default=None, max_length=500)
    
#     # Relationships
#     # student: "Student" = Relationship(back_populates="attendance_checks")
#     # activity: "Activity" = Relationship()
#     # window: "AttendanceWindow" = Relationship(back_populates="attendance_checks")
    
#     def __repr__(self) -> str:
#         return f"<AttendanceCheck(id={self.id}, student_id={self.student_id}, window_id={self.window_id}, valid={self.is_valid})>"
