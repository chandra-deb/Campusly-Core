"""Real HTTP lifecycle across two Uvicorn processes on the same disposable PostgreSQL."""

import asyncio
from contextlib import asynccontextmanager
import os
import socket
import subprocess
import sys
from uuid import uuid4

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.config import settings
from app.core.security import create_access_token
from app.models.chat import OutboxEvent
from app.models.user import User
from app.services.activity_chat import CONFIRM_DELETE
from tests.database import temporary_postgres
from tests.factories import assign_president, create_organization, create_student
from tests.migrations import migrate


@asynccontextmanager
async def api_process(url):
    env = {
        "PATH": os.environ["PATH"],
        "CAMS_ENV_FILE": os.devnull,
        "DATABASE_URL": url.render_as_string(hide_password=False),
        "SECRET_KEY": settings.SECRET_KEY,
        "FRONTEND_BASE_URL": "https://cams.example.test",
    }
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        port = listener.getsockname()[1]
        process = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "app.main:app",
                "--fd",
                str(listener.fileno()),
                "--lifespan",
                "off",
                "--no-access-log",
            ],
            pass_fds=(listener.fileno(),),
            env=env,
        )
        try:
            async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", timeout=10) as client:
                async with asyncio.timeout(30):
                    while process.poll() is None:
                        try:
                            if (await client.get("/", timeout=0.5)).is_success:
                                break
                        except httpx.TransportError:
                            pass
                        await asyncio.sleep(0.05)
                    else:
                        raise RuntimeError("Test API exited before serving requests")
                yield client
        finally:
            process.terminate()
            process.wait(timeout=15)


def headers(student):
    return {"Authorization": "Bearer " + create_access_token({"sub": student.user_id})}


