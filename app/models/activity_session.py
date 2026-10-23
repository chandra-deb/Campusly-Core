"""
ActivitySession model - Represents individual days/sessions within an activity.
"""

from datetime import datetime, date, timezone
from typing import TYPE_CHECKING, Optional
from sqlmodel import SQLModel, Field, Relationship, Column, func
from sqlalchemy import Integer, ForeignKey, DateTime
from app.models.enums import SessionStatus

if TYPE_CHECKING:
    from app.models.activity import Activity
    from app.models.attendance_window import AttendanceWindow
    from app.models.session_volunteer import SessionVolunteer


class ActivitySession(SQLModel, table=True):
    """
    Individual session/day within a multi-day activity.
    Even single-day activities have one session.
    """
    __tablename__ = "activity_sessions" # type: ignore
    
    # Primary Key
    id: Optional[int] = Field(default=None, primary_key=True)
    
    # Foreign Keys
    activity_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("activities.id", ondelete="CASCADE"),
            index=True,
            nullable=False
        )
    )
    
    # Session Info
    session_number: int = Field(ge=1)  # 1, 2, 3, ... (sequential)
    session_date: date = Field(index=True)
    location: Optional[str] = Field(default=None, max_length=500)  # Where this session takes place
    start_time: datetime = Field(
        description="When session starts (UTC)",
        sa_column=Column(DateTime(timezone=True))
    )
    end_time: datetime = Field(
        description="When session ends (UTC)",
        sa_column=Column(DateTime(timezone=True))
    )
    
    # Status
    status: SessionStatus = Field(
        default=SessionStatus.SCHEDULED,
        sa_column_kwargs={"nullable": False}
    )
    
    # Timestamps
    created_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), server_default=func.now()),
        default_factory=lambda: datetime.now(timezone.utc)
    )
    
    # Relationships
    activity: Optional["Activity"] = Relationship(back_populates="sessions")
    attendance_windows: list["AttendanceWindow"] = Relationship(
        back_populates="session",
        sa_relationship_kwargs={
            "cascade": "all, delete-orphan",
            "passive_deletes": True,
        },
    )
    volunteers: list["SessionVolunteer"] = Relationship(
        back_populates="session",
        sa_relationship_kwargs={
            "cascade": "all, delete-orphan",
            "passive_deletes": True,
        },
    )
    
    def __repr__(self) -> str:
        return f"<ActivitySession(id={self.id}, activity_id={self.activity_id}, session_number={self.session_number}, date={self.session_date})>"
