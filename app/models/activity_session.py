"""
ActivitySession model - Represents individual days/sessions within an activity.
"""

from datetime import datetime, date, timezone
from typing import TYPE_CHECKING, Optional
from sqlmodel import SQLModel, Field, Relationship, Column, func
from sqlalchemy import Integer, String, Double, ForeignKey, DateTime, CheckConstraint
from app.models.enums import SessionStatus

if TYPE_CHECKING:
    from app.models.activity import Activity
    from app.models.attendance_window import AttendanceWindow
    from app.models.session_volunteer import SessionVolunteer
    from app.models.venue import Venue
    from app.models.user import User


class ActivitySession(SQLModel, table=True):
    """
    Individual session/day within a multi-day activity.
    Even single-day activities have one session.
    """
    __tablename__ = "activity_sessions" # type: ignore
    __table_args__ = (
        CheckConstraint(
            "geofence_mode IN ('OFF', 'ADVISORY', 'ENFORCED')",
            name="ck_activity_session_geofence_mode",
        ),
        CheckConstraint(
            "(geofence_mode = 'OFF') OR "
            "(latitude IS NOT NULL AND longitude IS NOT NULL AND radius_m >= 10 AND radius_m <= 500)",
            name="ck_activity_session_geofence_fields",
        ),
    )
    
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
    location: Optional[str] = Field(default=None, max_length=500)  # Human-readable label

    # Check-in geofence. Coordinates are WGS-84; values are copied from a venue
    # so a later venue edit does not move already-configured or live sessions.
    venue_id: Optional[int] = Field(
        default=None,
        sa_column=Column(
            Integer,
            ForeignKey("venues.id", ondelete="SET NULL"),
            nullable=True,
            index=True,
        ),
    )
    geofence_mode: str = Field(
        default="OFF",
        sa_column=Column(String(10), nullable=False, server_default="OFF"),
    )
    latitude: Optional[float] = Field(default=None, sa_column=Column(Double, nullable=True))
    longitude: Optional[float] = Field(default=None, sa_column=Column(Double, nullable=True))
    radius_m: Optional[int] = Field(default=None, sa_column=Column(Integer, nullable=True))
    geofence_updated_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )
    geofence_updated_by: Optional[str] = Field(
        default=None,
        sa_column=Column(String, ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
    )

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
