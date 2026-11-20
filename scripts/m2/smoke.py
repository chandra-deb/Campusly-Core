import asyncio
import json
import os
from uuid import uuid4

import httpx
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed

from app.services.activity_chat import CONFIRM_DELETE
from scripts.m2.client import rooms, send, subscribe


async def main():
    async with asyncio.timeout(60), httpx.AsyncClient(base_url=os.environ["LAB_API"]) as http:
        (room,), actors = await rooms(http, 1)
        a, b = [await subscribe(http, room, actor) for actor in actors]
        async def receive(ws, kind):
            while True:
                event = json.loads(await ws.recv())
                if event["event_type"] == kind:
                    return event
        key = uuid4()
        msg = (await send(http, room, actors[0], key=key)).raise_for_status().json()
        events = [await receive(ws, "chat.message.created") for ws in (a, b)]
        assert events[0] == events[1] and events[0]["entity_id"] == msg["id"]
        await b.close()
        assert (await send(http, room, actors[0], key=key)).status_code == 200
        missed = (await send(http, room, actors[1])).raise_for_status().json()
        assert (await receive(a, "chat.message.created"))["entity_id"] == missed["id"]
        b = await subscribe(http, room, actors[1])
        history = await http.get(room + "/messages", params={"after_sequence": msg["sequence"]},
                                 headers=actors[1])
        assert history.raise_for_status().json()["messages"] == [missed]
        old = (await http.post(room + "/subscription-token", headers=actors[0])).json()
        res = await http.request("DELETE", room, headers=actors[0], json={"confirmation": CONFIRM_DELETE})
        res.raise_for_status()
        for ws in (a, b):
            assert json.loads(await ws.recv())["event_type"] == "chat.room.deleted"
            try:
                await ws.recv()
            except ConnectionClosed:
                continue
            raise AssertionError("Deleted room still open")
        assert (await http.post(room + "/subscription-token", headers=actors[0])).status_code == 404
        async with connect(os.environ["LAB_WS"] + room + "/ws") as stale:
            await stale.send(json.dumps({"room": old["room_id"], "token": old["token"]}))
            try:
                await stale.recv()
            except ConnectionClosed:
                pass
            else:
                raise AssertionError("A deleted room admitted an unexpired ticket")
        print("PASS: two subscribers, duplicate retry, offline history, deletion and denied reissue")


if __name__ == "__main__":
    asyncio.run(main())
