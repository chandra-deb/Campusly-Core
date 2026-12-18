"""Persistent idempotency ledger for outbound notification channels.

The API runs behind multiple Gunicorn workers. A unique row per
(event, activity, recipient, channel) is inserted with ON CONFLICT DO NOTHING
before calling any provider; only the claimant sends. This prevents duplicate
SMS/email/browser-push/FCM deliveries when scheduled jobs or retries race.
"""

from datetime import datetime, timezone
import logging

from sqlalchemy import update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.core.database import async_session_maker
from app.models.notification_delivery import NotificationDelivery

logger = logging.getLogger(__name__)


def build_delivery_key(
    event_type: str,
    activity_id: int,
    recipient_key: str,
    channel: str,
) -> str:
    return f"{event_type}:{activity_id}:{recipient_key}:{channel}"


async def claim_notification_delivery(
    *,
    dedupe_key: str,
    event_type: str,
    activity_id: int,
    recipient_key: str,
    channel: str,
) -> bool:
    """Claim one delivery. Returns False when another worker already claimed it."""
    now = datetime.now(timezone.utc)
    try:
        async with async_session_maker() as session:
            stmt = (
                pg_insert(NotificationDelivery)
                .values(
                    dedupe_key=dedupe_key,
                    event_type=event_type,
                    activity_id=activity_id,
                    channel=channel,
                    recipient_key=recipient_key,
                    status="claimed",
                    created_at=now,
                    updated_at=now,
                )
                .on_conflict_do_nothing(index_elements=[NotificationDelivery.dedupe_key])
                .returning(NotificationDelivery.id)
            )
            result = await session.execute(stmt)
            claimed = result.scalar_one_or_none() is not None
            await session.commit()
            return claimed
    except Exception:
        # Fail closed: if the ledger is unavailable we prefer missing one
        # best-effort notification over risking duplicate sends across workers.
        logger.exception("Failed to claim notification delivery %s", dedupe_key)
        return False


async def mark_notification_delivery(dedupe_key: str, status: str) -> None:
    """Record the final outcome of a claimed delivery without raising."""
    try:
        async with async_session_maker() as session:
            await session.execute(
                update(NotificationDelivery)
                .where(NotificationDelivery.dedupe_key == dedupe_key)
                .values(status=status, updated_at=datetime.now(timezone.utc))
            )
            await session.commit()
    except Exception:
        logger.exception("Failed to update notification delivery %s", dedupe_key)
