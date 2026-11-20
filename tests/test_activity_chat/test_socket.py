"""Exercise the wire protocol with real Redis and two socket clients."""
import asyncio
import json
from uuid import uuid4

import pytest
from redis.asyncio import Redis
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed

from app.core.config import settings
from app.services import chat_ticket
from tests.database import _docker
from tests.test_activity_chat.test_committed import api_process


async def socket_checks(address, redis):
    room = uuid4()
    ticket = chat_ticket.issue(17, 1, room)
    hello = json.dumps({"token": ticket, "room": str(room)})
    async with asyncio.timeout(15):
        async with connect(address) as denied:
            await denied.send(json.dumps({"token": ticket, "room": str(uuid4())}))
            with pytest.raises(ConnectionClosed):
                await denied.recv()
        async with connect(address) as a, connect(address) as b:
            for ws in (a, b):
                await ws.send(hello)
                assert json.loads(await ws.recv()) == {"type": "ready"}
            for kind in ("chat.message.created", "chat.room.deleted"):
                event = json.dumps({"event_type": kind, "event_id": str(uuid4())})
                assert await redis.publish(f"chat.room.{room}", event) == 2
                for ws in (a, b):
                    assert await ws.recv() == event
            for ws in (a, b):
                with pytest.raises(ConnectionClosed):
                    await ws.recv()


async def test_fastapi_socket(postgres_url, monkeypatch):
    secret = "synthetic-socket-test-key".ljust(32, "!")
    monkeypatch.setattr(settings, "CHAT_SUBSCRIBE_KEY", secret)
    container = _docker("run", "-d", "--rm", "-p", "127.0.0.1::6379", "redis:alpine")
    try:
        port = _docker("port", container, "6379/tcp").split(":")[-1]
        url = f"redis://127.0.0.1:{port}"
        async with Redis.from_url(url) as redis, api_process(postgres_url, {
            "REDIS_URL": url, "CHAT_SUBSCRIBE_KEY": secret,
        }) as client:
            address = str(client.base_url).replace("http:", "ws:").rstrip("/")
            await socket_checks(address + "/api/activities/1/discussion/ws", redis)
    finally:
        _docker("rm", "-f", "-v", container)
