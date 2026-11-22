"""M1 exercises production routes, JWT auth, the writing feature and migrated PostgreSQL."""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import func
from sqlalchemy.exc import SQLAlchemyError
from sqlmodel import select

from app.core.config import settings
from app.core.security import create_access_token
from app.models import Activity, ActivityRegistration, AttendanceCheck, AttendanceWindow
from app.models.chat import (
    ChatDeletion,
    ChatMember,
    ChatMessage,
    ChatPinAction,
    ChatRoom,
    OutboxEvent,
)
from app.models.enums import ActivityStatus
from app.models.user import User
from app.services import activity_chat as chat
from tests.factories import assign_president, create_registration, create_student


def auth(student):
    return {"Authorization": "Bearer " + create_access_token({"sub": student.user_id})}


async def create(client, org, headers):
    result = await client.post(
        "/api/activities",
        headers=headers,
        json={"org_id": org.id, "type": "GENERAL", "title": "Synthetic activity"},
    )
    assert result.status_code == 201, result.text
    return result.json()


async def test_activity_discussion(
    client, db_session, test_organization, student_profile, monkeypatch
):
    org = test_organization
    manager = auth(student_profile)
    student = await create_student(db_session, name="Alice Student")
    reader = auth(student)
    await assign_president(db_session, student=student_profile, organization=org)
    activity = await create(client, org, manager)
    aid = activity["id"]
    start = datetime.now(timezone.utc) + timedelta(days=30)
    session = await client.post(
        f"/api/activities/{aid}/sessions",
        headers=manager,
        json={
            "session_date": start.date().isoformat(),
            "start_time": start.isoformat(),
            "end_time": (start + timedelta(hours=1)).isoformat(),
        },
    )
    assert session.status_code == 201, session.text
    publish = f"/api/activities/{aid}/publish"
    assert (await client.patch(publish, headers=manager)).status_code == 200
    assert (await client.patch(publish, headers=manager)).is_error
    assert await db_session.scalar(select(func.count()).select_from(ChatRoom)) == 1
    path = f"/api/activities/{aid}/discussion"
    link = (await client.get(path + "/announcement-link", headers=manager)).json()
    token = link["url"].split("token=")[1]
    monkeypatch.setattr(settings, "WRITING_ENABLED", True)
    body = ("Synthetic activity announcement. " * 20) + "\n" + link["announcement_line"]
    draft = (await client.post("/api/posts", headers=manager, json={"body": body})).json()
    published = await client.post(
        f"/api/posts/{draft['id']}/publish",
        headers=manager,
        json={"expected_version": draft["version"]},
    )
    assert published.status_code == 200 and published.json()["body"] == body
    payload = {"body": "Meeting point?", "client_message_id": str(uuid4())}
    messages = path + "/messages"
    for operation in [
        client.get(messages, headers=reader),
        client.post(messages, headers=reader, json=payload),
    ]:
        assert (await operation).status_code == 404
    join = "/api/discussions/join"
    assert (await client.post(join, json={"token": token})).status_code in (401, 403)
    assert (await client.post(join, headers=reader, json={"token": "invalid"})).status_code == 404
    for headers in (manager, reader, reader):
        assert (await client.post(join, headers=headers, json={"token": token})).status_code == 200
    assert await db_session.scalar(select(func.count()).select_from(ChatMember)) == 2
    assert await db_session.scalar(select(func.count()).select_from(ActivityRegistration)) == 0
    text = (await client.post(messages, headers=reader, json=payload)).json()
    assert text["sequence"] > 0 and not text["president_post"]
    assert (text["sender_id"], text["sender_name"]) == (student.id, "Alice Student")
    assert {"email", "phone", "student_id", "user_id"}.isdisjoint(text)
    assert (await client.post(messages, headers=reader, json=payload)).json() == text
    assert (
        await client.post(messages, headers=reader, json=dict(payload, body="Changed"))
    ).status_code == 409
    notice = dict(payload, kind="notice", body="North gate")
    assert (await client.post(messages, headers=reader, json=notice)).status_code == 403
    official = (await client.post(messages, headers=manager, json=notice)).json()
    assert official["sequence"] > text["sequence"] and official["president_post"]
    assert official["sender_name"] == (await db_session.get(User, student_profile.user_id)).name
    for headers, seq, status in [(reader, official["sequence"], 403), (manager, text["sequence"], 404), (manager, official["sequence"], 200)]:
        assert (
            await client.put(path + "/pin", headers=headers, json={"sequence": seq})
        ).status_code == status
    page = (await client.get(messages, headers=reader, params={"limit": 1})).json()
    assert page["messages"] == [text] and page["pin"]["sequence"] == official["sequence"]
    assert (
        await client.put(path + "/pin", headers=manager, json={"sequence": None})
    ).status_code == 200
    page = (await client.get(messages, params={"after_sequence": text["sequence"]}, headers=reader)).json()
    assert page["messages"] == [official] and page["pin"]["sequence"] is None
    for seq in (official["sequence"], text["sequence"]):
        assert (
            await client.put(path + "/read-state", headers=reader, json={"sequence": seq})
        ).json()["last_seen_sequence"] == official["sequence"]
    stored = await db_session.get(Activity, aid)
    reg = await create_registration(db_session, activity=stored, student=student)
    window = AttendanceWindow(session_id=session.json()["id"], window_number=1, qr_token=uuid4().hex,
                              opens_at=start, closes_at=start + timedelta(hours=1))
    db_session.add(window)
    await db_session.flush()
    check = AttendanceCheck(window_id=window.id, student_id=student.id)
    db_session.add(check)
    await db_session.flush()
    attendance_before = check.model_dump()
    registration_before = reg.model_dump()
    for status in (
        ActivityStatus.PUBLISHED,
        ActivityStatus.COMPLETED,
        ActivityStatus.CANCELLED,
        ActivityStatus.ARCHIVED,
    ):
        stored.status = status
        await db_session.commit()
        assert (await client.get(messages, headers=reader)).json()["room_id"] == text["room_id"]
    for headers, confirmation, status in [
        (reader, chat.CONFIRM_DELETE, 403),
        (manager, "", 422),
        (manager, chat.CONFIRM_DELETE, 204),
    ]:
        result = await client.request(
            "DELETE", path, headers=headers, json={"confirmation": confirmation}
        )
        assert result.status_code == status, result.text
    assert (await client.post(join, headers=reader, json={"token": token})).status_code == 404
    assert (await client.post(path + "/recover", headers=manager)).status_code == 404
    for model in (ChatRoom, ChatMember, ChatMessage, ChatPinAction):
        assert await db_session.scalar(select(func.count()).select_from(model)) == 0
    assert (await db_session.exec(select(OutboxEvent.event_type))).all() == ["chat.room.deleted"]
    assert await db_session.get(ChatDeletion, aid)
    await db_session.refresh(check)
    assert check.model_dump() == attendance_before
    await db_session.refresh(reg)
    assert reg.model_dump() == registration_before
    await db_session.refresh(stored)
    assert reg.activity_id == aid and stored.status == ActivityStatus.ARCHIVED


