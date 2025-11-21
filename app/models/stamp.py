# """
# Stamp model - Achievement stamps earned by students.
# Issued based on StampRule completion or manual issuance.
# """
# from __future__ import annotations

# from datetime import datetime
# from typing import TYPE_CHECKING, Optional
# from sqlmodel import SQLModel, Field, Relationship, Index
# from app.models.enums import StampIssueType

# if TYPE_CHECKING:
#     from app.models.student import Student
#     from app.models.activity import Activity
#     from app.models.stamp_rule import StampRule
#     from app.models.user import User


# class Stamp(SQLModel, table=True):
#     """
#     A stamp earned by a student for completing activity requirements.
    
#     Two types:
#     1. AUTO: System-issued based on StampRule (e.g., "Attended all 4 days")
#     2. MANUAL: President-issued for special recognition
    
#     Example:
#     Activity: "4-Day Leadership Camp"
#     StampRule 1: "Full Attendance" - Attend all 4 sessions
#     StampRule 2: "Excellence Award" - Manual issue by president
    
#     Student 123 completes all attendance:
#     → System creates Stamp (AUTO, rule_id = StampRule 1)
    
#     President manually awards excellence:
#     → President creates Stamp (MANUAL, rule_id = StampRule 2, notes = "Outstanding leadership")
#     """
#     __tablename__ = "stamps" # type: ignore
#     __table_args__ = (
#         # Composite unique constraint: One stamp per student per rule
#         Index("idx_stamps_unique_student_rule", "student_id", "rule_id", unique=True),
#         # Query performance indexes
#         Index("idx_stamps_student", "student_id"),
#         Index("idx_stamps_activity", "activity_id"),
#         Index("idx_stamps_issued_date", "issued_at"),
#         Index("idx_stamps_issue_type", "issue_type"),
#     )
    
#     # Primary Key
#     id: str = Field(primary_key=True)
    
#     # Foreign Keys
#     student_id: str = Field(
#         foreign_key="students.id",
#         index=True,
#     )
    
#     activity_id: str = Field(
#         foreign_key="activities.id",
#         index=True,
#     )
    
#     rule_id: str = Field(
#         foreign_key="stamp_rules.id",
#         index=True,
#     )
    
#     # Issue Info
#     issue_type: StampIssueType = Field(default=StampIssueType.AUTO, index=True)
    
#     # Timestamps
#     issued_at: datetime = Field(default_factory=datetime.utcnow, index=True)
    
#     # Manual issue tracking
#     issued_by: str | None = Field(
#         default=None,
#         foreign_key="users.id",
#     )
    
#     # Optional: Notes for manual stamps
#     notes: str | None = Field(default=None, max_length=1000)
    
#     # Optional: Revocation (if fraud detected)
#     is_revoked: bool = Field(default=False)
#     revoked_at: datetime | None = Field(default=None)
#     revoked_by: str | None = Field(
#         default=None,
#         foreign_key="users.id",
#     )
#     revocation_reason: str | None = Field(default=None, max_length=500)
    
#     # Relationships
#     # student: "Student" = Relationship(back_populates="stamps")
#     # activity: "Activity" = Relationship()
#     # stamp_rule: "StampRule" = Relationship(back_populates="stamps")
#     # issued_by_user: Optional["User"] = Relationship(sa_relationship_kwargs={"foreign_keys": "[Stamp.issued_by]"})
#     # revoked_by_user: Optional["User"] = Relationship(sa_relationship_kwargs={"foreign_keys": "[Stamp.revoked_by]"})
    
#     def __repr__(self) -> str:
#         return f"<Stamp(id={self.id}, student_id={self.student_id}, rule_id={self.rule_id}, type={self.issue_type.value}, revoked={self.is_revoked})>"
