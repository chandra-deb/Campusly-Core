from uuid import uuid4

import pytest
from pydantic import SecretStr

from app.core.config import settings
from app.services import personal_assistant
from tests.factories import assign_president, create_organization


@pytest.fixture
def enabled(monkeypatch):
    monkeypatch.setattr(settings, "PERSONAL_ASSISTANT_KEY", SecretStr("synthetic-test-key-" * 2))


@pytest.mark.asyncio
async def test_reads_live_presidencies_without_saving_them(
    client, db_session, student_profile, student_token, enabled, monkeypatch
):
    first = await create_organization(db_session, name="Workshop Society")
    second = await create_organization(db_session, name="Debate Society")
    await create_organization(db_session, name="Unrelated Society")
    await assign_president(db_session, student=student_profile, organization=first)
    second_role = await assign_president(db_session, student=student_profile, organization=second)
    await db_session.commit()
    org_id, actor_id = first.id, student_profile.id

    async def classify(request, actor, org, prompt):
        assert not db_session.in_transaction()
        assert (actor, org) == (actor_id, org_id)
        return personal_assistant.ScopedIntent(version=3, actor_id=actor, org_id=org, intent="managed_organizations")

    monkeypatch.setattr(personal_assistant, "intent_while_connected", classify)
    headers = {"Authorization": f"Bearer {student_token}"}
    root = f"/api/organizations/{org_id}/personal-assistant/v1"
    conversation = await client.post(root + "/conversation", headers=headers)
    path = root + "/conversations/" + conversation.json()["id"]
    payload = {"turn_id": str(uuid4()), "prompt": "Which organizations do I manage?", "campusly": True}
    reply = await client.post(path + "/reply", headers=headers, json=payload)
    assert reply.status_code == 200, reply.text
    assert [(s["label"], s["current"]) for s in reply.json()["sources"]] == [
        ("Debate Society", False), ("Workshop Society", True),
    ]
    assert reply.json()["transient"] is True
    assert reply.headers["cache-control"] == "no-store"
    assert (await client.get(path, headers=headers)).json()["turns"] == []

    second_role.is_active = False
    await db_session.commit()
    reply = await client.post(path + "/reply", headers=headers, json=payload)
    assert [s["label"] for s in reply.json()["sources"]] == ["Workshop Society"]
