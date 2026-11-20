import json
from datetime import datetime, timezone
from unittest.mock import AsyncMock
from uuid import uuid4

from redis.exceptions import ConnectionError

from app.models.chat import OutboxEvent
from app.services.chat_dispatcher import dispatch_one


async def test_deleted_room_retry_and_replayed_ack(db_session, fake_redis):
    room = uuid4()
    event = OutboxEvent(room_id=room, org_id=7, entity_id=room, event_type="chat.room.deleted")
    db_session.add(event)
    await db_session.commit()
    broken = AsyncMock()
    broken.eval.side_effect = ConnectionError()
    assert await dispatch_one(db_session, broken)
    assert event.dispatched_at is None and event.attempts == 1
    assert not await dispatch_one(db_session, broken)
    await db_session.refresh(event)
    event.retry_at = datetime.now(timezone.utc)
    await db_session.commit()
    async with fake_redis.pubsub() as sub:
        await sub.subscribe(f"chat.room.{room}")
        await sub.get_message()
        assert await dispatch_one(db_session, fake_redis)
        assert event.attempts == 2 and event.dispatched_at
        msg = await sub.get_message(timeout=1)
        assert json.loads(msg["data"]) == dict(
            event_id=str(event.id), event_type="chat.room.deleted", room_id=str(room),
            org_id=7, entity_id=str(room), version=1, sequence=None,
            occurred_at=event.available_at.isoformat(),
        )
        event.dispatched_at = None
        await db_session.commit()
        assert await dispatch_one(db_session, fake_redis)
        assert await sub.get_message(timeout=0.1) is None
