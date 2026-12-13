"""
Venue model - reusable check-in locations.

Venues are either campus-wide (org_id = NULL, admin managed) or owned by a
single organization (president managed). A president captures the coordinates
on a phone while standing at the venue; the coordinates are WGS-84.
"""

from datetime import datetime, timezone
from typing import TYPE_CHECKING, Optional

from sqlmodel import SQLModel, Field, Relationship, Column, func
from sqlalchemy import Double, Integer, String, ForeignKey, DateTime, Boolean, CheckConstraint, Index

if TYPE_CHECKING:
    from app.models.organization import Organization
    from app.models.user import User
    from app.models.activity_session import ActivitySession


class Venue(SQLModel, table=True):
    """A named location with a WGS-84 center and a default check-in radius."""

    __tablename__ = "venues"  # type: ignore
    __table_args__ = (
        CheckConstraint("default_radius_m >= 10 AND default_radius_m <= 500", name="ck_venue_radius"),
        Index("idx_venues_org_active", "org_id", "is_active"),
    )

    id: Optional[int] = Field(default=None, primary_key=True)

    name: str = Field(max_length=100, index=True)

    latitude: float = Field(sa_column=Column(Double, nullable=False))
    longitude: float = Field(sa_column=Column(Double, nullable=False))
    default_radius_m: int = Field(default=75, sa_column=Column(Integer, nullable=False, server_default="75"))

    # NULL = campus-wide venue, managed by admins only.
    org_id: Optional[int] = Field(
        default=None,
        sa_column=Column(
            Integer,
            ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=True,
            index=True,
        ),
    )
    is_active: bool = Field(default=True, sa_column=Column(Boolean, nullable=False, server_default="true"))

    created_by: Optional[str] = Field(
        default=None,
        sa_column=Column(String, ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
    )
    updated_by: Optional[str] = Field(
        default=None,
        sa_column=Column(String, ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
    )
    created_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), server_default=func.now()),
        default_factory=lambda: datetime.now(timezone.utc),
    )
    updated_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), server_default=func.now()),
        default_factory=lambda: datetime.now(timezone.utc),
    )

    organization: Optional["Organization"] = Relationship()
    creator: Optional["User"] = Relationship(
        sa_relationship_kwargs={"foreign_keys": "[Venue.created_by]"}
    )
    editor: Optional["User"] = Relationship(
        sa_relationship_kwargs={"foreign_keys": "[Venue.updated_by]"}
    )

    def __repr__(self) -> str:
        return f"<Venue(id={self.id}, name={self.name}, org_id={self.org_id})>"
