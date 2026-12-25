"""
OrganizationRole model - Assigns students roles within organizations.
Key model for RBAC - determines who is president of which org.
"""

from datetime import datetime, timezone
from typing import TYPE_CHECKING, Optional
from sqlmodel import SQLModel, Field, Relationship, Index, Column, func
import sqlalchemy as sa
from sqlalchemy import Integer, String, ForeignKey, DateTime
from app.models.enums import OrgRole

if TYPE_CHECKING:
    from app.models.student import Student
    from app.models.organization import Organization
    from app.models.user import User


class OrganizationRole(SQLModel, table=True):
    """
    Assigns roles to students within organizations.
    Used for RBAC - checking if student is president, etc.
    
    Example:
    Student ID 123 is assigned PRESIDENT role in Organization ID 5
    by Admin (User ID 999)
    """
    __tablename__ = "organization_roles"  # type: ignore
    __table_args__ = (
        # Composite index for permission checks
        Index("idx_org_roles_student_org_active", "student_id", "org_id", "is_active"),
        Index("idx_org_roles_org_role_active", "org_id", "role", "is_active"),
        Index(
            "uq_org_roles_active_student_role",
            "org_id",
            "student_id",
            "role",
            "is_acting",
            unique=True,
            postgresql_where=sa.text("is_active = TRUE"),
        ),
    )
    
    # Primary Key
    id: Optional[int] = Field(default=None, primary_key=True)
    
    # Foreign Keys
    student_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("students.id", ondelete="CASCADE"),
            index=True,
            nullable=False
        ),
        description="Student assigned this role"
    )
    org_id: int = Field(
        foreign_key="organizations.id",
        index=True,
        description="Organization the role is in"
    )
    assigned_by: Optional[str] = Field(
        default=None,
        sa_column=Column(
            String,
            ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True
        ),
        description="User (admin) who assigned this role"
    )
    
    # Role Info
    role: OrgRole = Field(
        description="Role type (PRESIDENT, MEMBER; legacy VICE_PRESIDENT enum value retained in DB)"
    )
    is_acting: bool = Field(
        default=False,
        description="Whether this PRESIDENT role is a temporary acting delegation"
    )
    display_title: Optional[str] = Field(
        default=None,
        sa_column=Column(String(64), nullable=True),
        description="Optional purely cosmetic display title within the organization"
    )
    
    # Timestamps
    assigned_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), server_default=func.now()),
        default_factory=lambda: datetime.now(timezone.utc),
        description="When role was assigned"
    )
    
    # Status
    is_active: bool = Field(
        default=True,
        description="Whether role is currently active"
    )
    deactivated_at: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
        description="When role was deactivated"
    )
    
    # Relationships
    student: "Student" = Relationship(back_populates="organization_roles")
    organization: "Organization" = Relationship(back_populates="roles")
    assigned_by_user: Optional["User"] = Relationship(
        sa_relationship_kwargs={
            "foreign_keys": "[OrganizationRole.assigned_by]",
            "lazy": "joined"
        }
    )
    
    def __repr__(self) -> str:
        return f"<OrganizationRole(id={self.id}, student_id={self.student_id}, org_id={self.org_id}, role={self.role.value}, active={self.is_active})>"
