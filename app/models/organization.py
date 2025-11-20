"""
Organization model - Student organizations managed by university.
"""
from typing import Optional
from sqlmodel import SQLModel, Field

from app.utils import TimestampMixin 

class Organization(TimestampMixin, SQLModel, table=True):
    """
    Student organization (e.g., Tech Club, Business Society).
    Created and managed by university admins.
    """
    
    # Primary Key
    id: int | None = Field(default=None, primary_key=True)

    # Organization Info
    name: str = Field(unique=True, index=True,min_length=3, max_length=64)
    description: Optional[str] = Field(default=None)
    
    # Foreign Keys
    created_by: str = Field(foreign_key="user.id")
    
    # Status
    is_active: bool = Field(default=True)
    
    
    # Relationships
    # creator: "User" = Relationship(back_populates="created_organizations")
    # roles: list["OrganizationRole"] = Relationship(back_populates="organization")
    # activities: list["Activity"] = Relationship(back_populates="organization")
    
    def __repr__(self) -> str:
        return f"<Organization(id={self.id}, name={self.name})>"
