"""Shared timestamp mixin for SQLModel tables."""

from datetime import datetime, timezone

from sqlalchemy.orm import declared_attr
from sqlalchemy import DateTime
from sqlmodel import Column, Field, func


class TimestampMixin:
    """Provide reusable created/updated_at columns for inheriting models."""
    @declared_attr
    def created_at(cls):
        return Field(
            sa_column=Column(DateTime(timezone=True), server_default=func.now(), nullable=False),
            default_factory=lambda: datetime.now(timezone.utc)
        )

    @declared_attr
    def updated_at(cls):
        return Field(
            sa_column=Column(DateTime(timezone=True), server_default=func.now(), nullable=False),
            default_factory=lambda: datetime.now(timezone.utc)
        )
