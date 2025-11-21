# """
# ActivitySession model - Represents individual days/sessions within an activity.
# """
# from __future__ import annotations

# from datetime import datetime, date
# from typing import TYPE_CHECKING
# from sqlmodel import SQLModel, Field, Relationship, Index
# from app.models.enums import SessionStatus

# if TYPE_CHECKING:
#     from app.models.activity import Activity
#     from app.models.attendance_window import AttendanceWindow


# class ActivitySession(SQLModel, table=True):
#     """
#     Individual session/day within a multi-day activity.
#     Even single-day activities have one session.
#     """
#     __tablename__ = "activity_sessions" # type: ignore
#     __table_args__ = (
#         # Index for loading sessions by activity
#         Index("idx_sessions_activity_number", "activity_id", "session_number"),
#     )
    
#     # Primary Key
#     id: str = Field(primary_key=True)
    
#     # Foreign Keys
#     activity_id: str = Field(
#         foreign_key="activities.id",
#         index=True,
#     )
    
#     # Session Info
#     session_number: int = Field(ge=1)  # 1, 2, 3, ... (sequential)
#     session_date: date = Field(index=True)
#     total_windows: int = Field(ge=1)  # How many QR windows required for this session
    
#     # Status
#     status: SessionStatus = Field(
#         default=SessionStatus.SCHEDULED,
#         sa_column_kwargs={"nullable": False}
#     )
    
#     # Timestamps
#     created_at: datetime = Field(default_factory=datetime.utcnow)
    
    # Relationships
    # activity: "Activity" = Relationship(back_populates="sessions")
    attendance_windows: list["AttendanceWindow"] = []
    
#     def __repr__(self) -> str:
#         return f"<ActivitySession(id={self.id}, activity_id={self.activity_id}, session_number={self.session_number}, date={self.session_date})>"
