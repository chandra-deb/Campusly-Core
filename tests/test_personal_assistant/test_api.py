import pytest
from pydantic import SecretStr

from app.core.config import settings
from app.core.security import create_access_token
from app.services import personal_assistant
from tests.factories import assign_president, create_organization, create_student


@pytest.fixture
def assistant_enabled(monkeypatch):
    monkeypatch.setattr(settings, "PERSONAL_ASSISTANT_KEY", SecretStr("synthetic-test-key-" * 2))


@pytest.mark.asyncio
async def test_signed_scope_uses_authenticated_president(
    client, db_session, student_profile, student_token, assistant_enabled, monkeypatch
):
    org = await create_organization(db_session)
    await assign_president(db_session, student=student_profile, organization=org)
    await db_session.commit()
    received = []

    async def generate(actor, organization, prompt, history):
        received.append((actor, organization, prompt))
        assert not db_session.in_transaction()
        return "Complete workshop checklist"

    monkeypatch.setattr(personal_assistant, "request_reply", generate)
    actor, org_id = student_profile.id, org.id
    url = f"/api/organizations/{org_id}/personal-assistant/v1/reply"
    headers = {"Authorization": f"Bearer {student_token}"}
    response = await client.post(url, headers=headers, json={"prompt": "Workshop"})
    assert response.status_code == 200
    assert response.json() == {"reply": "Complete workshop checklist"}
    assert response.headers["cache-control"] == "no-store"
    assert received == [(actor, org_id, "Workshop")]

    forged = await client.post(url, headers=headers, json={"prompt": "Workshop", "actor_id": actor + 1})
    assert forged.status_code == 422
    assert received == [(actor, org_id, "Workshop")]


@pytest.mark.asyncio
async def test_active_role_is_required_for_selected_organization(
    client, db_session, student_profile, student_token, assistant_enabled
):
    org = await create_organization(db_session)
    elsewhere = await create_organization(db_session)
    outsider = await create_student(db_session)
    await assign_president(db_session, student=student_profile, organization=org)
    await db_session.commit()
    other_token = create_access_token({"sub": outsider.user_id})
    for org_id, token in ((elsewhere.id, student_token), (org.id, other_token)):
        response = await client.post(f"/api/organizations/{org_id}/personal-assistant/v1/reply",
                                     headers={"Authorization": f"Bearer {token}"}, json={"prompt": "Workshop"})
        assert response.status_code == 403


@pytest.mark.asyncio
async def test_assistant_is_off_by_default(client, db_session, student_token):
    org = await create_organization(db_session)
    response = await client.get(f"/api/organizations/{org.id}/personal-assistant/v1",
                                headers={"Authorization": f"Bearer {student_token}"})
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_retry_keeps_turn_identity_after_timeout(
    client, db_session, student_profile, student_token, assistant_enabled, monkeypatch
):
    from uuid import uuid4
    from fastapi import HTTPException

    org = await create_organization(db_session)
    await assign_president(db_session, student=student_profile, organization=org)
    await db_session.commit()
    attempts = []

    async def generate(actor, organization, prompt, history):
        attempts.append(prompt)
        if len(attempts) == 1:
            raise HTTPException(504, "The assistant took too long to reply")
        return "Workshop checklist"

    monkeypatch.setattr(personal_assistant, "request_reply", generate)
    url = f"/api/organizations/{org.id}/personal-assistant/v1/reply"
    headers = {"Authorization": f"Bearer {student_token}"}
    payload = {"prompt": "Synthetic workshop", "turn_id": str(uuid4())}
    timeout = await client.post(url, headers=headers, json=payload)
    assert timeout.status_code == 504
    assert payload["prompt"] not in timeout.text

    reply = await client.post(url, headers=headers, json=payload)
    assert reply.status_code == 200
    assert reply.json() == {"turn_id": payload["turn_id"], "reply": "Workshop checklist"}

    invalid = await client.post(url, headers=headers, json={**payload, "turn_id": "invalid"})
    assert invalid.status_code == 422
    assert attempts == [payload["prompt"], payload["prompt"]]
