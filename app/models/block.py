"""
Block models - Organization-level registration blocks for students.

A president blocks students from registering for the organization's upcoming
activities (e.g. no-shows). One president action creates one BlockBatch (holds
the reason + rules); each blocked student gets one StudentBlock row (holds status).

Rules a batch can have (at least one is required):
- expires_at       -> block ends at this time
- max_activities   -> block ends after N org activities have closed registration
Whichever comes first ends the block.
"""
from datetime import datetime, timezone
from typing import Optional
from sqlmodel import SQLModel, Field, Index, Column, func
from sqlalchemy import Integer, String, ForeignKey, DateTime, CheckConstraint, text
from sqlalchemy.dialects.postgresql import JSONB

from app.models.enums import BlockStatus


class BlockBatch(SQLModel, table=True):
    """
    One president action = one reason.
    Holds the rules; the per-student rows only hold status.
    """
    __tablename__ = "block_batches"  # type: ignore
    __table_args__ = (
        CheckConstraint(
            "expires_at IS NOT NULL OR max_activities IS NOT NULL",
            name="ck_block_batches_has_limit",
        ),
        CheckConstraint(
            "max_activities IS NULL OR max_activities > 0",
            name="ck_block_batches_max_activities_positive",
        ),
        Index("idx_block_batches_org", "organization_id"),
    )

    id: Optional[int] = Field(default=None, primary_key=True)

    organization_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
        )
    )

    # Shown to the blocked student exactly as typed
    reason: str = Field(sa_column=Column(String(500), nullable=False))

    expires_at: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    max_activities: Optional[int] = Field(
        default=None,
        sa_column=Column(Integer, nullable=True),
    )

    # Audit only: "blocked from the students of activities 1, 2"
    source_activity_ids: list[int] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default=text("'[]'::jsonb")),
    )

    created_by: Optional[str] = Field(
        default=None,
        sa_column=Column(
            String,
            ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    created_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), server_default=func.now(), nullable=False),
        default_factory=lambda: datetime.now(timezone.utc),
    )

    def __repr__(self) -> str:
        return f"<BlockBatch(id={self.id}, org={self.organization_id}, max_activities={self.max_activities}, expires_at={self.expires_at})>"


class StudentBlock(SQLModel, table=True):
    """
    A single student's block, belonging to a batch.

    organization_id is denormalized (also on the batch) so the
    "one ACTIVE block per student per org" partial unique index can exist.
    """
    __tablename__ = "student_blocks"  # type: ignore
    __table_args__ = (
        Index(
            "uq_student_blocks_org_student_active",
            "organization_id",
            "student_id",
            unique=True,
            postgresql_where=text("status = 'ACTIVE'"),
        ),
        Index("idx_student_blocks_org_status", "organization_id", "status"),
        Index("idx_student_blocks_student", "student_id"),
        Index("idx_student_blocks_batch_status", "batch_id", "status"),
    )

    id: Optional[int] = Field(default=None, primary_key=True)

    batch_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("block_batches.id", ondelete="CASCADE"),
            nullable=False,
        )
    )
    organization_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
        )
    )
    student_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("students.id", ondelete="CASCADE"),
            nullable=False,
        )
    )

    status: BlockStatus = Field(default=BlockStatus.ACTIVE, nullable=False)

    created_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), server_default=func.now(), nullable=False),
        default_factory=lambda: datetime.now(timezone.utc),
    )
    lifted_by: Optional[str] = Field(
        default=None,
        sa_column=Column(
            String,
            ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    lifted_at: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )

    def __repr__(self) -> str:
        return f"<StudentBlock(id={self.id}, org={self.organization_id}, student={self.student_id}, status={self.status.value})>"


class BlockBatchActivityServe(SQLModel, table=True):
    """
    Records that an activity "used up one slot" of a batch's max_activities.

    The composite primary key (batch_id, activity_id) makes the operation
    idempotent: duplicate scheduler runs / workers insert the same row once.
    """
    __tablename__ = "block_batch_activity_serves"  # type: ignore

    batch_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("block_batches.id", ondelete="CASCADE"),
            primary_key=True,
        )
    )
    activity_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("activities.id", ondelete="CASCADE"),
            primary_key=True,
        )
    )
    created_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), server_default=func.now(), nullable=False),
        default_factory=lambda: datetime.now(timezone.utc),
    )
