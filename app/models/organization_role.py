"""
OrganizationRole model - Assigns students roles within organizations.
Key model for RBAC - determines who is president of which org.
"""

from sqlmodel import SQLModel, Field  
from app.models.enums import OrgRole
from app.utils import TimestampMixin


class OrganizationRole(TimestampMixin, SQLModel, table=True):
    """
    Assigns roles to students within organizations.
    Used for RBAC - checking if student is president, etc.
    """
    
    # Primary Key
    id: int | None = Field(default=None, primary_key=True)    

    # Foreign Keys
    student_id: int = Field(foreign_key="student.id", index=True)
    org_id: int = Field(foreign_key="organization.id", index=True)
    assigned_by: str = Field(foreign_key="user.id", index=True)
    
    # Role Info
    role: OrgRole = Field(nullable=False, default=OrgRole.MEMBER)
    
    # Status
    is_active: bool = Field(default=True, index=True)
    
    # Relationships
    # student: "Student" = Relationship(back_populates="organization_roles")
    # organization: "Organization" = Relationship(back_populates="roles")
    # assigner: "User" = Relationship()
    
    def __repr__(self) -> str:
        return f"<OrganizationRole(student_id={self.student_id}, org_id={self.org_id}, role={self.role}, active={self.is_active})>"
