"""Manually repeat the dispatcher failure check using the isolated lab Redis ACL."""
import asyncio
import json
import os

import httpx
from redis.asyncio import Redis
from sqlmodel import select

from app.core.database import async_session_maker
from app.models.chat import OutboxEvent
from scripts.m2.client import rooms, send, subscribe


async def main():
    async with asyncio.timeout(30), httpx.AsyncClient(base_url=os.environ["LAB_API"]) as http:
        (room,), actors = await rooms(http, 1)
        ws = await subscribe(http, room, actors[0])
        async with Redis.from_url(os.environ["REDIS_URL"]) as redis:
            try:
                await redis.execute_command("ACL", "SETUSER", "default", "-eval")
                msg = (await send(http, room, actors[0])).raise_for_status().json()
                query = select(OutboxEvent).where(OutboxEvent.entity_id == msg["id"])
                while True:
                    async with async_session_maker() as db:
                        event = (await db.exec(query)).one()
                        if event.attempts:
                            assert event.attempts == 1 and event.dispatched_at is None
                            break
                    await asyncio.sleep(0.02)
            finally:
                await redis.execute_command("ACL", "SETUSER", "default", "+eval")
        while True:
            event = json.loads(await ws.recv())
            if event["event_type"] == "chat.message.created":
                assert event["entity_id"] == msg["id"]
                break
        async with async_session_maker() as db:
            while True:
                saved = (await db.exec(query.execution_options(populate_existing=True))).one()
                if saved.dispatched_at:
                    assert saved.attempts == 2
                    break
                await asyncio.sleep(0.02)
        await ws.close()
        print("PASS: committed message survived denied Redis publication and arrived on retry")


if __name__ == "__main__":
    asyncio.run(main())
