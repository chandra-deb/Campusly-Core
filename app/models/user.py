"""User model - Base authentication and user management.
"""

from datetime import datetime, timezone
import uuid
from typing import TYPE_CHECKING, Optional
from pydantic import EmailStr
from sqlmodel import Field, SQLModel, Relationship, Index, Column, func
from sqlalchemy import DateTime

from app.models.enums import UserType

if TYPE_CHECKING:
    from app.models.student import Student
    from app.models.organization import Organization
    from app.models.activity import Activity
    from app.models.media_asset import MediaAsset



class User(SQLModel, table=True):
    """
    User account for authentication.
    Can be either ADMIN or STUDENT.
    """
    __tablename__ = "users"  # type: ignore
    __table_args__ = (
        Index("idx_users_email", "email", unique=True),
    )
    
    # Primary Key
    id: str = Field(primary_key=True, description="User ID (UUID)")
    
    # Authentication
    email: EmailStr = Field(
        unique=True,
        index=True,
        max_length=255,
        description="User email for authentication"
    )
    password_hash: str = Field(
        max_length=255,
        description="Hashed password"
    )
    
    # User Info
    name: str = Field(
        min_length=3,
        max_length=100,
        description="User's full name"
    )
    user_type: UserType = Field(
        description="User type (ADMIN or STUDENT)"
    )
    
    # Timestamps
    created_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), server_default=func.now()),
        default_factory=lambda: datetime.now(timezone.utc),
        description="When user account was created"
    )
    last_login: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
        description="Last login timestamp"
    )
    
    # Status
    is_active: bool = Field(
        default=True,
        description="Whether user account is active"
    )
    email_verified: bool = Field(
        default=False,
        description="Whether user has verified their email address"
    )
    avatar_media_asset_id: Optional[uuid.UUID] = Field(
        default=None,
        foreign_key="media_assets.id",
        index=True,
        description="Linked media asset used as the user's profile avatar"
    )
    avatar_url: Optional[str] = Field(
        default=None,
        max_length=500,
        description="Public avatar URL for quick profile rendering"
    )
    

    # Relationships
    student: Optional["Student"] = Relationship(back_populates="user")
    created_organizations: list["Organization"] = Relationship(
        sa_relationship_kwargs={
            "foreign_keys": "[Organization.created_by]"
        }
    )
    created_activities: list["Activity"] = Relationship(
        sa_relationship_kwargs={
            "foreign_keys": "[Activity.created_by]"
        }
    )
    avatar_media_asset: Optional["MediaAsset"] = Relationship(
        sa_relationship_kwargs={"foreign_keys": "[User.avatar_media_asset_id]"}
    )
     
    def __repr__(self) -> str:
        return f"<User(id={self.id}, name={self.name}, email={self.email}, type={self.user_type.value})>"
