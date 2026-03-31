"""Student model - Student-specific profile information.
Links to User via user_id (one-to-one relationship).
"""

from datetime import datetime, timezone
from typing import TYPE_CHECKING, Optional
from sqlmodel import SQLModel, Field, Relationship, Index, Column, func
from sqlalchemy import String, ForeignKey, DateTime
from app.models.enums import Department

if TYPE_CHECKING:
    from app.models.user import User
    from app.models.organization_role import OrganizationRole
    from app.models.activity_registration import ActivityRegistration
    from app.models.attendance_check import AttendanceCheck
    from app.models.stamp import Stamp
    from app.models.certificate import Certificate
    from app.models.registration_waitlist import RegistrationWaitlist
    from app.models.session_volunteer import SessionVolunteer
    from app.models.team import Team, TeamMember


class Student(SQLModel, table=True):
    # TODO: Add device binding later
    """
    Student profile linked to a User account.
    Contains university-specific student information.
    """
    __tablename__ = "students"  # type: ignore
    __table_args__ = (
        Index("idx_students_user_id", "user_id", unique=True),
        Index("idx_students_student_id", "student_id", unique=True),
    )
    
    # Primary Key
    id: Optional[int] = Field(default=None, primary_key=True)

    # Foreign Keys
    user_id: str = Field(
        sa_column=Column(
            String,
            ForeignKey("users.id", ondelete="CASCADE"),
            unique=True,
            index=True,
            nullable=False
        ),
        description="User account this student profile belongs to"
    )
    
    # Student Info
    student_id: str = Field(
        unique=True,
        index=True,
        max_length=50,
        description="University student ID"
    )
    department: Department = Field(
        description="Student's department (must be a valid Department enum value)"
    )
    year: int = Field(
        description="Current year (1, 2, 3, 4, etc.)"
    )
    phone: Optional[str] = Field(
        default=None,
        max_length=20,
        description="Student's phone number"
    )
    
    # Timestamps
    created_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), server_default=func.now()),
        default_factory=lambda: datetime.now(timezone.utc),
        description="When student profile was created"
    )
    
    # Relationships
    user: "User" = Relationship(back_populates="student")
    organization_roles: list["OrganizationRole"] = Relationship(back_populates="student")
    registrations: list["ActivityRegistration"] = Relationship(back_populates="student")
    attendance_checks: list["AttendanceCheck"] = Relationship(
        back_populates="student",
        sa_relationship_kwargs={"foreign_keys": "[AttendanceCheck.student_id]"}
    )
    stamps: list["Stamp"] = Relationship(back_populates="student")
    certificates: list["Certificate"] = Relationship(back_populates="student")
    waitlist_entries: list["RegistrationWaitlist"] = Relationship(back_populates="student")
    volunteer_assignments: list["SessionVolunteer"] = Relationship(back_populates="student")
    led_teams: list["Team"] = Relationship(
        back_populates="leader",
        sa_relationship_kwargs={"foreign_keys": "[Team.leader_student_id]"},
    )
    team_memberships: list["TeamMember"] = Relationship(back_populates="student")
    
    def __repr__(self) -> str:
        return f"<Student(id={self.id}, student_id={self.student_id}, department={self.department})>"

