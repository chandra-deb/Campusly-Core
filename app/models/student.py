"""
Student model - Student-specific profile information.
Links to User via user_id (one-to-one relationship).
"""

from sqlmodel import SQLModel, Field 


class Student(SQLModel, table=True):
    """
    Student profile linked to a User account.
    Contains university-specific student information.
    """
    
    # Primary Key
    id: int | None = Field(default=None, primary_key=True)

    # Foreign Keys
    user_id: str = Field(foreign_key="user.id", unique=True, index=True,)
    
    # Student Info
    student_id: str = Field(unique=True, index=True, max_length=50)  # University student ID
    department: str = Field(max_length=64)
    year: int  # Current year (1, 2, 3, 4, etc.)
    phone: str = Field(nullable=False, min_length=14, max_length=14)
    
    # user: "User" = Relationship(back_populates="student", )
    # organization_roles: list["OrganizationRole"] = Relationship(back_populates="student")
    # registrations: list["ActivityRegistration"] = Relationship(back_populates="student")
    # attendance_checks: list["AttendanceCheck"] = Relationship(back_populates="student")
    # stamps: list["Stamp"] = Relationship(back_populates="student")
    # certificates: list["Certificate"] = Relationship(back_populates="student")
    # waitlist_entries: list["RegistrationWaitlist"] = Relationship(back_populates="student")
    
    def __repr__(self) -> str:
        return f"<Student(id={self.id}, student_id={self.student_id}, department={self.department})>"

