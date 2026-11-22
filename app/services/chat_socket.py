"""One Redis subscription per socket in both benchmark topologies."""
import asyncio
import json
import logging
from itertools import count
from uuid import UUID

import httpx
from fastapi import HTTPException, WebSocket, WebSocketDisconnect
from jose import JWTError
from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.core.config import settings
from app.services.chat_ticket import verify


overflow_disconnects = count(1)


async def relay(ws: WebSocket, activity_id: int):
    await ws.accept()
    try:
        async with asyncio.timeout(5):
            hello = await ws.receive_json()
            room = UUID(hello["room"])
            student = verify(hello["token"], activity_id, room)
    except WebSocketDisconnect:
        return
    except (JWTError, ValueError, KeyError, TypeError, AttributeError, TimeoutError, HTTPException):
        await ws.close(1008)
        return

    check_url = f"{settings.CHAT_ADMISSION_URL}/api/activities/{activity_id}/discussion/subscription-check"
    admission = {"room": str(room), "token": hello["token"]}
    private_channel = f"chat.private.{room}.{student}"
    queue = asyncio.Queue(maxsize=64)
    async with Redis.from_url(settings.REDIS_URL, decode_responses=True) as redis, redis.pubsub() as sub, httpx.AsyncClient(trust_env=False) as http:
        async def ingest():
            async for item in sub.listen():
                if item["type"] == "message":
                    queue.put_nowait((item["channel"], item["data"]))
                elif item["type"] == "subscribe":
                    # A second acknowledgement means redis-py reconnected and
                    # may have missed deletion. Force a new history sync.
                    return

        async def deliver():
            while True:
                channel, data = await queue.get()
                event = json.loads(data)
                if channel == private_channel:
                    if event["event_type"] != "chat.private.created":
                        return
                    check = await http.post(check_url, json=admission | {"private_message_id": str(UUID(event["entity_id"]))})
                    if check.status_code == 404:
                        continue
                    if check.status_code != 204:
                        return
                elif event["event_type"] == "chat.private.created":
                    return
                await asyncio.wait_for(ws.send_text(data), 5)
                if event["event_type"] == "chat.room.deleted":
                    return

        async def peer():
            # Ping/pong handled by the WebSocket transport.
            await ws.receive()

        tasks = []
        try:
            async with asyncio.timeout(5):
                for channel in (f"chat.room.{room}", private_channel):
                    await sub.subscribe(channel)
                    ack = await sub.get_message(timeout=5)
                    if not ack or ack["type"] != "subscribe" or ack["channel"] != channel:
                        return
                if not settings.CHAT_ADMISSION_URL:
                    return
                check = await http.post(check_url, json=admission)
                if check.status_code != 204:
                    return
                await ws.send_json({"type": "ready"})
            tasks = [asyncio.create_task(fn()) for fn in (ingest, deliver, peer)]
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
        except asyncio.QueueFull:
            logging.warning("Chat socket queue overflow, total %d", next(overflow_disconnects))
        except (RedisError, httpx.HTTPError, TimeoutError, WebSocketDisconnect):
            pass
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            try:
                await asyncio.wait_for(ws.close(), 5)
            except (WebSocketDisconnect, RuntimeError, TimeoutError):
                pass
