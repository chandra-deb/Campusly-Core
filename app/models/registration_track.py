"""
RegistrationTrack model - Per-activity registration tracks.

Each track can define independent capacity, approval policy,
and questionnaire schema (JSONB).
"""

from datetime import datetime, timezone
from typing import TYPE_CHECKING, Optional

from sqlmodel import SQLModel, Field, Relationship, Column, Index, UniqueConstraint, func
from sqlalchemy import Integer, DateTime, String, ForeignKey
from sqlalchemy.dialects.postgresql import JSONB


if TYPE_CHECKING:
    from app.models.activity import Activity
    from app.models.activity_registration import ActivityRegistration
    from app.models.registration_waitlist import RegistrationWaitlist
    from app.models.team import Team


class RegistrationTrack(SQLModel, table=True):
    """
    Registration track for an activity.

    Example:
    - General Admission (no approval)
    - Volunteer Application (requires approval)
    - Competition Participant (requires approval)
    """

    __tablename__ = "registration_tracks"  # type: ignore
    __table_args__ = (
        UniqueConstraint("activity_id", "name", name="uq_registration_tracks_activity_name"),
        Index("idx_registration_tracks_activity_order", "activity_id", "display_order"),
        Index("idx_registration_tracks_activity_active", "activity_id", "is_active"),
    )

    id: Optional[int] = Field(default=None, primary_key=True)

    activity_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("activities.id", ondelete="CASCADE"),
            index=True,
            nullable=False,
        )
    )

    name: str = Field(max_length=100)
    description: Optional[str] = Field(default=None, max_length=1000)
    display_order: int = Field(default=1)
    is_active: bool = Field(default=True)

    # Track-specific registration policy
    requires_approval: bool = Field(default=False)
    max_participants: Optional[int] = Field(default=None)
    has_waitlist: bool = Field(default=False)
    waitlist_max: Optional[int] = Field(default=None)

    # President-defined questionnaire template
    # Example: {"questions": [{"id": "q1", "type": "text", ...}]}
    questionnaire_schema: dict = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )

    # Team-mode registration settings
    team_mode_enabled: bool = Field(default=False)
    team_size_min: Optional[int] = Field(default=None)
    team_size_max: Optional[int] = Field(default=None)
    team_questions_schema: dict = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    member_questions_schema: dict = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )

    created_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), server_default=func.now()),
        default_factory=lambda: datetime.now(timezone.utc),
    )
    updated_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), server_default=func.now()),
        default_factory=lambda: datetime.now(timezone.utc),
    )

    activity: Optional["Activity"] = Relationship(back_populates="registration_tracks")
    registrations: list["ActivityRegistration"] = Relationship(back_populates="track")
    waitlist_entries: list["RegistrationWaitlist"] = Relationship(back_populates="track")
    teams: list["Team"] = Relationship(back_populates="track")

    def __repr__(self) -> str:
        return (
            f"<RegistrationTrack(id={self.id}, activity_id={self.activity_id}, "
            f"name={self.name}, requires_approval={self.requires_approval})>"
        )
