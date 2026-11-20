"""
SpecialCheckWindow model - Activity-wide "special student" checking windows.

Design Notes:
- Unlike AttendanceWindow (session-scoped, time-boxed), this window belongs to
  the ACTIVITY and is opened/closed manually by the president
- While open, registered students can display a rotating QR code on their
  phones and on-shift volunteers scan it to mark them as SPECIAL for the activity
- Only ONE window can be open per activity at a time (partial unique index)
- Being marked SPECIAL is a flag only (decision: does NOT affect stamps)

Example:
- President opens the special window at the venue desk: 2:00 PM
- Volunteers scan students' QR codes all afternoon
- President closes it at 6:00 PM -> all special_qr_keys secrets are cleared
"""

from datetime import datetime, timezone
from typing import TYPE_CHECKING, Optional
from sqlmodel import SQLModel, Field, Relationship, Index, Column, func
from sqlalchemy import Integer, ForeignKey, DateTime, String, text

if TYPE_CHECKING:
    from app.models.activity import Activity
    from app.models.user import User
    from app.models.special_check import SpecialCheck
    from app.models.special_qr_key import SpecialQrKey


class SpecialCheckWindow(SQLModel, table=True):
    """
    An activity-wide special-student checking window.

    Business Rules:
    - President opens it manually (no fixed opens_at/closes_at times)
    - Only one open window per activity at a time
    - Closing clears all student QR secrets for that activity
    """
    __tablename__ = "special_check_windows"  # type: ignore
    __table_args__ = (
        # Only ONE open window per activity (partial unique index)
        Index(
            "uq_special_windows_one_open",
            "activity_id",
            unique=True,
            postgresql_where=text("is_open"),
        ),
        Index("idx_special_windows_activity", "activity_id"),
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
        description="Activity this special checking window belongs to"
    )
    opened_by_user_id: Optional[str] = Field(
        default=None,
        sa_column=Column(
            String,
            ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        description="President who opened the window"
    )

    # Window Lifecycle
    opened_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), server_default=func.now()),
        default_factory=lambda: datetime.now(timezone.utc),
        description="When the president opened the window"
    )
    closed_at: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
        description="When the president closed the window"
    )
    is_open: bool = Field(
        default=True,
        description="True while the window is open for scanning"
    )

    # Relationships
    activity: "Activity" = Relationship()
    opened_by: Optional["User"] = Relationship()
    special_checks: list["SpecialCheck"] = Relationship(
        back_populates="window",
        sa_relationship_kwargs={"cascade": "all, delete-orphan"}
    )
    qr_keys: list["SpecialQrKey"] = Relationship(
        back_populates="window",
        sa_relationship_kwargs={"cascade": "all, delete-orphan"}
    )

    def __repr__(self) -> str:
        return (
            f"<SpecialCheckWindow(id={self.id}, activity_id={self.activity_id}, "
            f"open={self.is_open})>"
        )
