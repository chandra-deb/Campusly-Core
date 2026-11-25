from uuid import uuid4

import pytest
from pydantic import SecretStr
from sqlalchemy import delete, func
from sqlmodel import select

from app.core.config import settings
from app.core.security import create_access_token
from app.models.personal_conversation import PersonalConversation, PersonalTurn
from app.services import personal_assistant
from tests.factories import assign_president, create_organization, create_student


@pytest.fixture
def enabled(monkeypatch):
    monkeypatch.setattr(settings, "PERSONAL_ASSISTANT_KEY", SecretStr("synthetic-test-key-" * 2))


@pytest.mark.asyncio
async def test_saved_history_replay_scope_and_hard_delete(
    client, db_session, student_profile, student_token, enabled, monkeypatch
):
    org = await create_organization(db_session)
    elsewhere = await create_organization(db_session)
    original_role = await assign_president(db_session, student=student_profile, organization=org)
    await assign_president(db_session, student=student_profile, organization=elsewhere)
    successor = await create_student(db_session)
    await db_session.commit()
    root = f"/api/organizations/{org.id}/personal-assistant/v1"
    elsewhere_root = f"/api/organizations/{elsewhere.id}/personal-assistant/v1"
    headers = {"Authorization": f"Bearer {student_token}"}
    successor_headers = {"Authorization": f"Bearer {create_access_token({'sub': successor.user_id})}"}
    seen = []
    role_id, successor_id, org_id = original_role.id, successor.id, org.id

    async def generate(actor, organization, prompt, history):
        assert not db_session.in_transaction()
        seen.append(history)
        return "Synthetic answer"

    monkeypatch.setattr(personal_assistant, "request_reply", generate)
    response = await client.post(root + "/conversation", headers=headers)
    assert response.status_code == 200, response.text
    document = response.json()
    conversation = root + "/conversations/" + document["id"]
    assert document["turns"] == []
    payload = {"turn_id": str(uuid4()), "prompt": "Workshop"}
    first = await client.post(conversation + "/reply", headers=headers, json=payload)
    assert first.status_code == 200, first.text
    replay = await client.post(conversation + "/reply", headers=headers, json=payload)
    assert replay.json() == first.json()
    mismatch = await client.post(conversation + "/reply", headers=headers, json={**payload, "prompt": "Different"})
    assert mismatch.status_code == 409
    assert seen == [[]]
    reloaded = await client.post(root + "/conversation", headers=headers)
    assert reloaded.json()["id"] == document["id"]
    assert reloaded.json()["turns"] == [first.json()]
    follow_up = await client.post(conversation + "/reply", headers=headers,
                                  json={"turn_id": str(uuid4()), "prompt": "What about the second step?"})
    assert follow_up.is_success
    assert seen[1] == [{"prompt": "Workshop", "reply": "Synthetic answer"}]
    wrong_org = await client.get(elsewhere_root + "/conversations/" + document["id"], headers=headers)
    assert wrong_org.status_code == 404

    # A successor with the same organizational privilege still lacks ownership.
    from app.models.organization import Organization
    from app.models.organization_role import OrganizationRole
    from app.models.student import Student

    role = await db_session.get(OrganizationRole, role_id)
    role.is_active = False
    await db_session.flush()
    await assign_president(db_session, student=await db_session.get(Student, successor_id),
                           organization=await db_session.get(Organization, org_id))
    await db_session.commit()
    for method in ("GET", "DELETE"):
        denied = await client.request(method, conversation, headers=successor_headers)
        assert denied.status_code == 404
    assert (await client.get(conversation, headers=headers)).status_code == 403

    # Restore the first synthetic role for the owner's explicit deletion.
    role.is_active = True
    await db_session.commit()
    assert (await client.delete(conversation, headers=headers)).status_code == 204
    assert (await client.get(conversation, headers=headers)).status_code == 404
    assert (await db_session.exec(select(func.count()).select_from(PersonalTurn))).one() == 0
    fresh = await client.post(root + "/conversation", headers=headers)
    assert fresh.json()["id"] != document["id"]
    assert fresh.json()["turns"] == []


