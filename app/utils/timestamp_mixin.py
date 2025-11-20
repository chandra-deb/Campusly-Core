"""Shared timestamp mixin for SQLModel tables."""

from datetime import datetime

from sqlalchemy.orm import declared_attr
from sqlmodel import TIMESTAMP, Column, Field, func


class TimestampMixin:
    """Provide reusable created/updated_at columns for inheriting models."""
    @declared_attr
    def created_at(cls):
        return Field(
            sa_column=Column(TIMESTAMP(timezone=True), server_default=func.now(), nullable=False)
        )

    @declared_attr
    def updated_at(cls):
        return Field(
            sa_column=Column(TIMESTAMP(timezone=True), server_default=func.now(), nullable=False)
        )
