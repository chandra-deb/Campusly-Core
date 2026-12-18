"""Delivery ledger idempotency tests against the disposable PostgreSQL database."""

from sqlmodel import select

from app.models.notification_delivery import NotificationDelivery
from app.services.notification_delivery_service import (
    build_delivery_key,
    claim_notification_delivery,
    mark_notification_delivery,
)


async def test_delivery_key_is_claimed_once_per_channel(db_session):
    key = build_delivery_key("activity_reminder", 7, "student:3", "fcm")
    claimed = await claim_notification_delivery(
        dedupe_key=key,
        event_type="activity_reminder",
        activity_id=7,
        recipient_key="student:3",
        channel="fcm",
    )
    duplicate = await claim_notification_delivery(
        dedupe_key=key,
        event_type="activity_reminder",
        activity_id=7,
        recipient_key="student:3",
        channel="fcm",
    )
    other_channel = await claim_notification_delivery(
        dedupe_key=build_delivery_key("activity_reminder", 7, "student:3", "email"),
        event_type="activity_reminder",
        activity_id=7,
        recipient_key="student:3",
        channel="email",
    )

    assert claimed is True
    assert duplicate is False
    assert other_channel is True

    await mark_notification_delivery(key, "sent")
    row = (
        await db_session.exec(
            select(NotificationDelivery).where(NotificationDelivery.dedupe_key == key)
        )
    ).one()
    assert row.status == "sent"
    assert row.activity_id == 7
    assert row.channel == "fcm"
