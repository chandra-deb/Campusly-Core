"""Idempotency ledger for outbound notification channel deliveries."""

from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import Column, DateTime, Index, String, func
from sqlmodel import Field, SQLModel


class NotificationDelivery(SQLModel, table=True):
    """Claim row preventing duplicate sends for one event/recipient/channel.

    A row is inserted with ON CONFLICT DO NOTHING before a provider call. Only
    the worker that successfully inserts the unique dedupe_key may send. The
    row is then updated with the final status for auditing/debugging.
    """

    __tablename__ = "notification_deliveries"  # type: ignore
    __table_args__ = (
        Index(
            "uq_notification_deliveries_dedupe_key",
            "dedupe_key",
            unique=True,
        ),
        Index(
            "idx_notification_deliveries_event_activity",
            "event_type",
            "activity_id",
        ),
    )

    id: Optional[int] = Field(default=None, primary_key=True)
    dedupe_key: str = Field(
        sa_column=Column(String(255), nullable=False),
        description="Stable key: event_type:activity_id:recipient:channel",
    )
    event_type: str = Field(max_length=50)
    activity_id: Optional[int] = Field(default=None)
    channel: str = Field(max_length=20)
    recipient_key: str = Field(max_length=120)
    status: str = Field(default="claimed", max_length=20)
    created_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), server_default=func.now()),
        default_factory=lambda: datetime.now(timezone.utc),
    )
    updated_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), server_default=func.now()),
        default_factory=lambda: datetime.now(timezone.utc),
    )