@pytest.mark.parametrize("lost_ack", [False, True])
async def test_provision_recovery(
    client, db_session, test_organization, student_profile, monkeypatch, lost_ack
):
    await assign_president(db_session, student=student_profile, organization=test_organization)
    provision = chat.provision

    async def fail(db, activity_id):
        if lost_ack:
            await provision(db, activity_id)
        raise SQLAlchemyError("synthetic provisioning failure")

    headers = auth(student_profile)
    with monkeypatch.context() as patch:
        patch.setattr(chat, "provision", fail)
        activity = await create(client, test_organization, headers)
    path = f"/api/activities/{activity['id']}/discussion"
    if not lost_ack:
        assert activity["discussion_status"] == chat.UNAVAILABLE
        assert (await client.get(path + "/announcement-link", headers=headers)).status_code == 503
    first = await client.post(path + "/recover", headers=headers)
    assert first.status_code == 200
    assert (await client.post(path + "/recover", headers=headers)).json() == first.json()
    assert (await db_session.exec(select(OutboxEvent.event_type))).all() == ["chat.room.created"]


async def test_limits_and_manager_scope(
    client, db_session, test_organization, student_profile, admin_token
):
    president = auth(student_profile)
    admin = {"Authorization": "Bearer " + admin_token}
    role = await assign_president(
        db_session, student=student_profile, organization=test_organization
    )
    legacy = await create(client, test_organization, admin)
    assert (
        await client.post(f"/api/activities/{legacy['id']}/discussion/recover", headers=president)
    ).status_code == 404
    activity = await create(client, test_organization, president)
    path = f"/api/activities/{activity['id']}/discussion"
    link = (await client.get(path + "/announcement-link", headers=president)).json()
    token = {"token": link["url"].split("token=")[1]}
    assert (
        await client.post("/api/discussions/join", headers=admin, json=token)
    ).status_code == 403
    await client.post("/api/discussions/join", headers=president, json=token)
    messages = path + "/messages"
    for invalid in (" \t", "a" * 4001, "bad\x00text"):
        result = await client.post(
            messages, headers=president, json={"body": invalid, "client_message_id": str(uuid4())}
        )
        assert result.status_code == 422
    assert (await client.get(messages + "?limit=101", headers=president)).status_code == 422
    assert (
        await client.put(path + "/read-state", headers=president, json={"sequence": 1})
    ).status_code == 422
    payload = {"body": "Synthetic notice", "client_message_id": str(uuid4()), "kind": "notice"}
    assert (await client.post(messages, headers=president, json=payload)).status_code == 201
    assert sorted((await db_session.exec(select(OutboxEvent.event_type))).all()) == [
        "chat.announcement.published",
        "chat.message.created",
        "chat.room.created",
    ]
    role.is_active = False
    await db_session.commit()
    assert (await client.post(messages, headers=president, json=payload)).status_code == 403
    assert (
        await client.put(path + "/pin", headers=president, json={"sequence": 1})
    ).status_code == 403
    for _ in range(59):
        payload = {"body": "Synthetic text", "client_message_id": str(uuid4())}
        assert (await client.post(messages, headers=president, json=payload)).status_code == 201
    assert (await client.post(messages, headers=president, json=payload)).status_code == 200
    assert (
        await client.post(
            messages, headers=president, json=dict(payload, client_message_id=str(uuid4()))
        )
    ).status_code == 429
