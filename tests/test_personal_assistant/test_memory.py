"""Focused checks for the local president's personal preferences."""

import pytest
from pydantic import SecretStr
from sqlmodel import select

from app.core.config import settings
from app.core.security import create_access_token
from app.models.organization_role import OrganizationRole
from app.models.personal_memory import PersonalPreference
from tests.factories import assign_president, create_organization, create_student


@pytest.fixture
def enabled(monkeypatch):
    monkeypatch.setattr(settings, "PERSONAL_ASSISTANT_KEY", SecretStr("synthetic-test-key-" * 2))


@pytest.mark.asyncio
async def test_explicit_memory_save_replay_and_scope(client, db_session, student_profile, student_token, enabled):
    org = await create_organization(db_session)
    other_org = await create_organization(db_session)
    role = await assign_president(db_session, student=student_profile, organization=org)
    await assign_president(db_session, student=student_profile, organization=other_org)
    successor = await create_student(db_session)
    role_id = role.id
    await db_session.commit()

    path = f"/api/organizations/{org.id}/personal-assistant/v1/memory"
    other_path = f"/api/organizations/{other_org.id}/personal-assistant/v1/memory"
    owner = {"Authorization": f"Bearer {student_token}"}
    other_actor = {"Authorization": f"Bearer {create_access_token({'sub': successor.user_id})}"}
    choice = {"kind": "format", "value": "bullets"}
    assert (await client.get(path, headers=other_actor)).status_code == 403
    response = await client.post(path, headers=owner, json=choice)
    assert response.status_code == 200, response.text
    assert response.headers["Cache-Control"] == "no-store"
    saved = response.json()
    assert saved["source"] == {"kind": "manual"}
    assert saved["created_at"]
    assert (await client.post(path, headers=owner, json=choice)).json() == saved
    assert (await client.get(path, headers=owner)).json() == [saved]
    assert (await client.get(other_path, headers=owner)).json() == []
    assert (await client.post(path, headers=owner, json={**choice, "value": "numbered"})).status_code == 409

    for invalid in ({**choice, "value": "student email"}, {**choice, "source": "forged"},
                    {"kind": "tone", "value": "bullets"}):
        assert (await client.post(path, headers=owner, json=invalid)).status_code == 422

    assert (await client.delete(f"{other_path}/{saved['id']}", headers=owner)).status_code == 204
    assert (await client.get(path, headers=owner)).json() == [saved]
    previous_role = await db_session.get(OrganizationRole, role_id)
    previous_role.is_active = False
    await db_session.flush()
    await assign_president(db_session, student=successor, organization=org)
    await db_session.commit()

    assert (await client.get(path, headers=owner)).status_code == 403
    assert (await client.delete(f"{path}/{saved['id']}", headers=owner)).status_code == 403
    assert (await client.get(path, headers=other_actor)).json() == []
    assert (await client.delete(f"{path}/{saved['id']}", headers=other_actor)).status_code == 204
    assert len((await db_session.exec(select(PersonalPreference))).all()) == 1
    # The successor can save a separate preference without inheriting the old one.
    new = await client.post(path, headers=other_actor, json=choice)
    assert new.is_success and new.json()["id"] != saved["id"]
    target = f"{path}/{new.json()['id']}"
    assert (await client.delete(target, headers=other_actor)).status_code == 204
    assert (await client.delete(target, headers=other_actor)).status_code == 204
    assert (await client.get(path, headers=other_actor)).json() == []
    remaining = (await db_session.exec(select(PersonalPreference))).one()
    assert str(remaining.id) == saved["id"]
