"""Durable academic allocation input and outcome; never a provisional seat."""
from datetime import datetime, timezone

from sqlalchemy import CheckConstraint, Column, DateTime
from sqlmodel import Field, Index, SQLModel, UniqueConstraint


class AcademicPriorityApplication(SQLModel, table=True):
    __tablename__ = "academic_priority_applications"
    __table_args__ = (
        UniqueConstraint("activity_id", "student_id", name="uq_academic_application_student"),
        Index("idx_academic_application_queue", "activity_id", "status", "submitted_at", "id"),
        Index("idx_academic_application_rank", "activity_id", "allocation_rank"),
        CheckConstraint(
            "status IN ('PENDING_PRIORITY', 'REGISTERED', 'WAITLISTED', "
            "'NOT_SELECTED', 'WITHDRAWN', 'CANCELLED', 'EXPIRED')",
            name="ck_academic_application_status",
        ),
    )

    id: int | None = Field(default=None, primary_key=True)
    activity_id: int = Field(foreign_key="activities.id", index=True)
    student_id: int = Field(foreign_key="students.id", ondelete="CASCADE", index=True)
    academic_level: str | None = Field(default=None, max_length=16)
    is_priority: bool = Field(default=False)
    status: str = Field(default="PENDING_PRIORITY", max_length=24)
    submitted_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )
    allocation_rank: int | None = Field(default=None)
