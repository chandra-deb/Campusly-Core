from uuid import uuid4

import pytest
from pydantic import SecretStr

from app.core.config import settings
from app.core.security import create_access_token
from app.models.personal_conversation import PersonalConversation
from app.services import personal_assistant
from tests.factories import assign_president, create_organization, create_student


@pytest.fixture
def enabled(monkeypatch):
    monkeypatch.setattr(settings, "PERSONAL_ASSISTANT_KEY", SecretStr("synthetic-test-key-" * 2))


@pytest.mark.asyncio
async def test_manage_separate_conversations(
    client, db_session, student_profile, student_token, monkeypatch, enabled
):
    org = await create_organization(db_session)
    second_org = await create_organization(db_session)
    successor = await create_student(db_session)
    await assign_president(db_session, student=student_profile, organization=org)
    await assign_president(db_session, student=student_profile, organization=second_org)
    await assign_president(db_session, student=successor, organization=org)
    await db_session.commit()
    root = f"/api/organizations/{org.id}/personal-assistant/v1/conversations"
    other_root = f"/api/organizations/{second_org.id}/personal-assistant/v1/conversations"
    headers = {"Authorization": f"Bearer {student_token}"}
    other_actor = {"Authorization": f"Bearer {create_access_token({'sub': successor.user_id})}"}

    assert (await client.get(root, headers=headers)).json() == []
    first = await client.post(root, headers=headers)
    second = await client.post(root, headers=headers)
    assert first.status_code == second.status_code == 201
    first_id, second_id = first.json()["id"], second.json()["id"]
    first_url, second_url = f"{root}/{first_id}", f"{root}/{second_id}"
    assert first_id != second_id

    async def generate(actor, organization, prompt, history):
        return "Room, materials and check-in lead"

    monkeypatch.setattr(personal_assistant, "request_reply", generate)
    saved = await client.post(first_url + "/reply", headers=headers,
                              json={"turn_id": str(uuid4()), "prompt": "Workshop"})
    assert saved.status_code == 200
    renamed = await client.patch(first_url, headers=headers, json={"title": " Workshop plan "})
    assert renamed.json() == {"id": first_id, "title": "Workshop plan"}
    invalid = await client.patch(first_url, headers=headers, json={"title": "x" * 81})
    assert invalid.status_code == 422
    assert (await client.get(first_url, headers=headers)).json()["turns"] == [saved.json()]
    assert (await client.get(second_url, headers=headers)).json()["turns"] == []

    visible = (await client.get(root, headers=headers)).json()
    assert {item["id"]: item["title"] for item in visible} == {
        first_id: "Workshop plan", second_id: "New conversation",
    }
    assert (await client.get(root, headers=other_actor)).json() == []
    assert (await client.get(other_root, headers=headers)).json() == []
    assert (await client.patch(first_url, headers=other_actor, json={"title": "Other"})).status_code == 404
    assert (await client.delete(first_url, headers=other_actor)).status_code == 404
    assert (await client.get(other_root + "/" + first_id, headers=headers)).status_code == 404

    assert (await client.delete(first_url, headers=headers)).status_code == 204
    assert (await client.get(root, headers=headers)).json() == [{"id": second_id, "title": "New conversation"}]
    assert (await client.get(second_url, headers=headers)).is_success


@pytest.mark.asyncio
async def test_scope_conversation_cap(client, db_session, student_profile, student_token, enabled):
    org = await create_organization(db_session)
    await assign_president(db_session, student=student_profile, organization=org)
    db_session.add_all([
        PersonalConversation(org_id=org.id, owner_id=student_profile.id, title=f"Sample {index}")
        for index in range(20)
    ])
    await db_session.commit()

    root = f"/api/organizations/{org.id}/personal-assistant/v1/conversations"
    headers = {"Authorization": f"Bearer {student_token}"}
    response = await client.post(root, headers=headers)
    assert response.status_code == 409
    assert len((await client.get(root, headers=headers)).json()) == 20
