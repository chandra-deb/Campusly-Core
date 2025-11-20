"""
User model - Base authentication and user management.
"""

from datetime import datetime
from pydantic import EmailStr
from sqlmodel import TIMESTAMP,  Column, SQLModel, Field, func 
from app.models.enums import UserType



class User(SQLModel, table=True):
    """
    User account for authentication.
    Can be either ADMIN or STUDENT.
    """
    
    # Primary Key
    id: int | None = Field(default=None, primary_key=True)
    
    # Authentication
    email: EmailStr = Field(unique=True, index=True, max_length=255)
    password_hash: str = Field(min_length=8,max_length=255)
    
    # User Info
    name: str = Field(min_length=3, max_length=32)
    user_type: UserType = Field(nullable=False, default=UserType.STUDENT)
    

    # Timestamps
    created_at:datetime = Field(sa_column=Column(TIMESTAMP(timezone=True),server_default=func.now(), nullable=False))
    last_login: datetime = Field(sa_column=Column(TIMESTAMP(timezone=True),server_default=func.now(), nullable=False))
    
    # Relationships
    # student: Mapped[Optional["Student"]] = Relationship(sa_relationship=relationship( back_populates="user"))
    # created_organizations: list["Organization"] = Relationship(back_populates="creator")
    # created_activities: list["Activity"] = Relationship(back_populates="creator")
     
    def __repr__(self) -> str:
        return f"<User(id={self.id}, name={self.name}, email={self.email}, type={self.user_type})>"
