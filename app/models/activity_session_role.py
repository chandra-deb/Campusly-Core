"""
ActivitySessionRole model - Explicit per-session role eligibility join table.
Used when ActivitySession.applies_to_all_roles is False to specify which cluster
activities (Host and/or linked child roles) are eligible to attend a session.
"""

from datetime import datetime, timezone
from typing import TYPE_CHECKING, Optional
from sqlmodel import SQLModel, Field, Relationship, Index, Column, func
from sqlalchemy import DateTime, ForeignKey, Integer

if TYPE_CHECKING:
    from app.models.activity_session import ActivitySession


class ActivitySessionRole(SQLModel, table=True):
    """Explicit session-to-role eligibility mapping for clustered activities."""

    __tablename__ = "activity_session_roles"  # type: ignore
    __table_args__ = (
        Index("idx_asr_activity_id", "activity_id"),
    )

    session_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("activity_sessions.id", ondelete="CASCADE"),
            primary_key=True,
            nullable=False,
        )
    )
    activity_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("activities.id", ondelete="CASCADE"),
            primary_key=True,
            nullable=False,
        )
    )
    created_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), nullable=False, server_default=func.now()),
        default_factory=lambda: datetime.now(timezone.utc),
    )

    session: Optional["ActivitySession"] = Relationship(back_populates="role_links")

    def __repr__(self) -> str:
        return (
            f"<ActivitySessionRole(session_id={self.session_id}, "
            f"activity_id={self.activity_id})>"
        )
