# """
# AttendanceWindow model - QR code scanning windows within a session.
# Multiple windows per session prevent cheating (e.g., check-in, mid-event, check-out).
# """
# from __future__ import annotations

# from datetime import datetime
# from typing import TYPE_CHECKING
# from sqlmodel import SQLModel, Field, Relationship, Index

# if TYPE_CHECKING:
#     from app.models.activity_session import ActivitySession
#     from app.models.attendance_check import AttendanceCheck


# class AttendanceWindow(SQLModel, table=True):
#     """
#     A time window within a session where students can scan QR code.
#     Multiple windows per session enforce actual attendance (anti-cheating).
    
#     Example:
#     Session 1 (Day 1) has 3 windows:
#     - Window 1: 9:00 AM - 9:30 AM (Check-in)
#     - Window 2: 12:00 PM - 12:30 PM (Midday check)
#     - Window 3: 5:00 PM - 5:30 PM (Check-out)
    
#     Student must scan ALL 3 to complete Day 1 attendance.
#     """
#     __tablename__ = "attendance_windows" # type: ignore
#     __table_args__ = (
#         # Indexes for queries
#         Index("idx_windows_session_number", "session_id", "window_number"),
#         Index("idx_windows_qr_token", "qr_token"),  # Fast QR code lookup
#     )
    
#     # Primary Key
#     id: str = Field(primary_key=True)
    
#     # Foreign Keys
#     session_id: str = Field(
#         foreign_key="activity_sessions.id",
#         index=True,
#     )
    
#     # Window Info
#     window_number: int = Field(ge=1)  # 1, 2, 3, ... (order within session)
#     qr_token: str = Field(unique=True, index=True, max_length=255)  # Unique token for this window
    
#     # Time Window
#     opens_at: datetime
#     closes_at: datetime
    
#     # Status
#     is_active: bool = Field(default=True)  # Can be deactivated by president
    
#     # Timestamps
#     created_at: datetime = Field(default_factory=datetime.utcnow)
    
    # Relationships
    # session: "ActivitySession" = Relationship(back_populates="attendance_windows")
    attendance_checks: list["AttendanceCheck"] = []
    
#     def __repr__(self) -> str:
#         return f"<AttendanceWindow(id={self.id}, session_id={self.session_id}, window_number={self.window_number}, active={self.is_active})>"
