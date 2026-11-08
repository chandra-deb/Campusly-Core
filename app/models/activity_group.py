"""
ActivityGroup model - implicit grouping of related activities.

A group lets presidents link independently created activities (e.g. the
"Participants" and "Audience" activities of one event) for management
navigation only. It carries no registration, attendance, or award behavior.

Rules:
- A group belongs to exactly one organization (`org_id` is immutable).
- Every member activity must belong to that same organization.
- Membership is changed ONLY through RelatedActivityService, which locks the
  activity rows and re-checks these invariants.
- Singleton and empty groups are retained; they grant no behavior or access.
"""
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Optional
from sqlmodel import SQLModel, Field, Relationship, Column, func
from sqlalchemy import Integer, String, ForeignKey, DateTime

if TYPE_CHECKING:
    from app.models.activity import Activity


class ActivityGroup(SQLModel, table=True):
    """A set of related activities owned by a single organization."""
    __tablename__ = "activity_groups"  # type: ignore

    id: Optional[int] = Field(default=None, primary_key=True)

    org_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("organizations.id", ondelete="RESTRICT"),
            index=True,
            nullable=False,
        )
    )

    # Provenance only - NOT an ownership rule. Management rights come from the
    # organization's active president or the admin override.
    created_by: Optional[str] = Field(
        default=None,
        sa_column=Column(
            String,
            ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )

    created_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), server_default=func.now()),
        default_factory=lambda: datetime.now(timezone.utc),
    )

    activities: list["Activity"] = Relationship(back_populates="group")

    def __repr__(self) -> str:
        return f"<ActivityGroup(id={self.id}, org_id={self.org_id})>"