@pytest.mark.asyncio
async def test_deletion_during_generation_prevents_late_save(
    client, db_session, student_profile, student_token, enabled, monkeypatch
):
    org = await create_organization(db_session)
    await assign_president(db_session, student=student_profile, organization=org)
    await db_session.commit()
    root = f"/api/organizations/{org.id}/personal-assistant/v1"
    headers = {"Authorization": f"Bearer {student_token}"}
    opened = await client.post(root + "/conversation", headers=headers)
    conversation_id = opened.json()["id"]

    async def generate(actor, organization, prompt, history):
        from uuid import UUID

        await db_session.exec(delete(PersonalConversation).where(PersonalConversation.id == UUID(conversation_id)))
        await db_session.commit()
        return "Late reply"

    monkeypatch.setattr(personal_assistant, "request_reply", generate)
    failure = await client.post(f"{root}/conversations/{conversation_id}/reply", headers=headers,
                                json={"turn_id": str(uuid4()), "prompt": "Synthetic workshop"})
    assert failure.status_code == 404
    assert "Late reply" not in failure.text
    assert (await db_session.exec(select(func.count()).select_from(PersonalTurn))).one() == 0


@pytest.mark.asyncio
async def test_presidency_revoked_before_save(
    client, db_session, student_profile, student_token, enabled, monkeypatch
):
    from app.models.organization_role import OrganizationRole

    org = await create_organization(db_session)
    role = await assign_president(db_session, student=student_profile, organization=org)
    role_id = role.id
    await db_session.commit()
    root = f"/api/organizations/{org.id}/personal-assistant/v1"
    headers = {"Authorization": f"Bearer {student_token}"}
    opened = await client.post(root + "/conversation", headers=headers)

    async def generate(actor, organization, prompt, history):
        revoked = await db_session.get(OrganizationRole, role_id)
        revoked.is_active = False
        await db_session.commit()
        return "Late reply"

    monkeypatch.setattr(personal_assistant, "request_reply", generate)
    failure = await client.post(f"{root}/conversations/{opened.json()['id']}/reply", headers=headers,
                                json={"turn_id": str(uuid4()), "prompt": "Synthetic workshop"})
    assert failure.status_code == 403
    assert "Late reply" not in failure.text
    assert (await db_session.exec(select(func.count()).select_from(PersonalTurn))).one() == 0


@pytest.mark.asyncio
async def test_recent_context_limits_preserve_scoped_transcript(
    client, db_session, student_profile, student_token, enabled, monkeypatch
):
    org = await create_organization(db_session)
    await assign_president(db_session, student=student_profile, organization=org)
    await db_session.commit()
    root = f"/api/organizations/{org.id}/personal-assistant/v1/conversations"
    headers = {"Authorization": f"Bearer {student_token}"}
    contexts = []

    async def generate(actor, organization, prompt, history):
        assert not db_session.in_transaction()
        contexts.append(history)
        return "答" * 1333 if prompt.startswith("界") else "Synthetic answer"

    monkeypatch.setattr(personal_assistant, "request_reply", generate)

    async def create():
        response = await client.post(root, headers=headers)
        assert response.status_code == 201
        return f"{root}/{response.json()['id']}"

    async def send(conversation, prompt):
        result = await client.post(f"{conversation}/reply", headers=headers,
                                   json={"turn_id": str(uuid4()), "prompt": prompt})
        assert result.is_success, result.text

    chat = await create()
    for index in range(10):
        await send(chat, f"Step {index}")
    assert [item["prompt"] for item in contexts[-1]] == [f"Step {i}" for i in range(1, 9)]
    transcript = (await client.get(chat, headers=headers)).json()["turns"]
    assert [turn["prompt"] for turn in transcript] == [f"Step {i}" for i in range(10)]

    other = await create()
    wide = "界" * 666
    await send(other, wide + "A")
    assert contexts[-1] == []
    await send(other, wide + "B")
    await send(other, "Ask")
    assert [item["prompt"] for item in contexts[-1]] == [wide + "A", wide + "B"]
    await send(other, wide + "C")
    assert [item["prompt"] for item in contexts[-1]] == [wide + "B", "Ask"]
