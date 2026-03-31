"""
Organization model - Student organizations managed by university.
"""

from datetime import datetime, timezone
from typing import TYPE_CHECKING, Optional
from sqlmodel import SQLModel, Field, Relationship, Index, Column, func
from sqlalchemy import String, ForeignKey, DateTime

if TYPE_CHECKING:
    from app.models.user import User
    from app.models.organization_role import OrganizationRole
    from app.models.activity import Activity


DEFAULT_ORGANIZATION_LOGO_URL = "https://encrypted-tbn0.gstatic.com/images?q=tbn:ANd9GcTztPWp7_oGPyUJzDPtESQqkuxTK4o2DuwdhQ&s"

class Organization(SQLModel, table=True):
    """
    Student organization (e.g., Tech Club, Business Society).
    Created and managed by university admins.
    """
    __tablename__ = "organizations"  # type: ignore
    __table_args__ = (
        Index("idx_organizations_name", "name", unique=True),
    )
    
    # Primary Key
    id: Optional[int] = Field(default=None, primary_key=True)

    # Organization Info
    name: str = Field(
        unique=True,
        index=True,
        min_length=3,
        max_length=64,
        description="Unique organization name"
    )
    description: Optional[str] = Field(
        default=None,
        description="Organization description"
    )
    logo_url: Optional[str] = Field(
        default=DEFAULT_ORGANIZATION_LOGO_URL,
        max_length=500,
        description="Public URL for organization logo"
    )
    
    # Foreign Keys
    created_by: Optional[str] = Field(
        default=None,
        sa_column=Column(
            String,
            ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True
        ),
        description="User (admin) who created this organization"
    )
    
    # Timestamps
    created_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), server_default=func.now()),
        default_factory=lambda: datetime.now(timezone.utc),
        description="When organization was created"
    )
    
    # Status
    is_active: bool = Field(
        default=True,
        description="Whether organization is currently active"
    )
    
    
    # Relationships
    created_by_user: Optional["User"] = Relationship(
        sa_relationship_kwargs={
            "foreign_keys": "[Organization.created_by]",
            "lazy": "joined",
            "overlaps": "created_organizations"  # Tells SQLAlchemy this is bidirectional with User.created_organizations
        }
    )
    roles: list["OrganizationRole"] = Relationship(back_populates="organization")
    activities: list["Activity"] = Relationship(back_populates="organization")
    
    def __repr__(self) -> str:
        return f"<Organization(id={self.id}, name={self.name}, active={self.is_active})>"
