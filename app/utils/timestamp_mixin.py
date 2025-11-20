"""Shared timestamp mixin for SQLModel tables."""

from datetime import datetime

from sqlmodel import TIMESTAMP, Column, Field, SQLModel, func


class TimestampMixin:
    """Provide reusable created/updated_at columns for inheriting models."""
    created_at: datetime = Field(
        sa_column=Column(TIMESTAMP(timezone=True), server_default=func.now(), nullable=False)
    )
    updated_at: datetime = Field(
        sa_column=Column(TIMESTAMP(timezone=True), server_default=func.now(), nullable=False)
    )
