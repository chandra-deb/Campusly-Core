"""
User model - Base authentication and user management.
"""

from pydantic import EmailStr
from sqlmodel import Field, SQLModel

from app.models.enums import UserType
from app.utils import TimestampMixin



class User(TimestampMixin, SQLModel, table=True):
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
    

    # Relationships
    # student: Mapped[Optional["Student"]] = Relationship(sa_relationship=relationship( back_populates="user"))
    # created_organizations: list["Organization"] = Relationship(back_populates="creator")
    # created_activities: list["Activity"] = Relationship(back_populates="creator")
     
    def __repr__(self) -> str:
        return f"<User(id={self.id}, name={self.name}, email={self.email}, type={self.user_type})>"
