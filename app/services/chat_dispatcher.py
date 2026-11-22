"""Publish committed room events. Run one or more workers with python -m."""
import asyncio
import json
import logging
from datetime import datetime, timedelta, timezone

from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import func, or_
from sqlmodel import select

from app.core.config import settings
from app.core.database import async_session_maker
from app.models.chat import OutboxEvent

# Atomic on a single Redis server. A worker may die after EVAL but before commit.
PUBLISH = """
if redis.call('SET', KEYS[1], '1', 'NX', 'EX', 86400) then
    redis.call('PUBLISH', ARGV[1], ARGV[2])
    return 1
end
return 0
"""


async def dispatch_one(db, redis):
    event = await db.scalar(select(OutboxEvent).where(
        OutboxEvent.dispatched_at.is_(None),
        OutboxEvent.event_type != "chat.private.created",
        OutboxEvent.available_at <= func.now(),
        or_(OutboxEvent.retry_at.is_(None), OutboxEvent.retry_at <= func.now()),
    ).order_by(OutboxEvent.available_at, OutboxEvent.id).limit(1).with_for_update(skip_locked=True))
    if event is None:
        await db.rollback()
        return False
    event.attempts += 1
    payload = dict(event_id=str(event.id), event_type=event.event_type, version=event.version,
                   org_id=event.org_id, room_id=str(event.room_id), entity_id=str(event.entity_id),
                   sequence=event.sequence, occurred_at=event.available_at.isoformat())
    now = datetime.now(timezone.utc)
    try:
        await redis.eval(PUBLISH, 1, f"chat.dispatched.{event.id}",
                         f"chat.room.{event.room_id}", json.dumps(payload))
    except RedisError:
        event.retry_at = now + timedelta(seconds=2 ** min(event.attempts - 1, 6))
        logging.warning("Chat publish deferred, attempt %d", event.attempts)
    else:
        event.dispatched_at = now
        event.retry_at = None
    await db.commit()
    return True


async def main():
    async with Redis.from_url(settings.REDIS_URL, socket_timeout=2) as redis:
        while True:
            async with async_session_maker() as db:
                published = await dispatch_one(db, redis)
            if not published:
                await asyncio.sleep(0.025)


if __name__ == "__main__":
    asyncio.run(main())
