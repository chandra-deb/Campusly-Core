from uuid import uuid4

import pytest
from pydantic import SecretStr
from sqlalchemy import func
from sqlalchemy.exc import SQLAlchemyError
from sqlmodel import select

from app.core.config import settings
from app.models.activity import Activity
from app.models.chat import ChatRoom
from app.models.organization_role import OrganizationRole
from app.models.personal_action import PersonalActionReceipt
from app.services import personal_actions
from tests.factories import assign_president, create_organization


@pytest.fixture
def enabled(monkeypatch):
    monkeypatch.setattr(settings, "PERSONAL_ASSISTANT_KEY", SecretStr("synthetic-test-key-" * 2))


async def open_actions(client, org_id, headers):
    root = f"/api/organizations/{org_id}/personal-assistant/v1"
    result = await client.post(root + "/conversations", headers=headers)
    assert result.status_code == 201
    return f"{root}/conversations/{result.json()['id']}/actions"


def creation_request():
    return {
        "action_id": str(uuid4()),
        "action": {
            "kind": "create_activity",
            "title": "Synthetic Python Workshop",
            "description": "Practise with sample exercises.",
            "activity_type": "WORKSHOP",
            "capacity": 18,
        },
    }


@pytest.mark.asyncio
async def test_creation_requires_exact_confirmation_and_returns_original_receipt(
    client, db_session, student_profile, student_token, enabled
):
    org = await create_organization(db_session)
    other_org = await create_organization(db_session)
    await assign_president(db_session, student=student_profile, organization=org)
    await assign_president(db_session, student=student_profile, organization=other_org)
    await db_session.commit()
    org_id, actor_id = org.id, student_profile.id
    headers = {"Authorization": f"Bearer {student_token}"}
    actions = await open_actions(client, org_id, headers)
    other_actions = await open_actions(client, other_org.id, headers)
    request = creation_request()

    preview = await client.post(actions + "/preview", headers=headers, json=request)
    assert preview.status_code == 200, preview.text
    assert preview.json()["action"] == request["action"]
    assert (await db_session.exec(select(func.count(Activity.id)).where(Activity.org_id == org_id))).one() == 0
    confirmed = {**request, "approval": preview.json()["approval"]}
    changed = {**confirmed, "action": {**request["action"], "capacity": 99}}
    invalid = await client.post(actions + "/confirm", headers=headers, json=changed)
    assert invalid.status_code == 409
    wrong = await client.post(other_actions + "/confirm", headers=headers, json=confirmed)
    assert wrong.status_code == 409

    first = await client.post(actions + "/confirm", headers=headers, json=confirmed)
    assert first.status_code == 200, first.text
    replay = await client.post(actions + "/confirm", headers=headers, json=confirmed)
    assert replay.status_code == 200 and replay.json() == first.json()
    receipt = first.json()
    activity = (await db_session.exec(select(Activity).where(Activity.org_id == org_id))).one()
    assert receipt["activity_id"] == activity.id
    assert activity.status.value == "DRAFT" and activity.max_participants == 18
    assert activity.title == request["action"]["title"]
    assert activity.discussion_pending is False
    assert (await db_session.exec(select(ChatRoom).where(ChatRoom.activity_id == activity.id))).one()
    audit = (await db_session.exec(select(PersonalActionReceipt).where(PersonalActionReceipt.org_id == org_id))).one()
    assert audit.actor_id == actor_id and audit.activity_id == activity.id
    assert len(audit.payload_digest) == 64


@pytest.mark.asyncio
async def test_expired_and_revoked_approvals_never_create(
    client, db_session, student_profile, student_token, enabled, monkeypatch
):
    org = await create_organization(db_session)
    role = await assign_president(db_session, student=student_profile, organization=org)
    await db_session.commit()
    org_id, role_id = org.id, role.id
    headers = {"Authorization": f"Bearer {student_token}"}
    actions = await open_actions(client, org_id, headers)
    request = creation_request()
    now = int(personal_actions.time())
    monkeypatch.setattr(personal_actions, "time", lambda: now)
    preview = await client.post(actions + "/preview", headers=headers, json=request)
    pending = {**request, "approval": preview.json()["approval"]}
    monkeypatch.setattr(personal_actions, "time", lambda: now + personal_actions.APPROVAL_SECONDS)
    expired = await client.post(actions + "/confirm", headers=headers, json=pending)
    assert expired.status_code == 409
    assert "expired" in expired.text
    monkeypatch.setattr(personal_actions, "time", lambda: now)

    role = await db_session.get(OrganizationRole, role_id)
    role.is_active = False
    await db_session.commit()
    revoked = await client.post(actions + "/confirm", headers=headers, json=pending)
    assert revoked.status_code == 403
    assert (await db_session.exec(select(func.count(Activity.id)).where(Activity.org_id == org_id))).one() == 0


