"""
SpecialCheck model - Activity-wide "special student" marks.

Design Notes:
- This is intentionally NOT an AttendanceCheck: attendance checks are
  session/window-scoped (window_id is NOT NULL there), while special marks
  are activity-wide. window_id is optional here because the president may
  mark students in bulk at any time, even before any window is opened.
- Being marked SPECIAL is a flag only - it does NOT feed the stamp engine
- Unique (activity_id, student_id) prevents duplicate marks
- Full audit trail: who scanned (volunteer), when, how (QR or manual),
  which window, device info, and the TOTP interval that matched

Example:
- Volunteer Alice scans student John's rotating QR at Activity 789:
  - activity_id=789, student_id=John, marked_by=Alice
  - method=QR_SCAN, token_interval=167234567
- A second scan for the same (activity, student) returns "already marked"
"""

from datetime import datetime, timezone
from typing import TYPE_CHECKING, Optional
from sqlmodel import SQLModel, Field, Relationship, UniqueConstraint, Index, Column, func
from sqlalchemy import Integer, ForeignKey, DateTime
from app.models.enums import SpecialCheckMethod

if TYPE_CHECKING:
    from app.models.activity import Activity
    from app.models.student import Student
    from app.models.special_check_window import SpecialCheckWindow


class SpecialCheck(SQLModel, table=True):
    """
    Records that a student was marked as SPECIAL for an activity.
    """
    __tablename__ = "special_checks"  # type: ignore
    __table_args__ = (
        # CRITICAL: One special mark per student per activity
        UniqueConstraint("activity_id", "student_id", name="uq_special_checks_activity_student"),
        # Performance indexes
        Index("idx_special_checks_activity", "activity_id"),
        Index("idx_special_checks_student", "student_id"),
        Index("idx_special_checks_window", "window_id"),
        Index("idx_special_checks_marked_at", "marked_at"),
    )

    # Primary Key
    id: Optional[int] = Field(default=None, primary_key=True)

    # Foreign Keys
    activity_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("activities.id", ondelete="CASCADE"),
            index=True,
            nullable=False,
        ),
        description="Activity the student was marked special for"
    )
    student_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("students.id", ondelete="CASCADE"),
            index=True,
            nullable=False,
        ),
        description="The student who was marked special"
    )
    window_id: Optional[int] = Field(
        default=None,
        sa_column=Column(
            Integer,
            ForeignKey("special_check_windows.id", ondelete="CASCADE"),
            index=True,
            nullable=True,
        ),
        description=(
            "Special check window during which the mark happened; NULL for "
            "president marks made outside/without a window"
        ),
    )
    marked_by_student_id: Optional[int] = Field(
        default=None,
        sa_column=Column(
            Integer,
            ForeignKey("students.id", ondelete="SET NULL"),
            nullable=True,
            index=True,
        ),
        description="The volunteer who marked the student"
    )

    # Mark Details
    method: SpecialCheckMethod = Field(
        default=SpecialCheckMethod.QR_SCAN,
        description="How the mark was made: QR_SCAN or MANUAL"
    )
    marked_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), server_default=func.now()),
        default_factory=lambda: datetime.now(timezone.utc),
        description="When the mark was made"
    )
    device_info: Optional[str] = Field(
        default=None,
        max_length=500,
        description="Volunteer's device info (User-Agent) for audit"
    )
    token_interval: Optional[int] = Field(
        default=None,
        description="TOTP interval that matched (QR scans only, for debugging)"
    )
    is_valid: bool = Field(
        default=True,
        description="Can be set to False if the mark needs to be invalidated"
    )

    # Relationships
    activity: "Activity" = Relationship()
    student: "Student" = Relationship(
        sa_relationship_kwargs={"foreign_keys": "[SpecialCheck.student_id]"}
    )
    marked_by: Optional["Student"] = Relationship(
        sa_relationship_kwargs={"foreign_keys": "[SpecialCheck.marked_by_student_id]"}
    )
    window: Optional["SpecialCheckWindow"] = Relationship(back_populates="special_checks")

    def __repr__(self) -> str:
        return (
            f"<SpecialCheck(id={self.id}, activity_id={self.activity_id}, "
            f"student_id={self.student_id}, method={self.method.value})>"
        )
