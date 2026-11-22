"""Functional privacy and bounded-queue checks against the isolated loopback launcher."""
import asyncio
from contextlib import AsyncExitStack
import json
import os
from uuid import uuid4

import httpx
from redis.asyncio import Redis
from redis.exceptions import AuthenticationError, NoPermissionError
from urllib.parse import urlsplit
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed

from app.services.activity_chat import CONFIRM_DELETE
from scripts.m2.client import rooms, send, subscribe


async def until(ws, entity, *, public_only=False):
    while True:
        event = json.loads(await ws.recv())
        if public_only:
            assert event["event_type"] != "chat.private.created", "Private metadata reached an unrelated socket"
        if event["entity_id"] == entity:
            return event


async def main():
    async with asyncio.timeout(45), AsyncExitStack() as stack:
        http = await stack.enter_async_context(httpx.AsyncClient(base_url=os.environ["LAB_API"]))
        (path,), actors = await rooms(http, 1, actors=4)
        manager, owner, responder, outsider = actors
        seed = (await send(http, path, responder)).raise_for_status().json()
        assignment = path + f"/responders/{seed['sender_id']}"
        (await http.put(assignment, headers=manager, json={"enabled": True})).raise_for_status()

        async def socket(actor):
            ws = await subscribe(http, path, actor)
            stack.push_async_callback(ws.close)
            return ws

        president_ws, owner_ws, responder_ws, outsider_ws = [await socket(a) for a in actors]
        async def inquiry(body):
            response = await http.post(path + "/messages", headers=owner, json=dict(
                body=body, visibility="private", client_message_id=str(uuid4())))
            return response.raise_for_status().json()

        private = await inquiry("Synthetic inquiry")
        authorized = [await until(ws, private["id"]) for ws in (president_ws, owner_ws, responder_ws)]
        assert authorized[0] == authorized[1] == authorized[2]
        await owner_ws.close()
        (await http.put(assignment, headers=manager, json={"enabled": False})).raise_for_status()
        followup = await inquiry("Offline follow-up")
        await until(president_ws, followup["id"])
        redis = await stack.enter_async_context(Redis.from_url(os.environ["REDIS_URL"]))
        port = urlsplit(os.environ["REDIS_URL"]).port
        anonymous = await stack.enter_async_context(Redis(host="127.0.0.1", port=port))
        try:
            await anonymous.ping()
        except AuthenticationError:
            pass
        else:
            raise AssertionError("Unauthenticated Redis connection")
        password = uuid4().hex
        await redis.execute_command("ACL", "SETUSER", "roomreader", "on", ">" + password,
                                    "+subscribe", "+ping", "&chat.room.*")
        limited = await stack.enter_async_context(Redis(host="127.0.0.1", port=port,
                                                        username="roomreader", password=password))
        async with limited.pubsub() as sub:
            await sub.subscribe(f"chat.room.{seed['room_id']}")
            assert (await sub.get_message(timeout=2))["type"] == "subscribe"
            await sub.subscribe(f"chat.private.{seed['room_id']}.{private['sender_id']}")
            try:
                await sub.get_message(timeout=2)
            except NoPermissionError:
                pass
            else:
                raise AssertionError("Public Redis listener subscribed to private traffic")
        # Recreate an already queued event reaching a previously entitled socket after revocation.
        channel = f"chat.private.{seed['room_id']}.{seed['sender_id']}"
        assert await redis.publish(channel, json.dumps(authorized[0])) == 1
        fence = (await send(http, path, outsider)).raise_for_status().json()
        for ws in (responder_ws, outsider_ws):
            await until(ws, fence["id"], public_only=True)
        owner_ws = await socket(owner)
        async def since(actor, cursor):
            page = await http.get(path + "/messages", headers=actor, params={"after_sequence": cursor})
            return page.raise_for_status().json()["messages"]
        assert await since(owner, private["sequence"]) == [followup, fence]
        assert await since(responder, seed["sequence"]) == [fence]

        # Stall private delivery authorization and fill exactly one socket's bounded queue.
        owner_channel = f"chat.private.{seed['room_id']}.{private['sender_id']}"
        engine = create_async_engine(os.environ["DATABASE_URL"])
        stack.push_async_callback(engine.dispose)
        async with engine.begin() as db:
            await db.execute(text("SELECT id FROM chat_rooms WHERE id=:room FOR UPDATE"),
                             {"room": seed["room_id"]})
            async with redis.pipeline(transaction=False) as pipe:
                for _ in range(68):
                    pipe.publish(owner_channel, json.dumps(authorized[0]))
                await pipe.execute()
            try:
                await asyncio.wait_for(owner_ws.recv(), 3)
            except ConnectionClosed:
                pass
            else:
                raise AssertionError("Stalled socket survived queue overflow")
        owner_ws = await socket(owner)
        assert await since(owner, private["sequence"]) == [followup, fence]

        ticket = (await http.post(path + "/subscription-token", headers=owner)).json()
        (await http.request("DELETE", path, headers=manager, json={"confirmation": CONFIRM_DELETE})).raise_for_status()
        for ws in (owner_ws, president_ws, responder_ws, outsider_ws):
            assert (await until(ws, seed["room_id"]))["event_type"] == "chat.room.deleted"
        async with connect(os.environ["LAB_WS"] + path + "/ws") as stale:
            await stale.send(json.dumps(dict(room=ticket["room_id"], token=ticket["token"])))
            try:
                await stale.recv()
            except ConnectionClosed:
                pass
            else:
                raise AssertionError("Deleted room admitted stale ticket")
        print("PASS: four actors, scoped private delivery, queued revocation, bounded queue, reconnect, deletion")


if __name__ == "__main__":
    asyncio.run(main())
