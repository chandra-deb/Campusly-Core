"""Durable outcome of a confirmed personal assistant action."""

from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy import Column, DateTime, func
from sqlmodel import Field, SQLModel


class PersonalActionReceipt(SQLModel, table=True):
    __tablename__ = "personal_action_receipts"

    org_id: int = Field(foreign_key="organizations.id", ondelete="CASCADE", primary_key=True)
    actor_id: int = Field(foreign_key="students.id", ondelete="CASCADE", primary_key=True)
    action_id: UUID = Field(primary_key=True)
    kind: str = Field(max_length=32)
    payload_digest: str = Field(max_length=64)
    activity_id: int
    result_id: str = Field(max_length=36)
    created_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        sa_column=Column(DateTime(timezone=True), nullable=False, server_default=func.now()),
    )