async def test_committed_races_and_restart():
    with temporary_postgres() as url:
        engine = create_async_engine(url, connect_args={"server_settings": {"lock_timeout": "5s"}})
        try:
            async with engine.connect() as conn:
                await conn.run_sync(migrate)
            async with AsyncSession(engine, expire_on_commit=False) as db:
                orgs = [await create_organization(db) for _ in range(2)]
                presidents = [await create_student(db) for _ in orgs]
                student = await create_student(db)
                for org, president in zip(orgs, presidents):
                    await assign_president(db, student=president, organization=org)
                await db.commit()
                owner, other = map(headers, presidents)
                reader = headers(student)
                async with api_process(url) as client:
                    paths = []
                    for org, actor in zip(orgs, (owner, other)):
                        if actor == other:
                            async with engine.begin() as conn:
                                await conn.execute(
                                    text(
                                        "ALTER TABLE outbox_events ADD CONSTRAINT test_provision_fault "
                                        "CHECK (event_type <> 'chat.room.created') NOT VALID"
                                    )
                                )
                        res = await client.post(
                            "/api/activities",
                            headers=actor,
                            json={"org_id": org.id, "type": "GENERAL", "title": "Restart fixture"},
                        )
                        assert res.status_code == 201, res.text
                        paths.append(f"/api/activities/{res.json()['id']}/discussion")
                    path, foreign = paths
                    assert res.json()["discussion_status"] == "Discussion temporarily unavailable"
                    async with engine.begin() as conn:
                        await conn.execute(
                            text("ALTER TABLE outbox_events DROP CONSTRAINT test_provision_fault")
                        )
                    recoveries = await asyncio.gather(
                        *(client.post(foreign + "/recover", headers=other) for _ in range(4))
                    )
                    assert all(
                        r.status_code == 200 and r.json() == recoveries[0].json()
                        for r in recoveries
                    )
                    assert (
                        await db.exec(
                            select(OutboxEvent.event_type).where(OutboxEvent.org_id == orgs[1].id)
                        )
                    ).all() == ["chat.room.created"]
                    await db.commit()  # Release the inspection lock before injecting the next DDL fault.
                    assert (
                        await client.get(foreign + "/announcement-link", headers=owner)
                    ).status_code == 403
                    assert (
                        await client.post(foreign + "/recover", headers=owner)
                    ).status_code == 403
                    link = (await client.get(path + "/announcement-link", headers=owner)).json()
                    token = {"token": link["url"].split("token=")[1]}
                    joins = await asyncio.gather(
                        *(
                            client.post("/api/discussions/join", headers=h, json=token)
                            for h in (reader, reader, owner)
                        )
                    )
                    assert all(res.status_code == 200 for res in joins)
                    assert (
                        await client.get(foreign + "/messages", headers=reader)
                    ).status_code == 404
                    messages = path + "/messages"
                    payload = {"client_message_id": str(uuid4()), "body": "Synthetic question"}
                    async with engine.begin() as conn:
                        await conn.execute(
                            text(
                                "ALTER TABLE outbox_events ADD CHECK (event_type <> 'chat.message.created')"
                            )
                        )
                    assert (
                        await client.post(messages, headers=reader, json=payload)
                    ).status_code == 503
                    assert (await client.get(messages, headers=reader)).json()["messages"] == []
                    async with engine.begin() as conn:
                        await conn.execute(
                            text(
                                "ALTER TABLE outbox_events DROP CONSTRAINT outbox_events_event_type_check"
                            )
                        )
                    retries = await asyncio.gather(
                        *(client.post(messages, headers=reader, json=payload) for _ in range(6))
                    )
                    assert sorted(r.status_code for r in retries) == [200] * 5 + [201]
                    first = retries[0].json()
                    assert first["sequence"] > 0 and all(r.json() == first for r in retries)
                    posted = await asyncio.gather(
                        *(
                            client.post(
                                messages,
                                headers=owner,
                                json={
                                    **payload,
                                    "body": "Synthetic reply",
                                    "client_message_id": str(uuid4()),
                                },
                            )
                            for _ in range(6)
                        )
                    )
                    sequences = sorted(r.json()["sequence"] for r in posted)
                    assert len(set(sequences)) == 6 and sequences[0] > first["sequence"]
                    joined = (await client.get("/api/me/discussions", headers=reader)).json()
                    assert [row["room_id"] for row in joined] == [first["room_id"]]
                async with api_process(url) as client:
                    # A new authenticated session on a new API process reads durable membership.
                    reader = {"Authorization": "Bearer " + create_access_token({
                        "sub": student.user_id, "jti": str(uuid4()),
                    })}
                    assert (await client.get("/api/me/discussions", headers=reader)).json() == joined
                    assert (
                        await client.post(messages, headers=reader, json=payload)
                    ).json() == first
                    recovered = (
                        await client.get(messages, params={"after_sequence": first["sequence"]}, headers=reader)
                    ).json()
                    assert [m["sequence"] for m in recovered["messages"]] == sequences
                    assert all(m["sender_name"] == presidents[0].user.name for m in recovered["messages"])
                    # The other organization's president is only an ordinary member here.
                    await client.post("/api/discussions/join", headers=other, json=token)
                    assert (
                        await client.post(
                            messages, headers=other, json={**payload, "kind": "notice"}
                        )
                    ).status_code == 403
                    gone, concurrent_send = await asyncio.gather(
                        client.request(
                            "DELETE", path, headers=owner, json={"confirmation": CONFIRM_DELETE}
                        ),
                        client.post(
                            messages,
                            headers=reader,
                            json={**payload, "client_message_id": str(uuid4())},
                        ),
                    )
                    assert gone.status_code == 204 and concurrent_send.status_code in (201, 404)
                    assert (await client.post(path + "/recover", headers=owner)).status_code == 404
                    assert (await client.get(messages, headers=owner)).status_code == 404
                    room_events = await db.exec(
                        select(OutboxEvent.event_type).where(OutboxEvent.org_id == orgs[0].id)
                    )
                    assert room_events.all() == ["chat.room.deleted"]
                    user = await db.get(User, student.user_id)
                    user.is_active = False
                    await db.commit()
                    assert (
                        await client.post("/api/discussions/join", headers=reader, json=token)
                    ).status_code == 401
        finally:
            await engine.dispose()
