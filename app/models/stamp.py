"""
Stamp model - Achievement stamps earned by students.
Issued based on StampRule completion or manual issuance.
"""

from datetime import datetime, timezone
from typing import TYPE_CHECKING, Optional
from sqlmodel import SQLModel, Field, Relationship, Index, Column, func
from sqlalchemy import Integer, String, ForeignKey, DateTime
from app.models.enums import StampIssueType

if TYPE_CHECKING:
    from app.models.student import Student
    from app.models.activity import Activity
    from app.models.stamp_rule import StampRule
    from app.models.user import User


class Stamp(SQLModel, table=True):
    """
    A stamp earned by a student for completing activity requirements.
    
    Two types:
    1. AUTO: System-issued based on StampRule (e.g., "Attended all 4 days")
    2. MANUAL: President-issued for special recognition
    
    Example:
    Activity: "4-Day Leadership Camp"
    StampRule 1: "Full Attendance" - Attend all 4 sessions
    StampRule 2: "Excellence Award" - Manual issue by president
    
    Student 123 completes all attendance:
    → System creates Stamp (AUTO, rule_id = StampRule 1)
    
    President manually awards excellence:
    → President creates Stamp (MANUAL, rule_id = StampRule 2, notes = "Outstanding leadership")
    """
    __tablename__ = "stamps"  # type: ignore
    __table_args__ = (
        # Query performance indexes
        Index("idx_stamps_student_activity", "student_id", "activity_id"),
        Index("idx_stamps_stamp_rule", "stamp_rule_id"),
    )
    
    # Primary Key
    id: Optional[int] = Field(default=None, primary_key=True)
    
    # Foreign Keys
    student_id: int = Field(
        foreign_key="students.id",
        index=True,
        description="Student who earned the stamp"
    )
    
    activity_id: int = Field(
        foreign_key="activities.id",
        index=True,
        description="Activity the stamp is for"
    )
    
    stamp_rule_id: int = Field(
        foreign_key="stamp_rules.id",
        index=True,
        description="Rule that defined this stamp"
    )
    
    # Timestamps
    earned_on: datetime = Field(
        sa_column=Column(DateTime(timezone=True), server_default=func.now()),
        default_factory=lambda: datetime.now(timezone.utc),
        description="When stamp was earned"
    )
    
    # Issue Info
    issue_type: StampIssueType = Field(
        default=StampIssueType.AUTO,
        description="How stamp was issued (AUTO or MANUAL)"
    )
    issued_by: Optional[str] = Field(
        default=None,
        sa_column=Column(
            String,
            ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True
        ),
        description="User who issued stamp (for MANUAL type)"
    )
    
    # Revocation (if fraud detected)
    is_revoked: bool = Field(
        default=False,
        description="Whether stamp has been revoked"
    )
    revoked_at: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
        description="When stamp was revoked"
    )
    revoked_by: Optional[str] = Field(
        default=None,
        sa_column=Column(
            String,
            ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True
        ),
        description="User who revoked the stamp"
    )
    revocation_reason: Optional[str] = Field(
        default=None,
        max_length=500,
        description="Reason for revocation"
    )
    
    # Relationships
    student: "Student" = Relationship(back_populates="stamps")
    activity: "Activity" = Relationship(back_populates="stamps")
    stamp_rule: "StampRule" = Relationship(back_populates="stamps")
    issued_by_user: Optional["User"] = Relationship(
        sa_relationship_kwargs={
            "foreign_keys": "[Stamp.issued_by]",
            "lazy": "joined"
        }
    )
    revoked_by_user: Optional["User"] = Relationship(
        sa_relationship_kwargs={
            "foreign_keys": "[Stamp.revoked_by]",
            "lazy": "joined"
        }
    )
    
    def __repr__(self) -> str:
        return f"<Stamp(id={self.id}, student_id={self.student_id}, stamp_rule_id={self.stamp_rule_id}, type={self.issue_type.value}, revoked={self.is_revoked})>"