@pytest.mark.asyncio
async def test_creation_and_receipt_rollback_together(
    client, db_session, student_profile, student_token, enabled, monkeypatch
):
    org = await create_organization(db_session)
    await assign_president(db_session, student=student_profile, organization=org)
    await db_session.commit()
    org_id = org.id
    headers = {"Authorization": f"Bearer {student_token}"}
    actions = await open_actions(client, org_id, headers)
    request = creation_request()
    response = await client.post(actions + "/preview", headers=headers, json=request)
    pending = {**request, "approval": response.json()["approval"]}
    provision = personal_actions.activity_chat.provision

    async def fail_after_provision(*args, **kwargs):
        await provision(*args, **kwargs)
        raise SQLAlchemyError("synthetic write failure")

    with monkeypatch.context() as scoped:
        scoped.setattr(personal_actions.activity_chat, "provision", fail_after_provision)
        failure = await client.post(actions + "/confirm", headers=headers, json=pending)
    assert failure.status_code == 503
    assert "synthetic write failure" not in failure.text
    assert (await db_session.exec(select(func.count(Activity.id)).where(Activity.org_id == org_id))).one() == 0
    assert (await db_session.exec(select(func.count(PersonalActionReceipt.action_id)))).one() == 0
    retried = await client.post(actions + "/confirm", headers=headers, json=pending)
    assert retried.status_code == 200, retried.text


@pytest.mark.asyncio
@pytest.mark.parametrize(("action_kind", "message_kind", "events"), [
    ("publish_notice", "notice", {"chat.message.created", "chat.announcement.published"}),
    ("send_group_message", "text", {"chat.message.created"}),
])
async def test_post_confirmation_binds_exact_room_and_posts_as_the_president(
    client, db_session, student_profile, student_token, enabled, monkeypatch, action_kind, message_kind, events
):
    from app.models.chat import ChatMember, ChatMessage, OutboxEvent
    from tests.factories import create_activity

    org = await create_organization(db_session)
    role = await assign_president(db_session, student=student_profile, organization=org)
    workshop = await create_activity(db_session, org=org, title="Synthetic Notice Workshop")
    other = await create_activity(db_session, org=org, title="Different Workshop")
    workshop.discussion_pending = other.discussion_pending = True
    await db_session.flush()
    room = await personal_actions.activity_chat.provision(db_session, workshop.id, commit=False)
    other_room = await personal_actions.activity_chat.provision(db_session, other.id, commit=False)
    db_session.add(ChatMember(room_id=room.id, student_id=student_profile.id))
    db_session.add(ChatMember(room_id=other_room.id, student_id=student_profile.id))
    await db_session.commit()
    org_id, role_id, actor_id, activity_id = org.id, role.id, student_profile.id, workshop.id
    room_id = room.id
    headers = {"Authorization": f"Bearer {student_token}"}
    actions = await open_actions(client, org_id, headers)
    data = {
        "action_id": str(uuid4()),
        "action": {"kind": action_kind, "activity_id": activity_id, "body": "Meet in the synthetic lab?"},
    }

    now = int(personal_actions.time())
    monkeypatch.setattr(personal_actions, "time", lambda: now)
    preview = await client.post(actions + "/preview", headers=headers, json=data)
    assert preview.status_code == 200, preview.text
    details = preview.json()
    assert details["activity_title"] == workshop.title and details["sender"]
    assert details["action"]["room_id"] == str(room.id)
    assert (await db_session.exec(select(func.count(ChatMessage.id)))).one() == 0

    exact = {**data, "action": details["action"], "approval": details["approval"]}
    for change in (
        {"room_id": str(other_room.id)},
        {"activity_id": other.id},
        {"body": "Meet outside instead."},
    ):
        changed = {**exact, "action": {**exact["action"], **change}}
        rejected = await client.post(actions + "/confirm", headers=headers, json=changed)
        assert rejected.status_code == 409

    private = {**data, "action": {**data["action"], "body": "/private synthetic text"}}
    assert (await client.post(actions + "/preview", headers=headers, json=private)).status_code == 422

    monkeypatch.setattr(personal_actions, "time", lambda: now + personal_actions.APPROVAL_SECONDS)
    assert (await client.post(actions + "/confirm", headers=headers, json=exact)).status_code == 409
    monkeypatch.setattr(personal_actions, "time", lambda: now)

    membership = await db_session.get(ChatMember, (room_id, actor_id))
    await db_session.delete(membership)
    await db_session.commit()
    assert (await client.post(actions + "/confirm", headers=headers, json=exact)).status_code == 404
    db_session.add(ChatMember(room_id=room_id, student_id=actor_id))
    await db_session.commit()

    response = await client.post(actions + "/confirm", headers=headers, json=exact)
    assert response.status_code == 200, response.text
    replay = await client.post(actions + "/confirm", headers=headers, json=exact)
    assert replay.status_code == 200 and replay.json() == response.json()
    message = (await db_session.exec(select(ChatMessage))).one()
    assert str(message.id) == response.json()["result_id"]
    assert (message.kind, message.sender_id, message.room_id) == (message_kind, actor_id, room_id)
    assert message.president_post and message.private_owner_id is None
    assert message.body == data["action"]["body"]
    assert set((await db_session.exec(select(OutboxEvent.event_type).where(
        OutboxEvent.entity_id == message.id,
    ))).all()) == events

    role = await db_session.get(OrganizationRole, role_id)
    role.is_active = False
    await db_session.commit()
    assert (await client.post(actions + "/confirm", headers=headers, json=exact)).status_code == 403
