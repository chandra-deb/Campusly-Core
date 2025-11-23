"""
OrganizationRole model - Assigns students roles within organizations.
Key model for RBAC - determines who is president of which org.
"""
from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Optional
from sqlmodel import SQLModel, Field, Relationship, Index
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
    )
    
    # Primary Key
    id: Optional[int] = Field(default=None, primary_key=True)
    
    # Foreign Keys
    student_id: int = Field(
        foreign_key="students.id",
        sa_column_kwargs={"ondelete": "CASCADE"},
        index=True,
        description="Student assigned this role"
    )
    org_id: int = Field(
        foreign_key="organizations.id",
        index=True,
        description="Organization the role is in"
    )
    assigned_by: Optional[str] = Field(
        default=None,
        foreign_key="users.id",
        sa_column_kwargs={"ondelete": "SET NULL"},
        description="User (admin) who assigned this role"
    )
    
    # Role Info
    role: OrgRole = Field(
        description="Role type (PRESIDENT, VICE_PRESIDENT, MEMBER)"
    )
    
    # Timestamps
    assigned_at: datetime = Field(
        default_factory=datetime.utcnow,
        description="When role was assigned"
    )
    
    # Status
    is_active: bool = Field(
        default=True,
        description="Whether role is currently active"
    )
    deactivated_at: Optional[datetime] = Field(
        default=None,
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
