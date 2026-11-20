"""
SpecialQrKey model - Per-(student, activity) secret for the student's rotating QR.

Design Notes:
- When a special check window is open, a REGISTERED student can activate their
  special QR for that activity -> a fresh HMAC secret is issued (upsert)
- The student's phone renders a rotating QR (30s TOTP-style) from this secret
- Secrets are cleared when the president closes the window (like end_shift)
- QR payload = "{student_id}:{activity_id}:{hmac16}" (opaque without the secret)

Example:
- Student 456 activates their QR for activity 789:
  - row (activity_id=789, student_id=456) with a 64-char secret_key
- Window closes -> secret_key cleared, is_active=False
"""

from datetime import datetime, timezone
from typing import TYPE_CHECKING, Optional
from sqlmodel import SQLModel, Field, Relationship, UniqueConstraint, Index, Column, func
from sqlalchemy import Integer, ForeignKey, DateTime

if TYPE_CHECKING:
    from app.models.activity import Activity
    from app.models.student import Student
    from app.models.special_check_window import SpecialCheckWindow


class SpecialQrKey(SQLModel, table=True):
    """
    A student's rotating-QR secret for one activity's special checking.
    """
    __tablename__ = "special_qr_keys"  # type: ignore
    __table_args__ = (
        # One key row per (activity, student) - secrets are rotated via upsert
        UniqueConstraint("activity_id", "student_id", name="uq_special_qr_keys_activity_student"),
        Index("idx_special_qr_keys_activity", "activity_id"),
    )

    # Primary Key
    id: Optional[int] = Field(default=None, primary_key=True)

    # Foreign Keys
    activity_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("activities.id", ondelete="CASCADE"),
            nullable=False,
        ),
        description="Activity the QR is for"
    )
    student_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("students.id", ondelete="CASCADE"),
            nullable=False,
        ),
        description="Student showing the QR"
    )
    window_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("special_check_windows.id", ondelete="CASCADE"),
            index=True,
            nullable=False,
        ),
        description="Special check window the key was issued for"
    )

    # Secret
    secret_key: Optional[str] = Field(
        default=None,
        max_length=64,
        description="64-char HMAC secret; None when deactivated"
    )

    # Status
    is_active: bool = Field(
        default=True,
        description="False once the window closes or the key is revoked"
    )

    # Timestamps
    activated_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), server_default=func.now()),
        default_factory=lambda: datetime.now(timezone.utc),
        description="When the secret was (re)issued"
    )
    deactivated_at: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
        description="When the secret was cleared"
    )

    # Relationships
    activity: "Activity" = Relationship()
    student: "Student" = Relationship()
    window: "SpecialCheckWindow" = Relationship(back_populates="qr_keys")

    def __repr__(self) -> str:
        return (
            f"<SpecialQrKey(id={self.id}, activity_id={self.activity_id}, "
            f"student_id={self.student_id}, active={self.is_active})>"
        )
