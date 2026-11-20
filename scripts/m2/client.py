"""Synthetic actors and real HTTP/WebSocket entry points for loopback checks."""
import json
import os
from uuid import uuid4

from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine
from sqlmodel.ext.asyncio.session import AsyncSession
from websockets.asyncio.client import connect

from app.core.security import create_access_token
from tests.factories import assign_president, create_organization, create_student


async def rooms(http, count, actors=2):
    url = make_url(os.environ["DATABASE_URL"])
    if (not url.database.startswith("cams_test_") or not os.environ.get("LAB_API")
            or os.environ.get("CAMS_ENV_FILE") != "/dev/null"):
        raise RuntimeError("Use the disposable M2 launcher")
    engine = create_async_engine(url)
    try:
        async with AsyncSession(engine, expire_on_commit=False) as db:
            org = await create_organization(db)
            students = [await create_student(db) for _ in range(actors)]
            await assign_president(db, student=students[0], organization=org)
            await db.commit()
            headers = [{"Authorization": "Bearer " + create_access_token({"sub": s.user_id})}
                       for s in students]
    finally:
        await engine.dispose()
    paths = []
    for _ in range(count):
        res = await http.post("/api/activities", headers=headers[0],
                              json={"org_id": org.id, "type": "GENERAL", "title": "Synthetic room"})
        path = f"/api/activities/{res.raise_for_status().json()['id']}/discussion"
        res = await http.get(path + "/announcement-link", headers=headers[0])
        token = res.raise_for_status().json()["url"].split("token=")[1]
        for actor in headers:
            (await http.post("/api/discussions/join", headers=actor, json={"token": token})).raise_for_status()
        paths.append(path)
    return paths, headers


async def subscribe(http, path, actor):
    res = await http.post(path + "/subscription-token", headers=actor)
    ticket = res.raise_for_status().json()
    ws = await connect(os.environ["LAB_WS"] + path + "/ws", compression=None)
    try:
        await ws.send(json.dumps({"room": ticket["room_id"], "token": ticket["token"]}))
        if json.loads(await ws.recv()) != {"type": "ready"}:
            raise ValueError("Subscription failed")
        return ws
    except BaseException:
        await ws.close()
        raise


async def send(http, path, actor, body="Synthetic message", key=None):
    return await http.post(path + "/messages", headers=actor,
                           json={"client_message_id": str(key or uuid4()), "body": body})
