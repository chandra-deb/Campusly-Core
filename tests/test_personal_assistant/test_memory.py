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


@pytest.mark.asyncio
async def test_recall_uses_relevant_scoped_choices_and_discards_stale_reply(
    client, db_session, student_profile, student_token, enabled, monkeypatch
):
    from uuid import uuid4

    from app.services import personal_assistant

    org = await create_organization(db_session)
    other_org = await create_organization(db_session)
    for workspace in (org, other_org):
        await assign_president(db_session, student=student_profile, organization=workspace)
    await db_session.commit()
    org_id, other_org_id = org.id, other_org.id
    root = f"/api/organizations/{org_id}/personal-assistant/v1"
    other_root = f"/api/organizations/{other_org_id}/personal-assistant/v1"
    headers = {"Authorization": f"Bearer {student_token}"}
    calls = []
    remove_during_generation = False

    async def generate(actor, organization, prompt, history, *, preferences=None):
        assert not db_session.in_transaction()
        calls.append((organization, preferences))
        if remove_during_generation:
            item = (await db_session.exec(select(PersonalPreference))).one()
            await db_session.delete(item)
            await db_session.commit()
        return "Styled answer" if preferences else "Default answer"

    async def new_chat(workspace):
        response = await client.post(workspace + "/conversations", headers=headers)
        assert response.status_code == 201
        return f"{workspace}/conversations/{response.json()['id']}"

    async def send(chat, prompt):
        return await client.post(chat + "/reply", headers=headers, json={"turn_id": str(uuid4()), "prompt": prompt})

    monkeypatch.setattr(personal_assistant, "request_reply", generate)
    first, second, other = await new_chat(root), await new_chat(root), await new_chat(other_root)
    choice = {"kind": "format", "value": "bullets"}
    assert (await client.post(root + "/memory", headers=headers, json=choice)).is_success
    plan = "Give me a workshop checklist"
    assert (await send(first, plan)).json()["reply"] == "Styled answer"
    assert (await send(second, plan)).json()["reply"] == "Styled answer"
    assert (await send(second, "Explain the second step")).json()["reply"] == "Default answer"
    assert (await send(other, plan)).json()["reply"] == "Default answer"
    assert calls == [(org_id, [choice]), (org_id, [choice]), (org_id, None), (other_org_id, None)]

    remove_during_generation = True
    stale = await send(first, plan)
    assert stale.status_code == 409
    assert stale.json()["detail"]["code"] == "personal_preferences_changed"
    assert "Styled answer" not in stale.text
    assert len((await client.get(first, headers=headers)).json()["turns"]) == 1
    remove_during_generation = False
    assert (await send(await new_chat(root), plan)).json()["reply"] == "Default answer"


@pytest.mark.asyncio
async def test_preference_edit_preserves_origin_and_rejects_stale_or_wrong_scope(
    client, db_session, student_profile, student_token, enabled
):
    org = await create_organization(db_session)
    other = await create_organization(db_session)
    for workspace in (org, other):
        await assign_president(db_session, student=student_profile, organization=workspace)
    await db_session.commit()
    root = f"/api/organizations/{org.id}/personal-assistant/v1/memory"
    other_root = f"/api/organizations/{other.id}/personal-assistant/v1/memory"
    headers = {"Authorization": f"Bearer {student_token}"}

    choice = {"kind": "detail", "value": "concise"}
    original = (await client.post(root, headers=headers, json=choice)).json()
    target = f"{root}/{original['id']}"
    changed = {**choice, "value": "expanded", "expected_updated_at": original["updated_at"]}
    assert (await client.patch(f"{other_root}/{original['id']}", headers=headers, json=changed)).status_code == 404
    other_kind = {**changed, "kind": "tone", "value": "warm"}
    assert (await client.patch(target, headers=headers, json=other_kind)).status_code == 422

    result = await client.patch(target, headers=headers, json=changed)
    assert result.status_code == 200, result.text
    assert result.headers["Cache-Control"] == "no-store"
    edited = result.json()
    assert edited["value"] == "expanded"
    assert edited["created_at"] == original["created_at"]
    assert edited["source"] == original["source"]
    assert edited["updated_at"] != original["updated_at"]

    stale = {**changed, "value": "concise"}
    assert (await client.patch(target, headers=headers, json=stale)).status_code == 409
    assert (await client.get(root, headers=headers)).json() == [edited]
    assert (await client.delete(target, headers=headers)).status_code == 204
    assert (await client.patch(target, headers=headers, json=stale)).status_code == 404
    assert (await client.get(root, headers=headers)).json() == []


@pytest.mark.asyncio
async def test_review_and_source_deletion_for_suggested_memory(
    client, db_session, student_profile, student_token, enabled, monkeypatch
):
    from uuid import uuid4

    from app.services import personal_assistant

    org = await create_organization(db_session)
    other = await create_organization(db_session)
    for workspace in (org, other):
        await assign_president(db_session, student=student_profile, organization=workspace)
    await db_session.commit()
    org_id, other_org_id = org.id, other.id
    base = f"/api/organizations/{org_id}/personal-assistant/v1"
    other_base = f"/api/organizations/{other_org_id}/personal-assistant/v1"
    headers = {"Authorization": f"Bearer {student_token}"}
    replies = []

    async def generate(actor, organization, prompt, history, *, preferences=None):
        replies.append(preferences)
        return "Synthetic answer"

    monkeypatch.setattr(personal_assistant, "request_reply", generate)

    async def create_chat():
        response = await client.post(base + "/conversations", headers=headers)
        assert response.status_code == 201
        conversation_id = response.json()["id"]
        return conversation_id, f"{base}/conversations/{conversation_id}"

    async def send(chat, prompt):
        turn_id = str(uuid4())
        response = await client.post(chat + "/reply", headers=headers, json={"turn_id": turn_id, "prompt": prompt})
        assert response.is_success, response.text
        return turn_id

    source_id, source_chat = await create_chat()
    _, other_chat = await create_chat()
    turn_id = await send(source_chat, "I always prefer bullet points.")
    path = f"{source_chat}/memory-suggestions/{turn_id}"
    memory = base + "/memory"
    choice = {"kind": "format", "value": "bullets"}
    call_count = len(replies)
    preview = await client.get(path, headers=headers)
    assert preview.status_code == 200
    assert preview.headers["Cache-Control"] == "no-store"
    assert preview.json() == {"suggestion": choice}
    assert len(replies) == call_count
    assert (await client.get(memory, headers=headers)).json() == []
    assert (await client.get(f"{other_chat}/memory-suggestions/{turn_id}", headers=headers)).status_code == 404
    wrong_org = path.replace(base, other_base, 1)
    assert (await client.get(wrong_org, headers=headers)).status_code == 404
    assert (await client.post(wrong_org, headers=headers, json=choice)).status_code == 404
    assert (await client.post(path, headers=headers, json={**choice, "value": "numbered"})).status_code == 422

    for message in ("I always prefer bullet points for today.",
                    "I always prefer synthetic@example.test for reminders."):
        unsupported = await send(source_chat, message)
        uri = f"{source_chat}/memory-suggestions/{unsupported}"
        assert (await client.get(uri, headers=headers)).json() == {"suggestion": None}
        assert (await client.post(uri, headers=headers, json=choice)).status_code == 422
    await send(other_chat, "Give me a workshop checklist")
    assert replies[-1] is None, "review alone must not activate memory"

    result = await client.post(path, headers=headers, json=choice)
    assert result.status_code == 200, result.text
    saved = result.json()
    assert saved["source"] == {"kind": "chat_suggestion", "conversation_id": source_id, "turn_id": turn_id}
    assert (await client.post(path, headers=headers, json=choice)).json() == saved
    await send(other_chat, "Give me a workshop checklist")
    assert replies[-1] == [choice]

    edited = await client.patch(f"{memory}/{saved['id']}", headers=headers,
                                json={**choice, "value": "numbered", "expected_updated_at": saved["updated_at"]})
    assert edited.is_success and edited.json()["source"] == saved["source"]
    manual = await client.post(memory, headers=headers, json={"kind": "tone", "value": "warm"})
    assert manual.is_success
    manual_id = manual.json()["id"]
    warm_turn = await send(source_chat, "I always prefer warm replies.")
    existing = await client.post(f"{source_chat}/memory-suggestions/{warm_turn}", headers=headers,
                                 json={"kind": "tone", "value": "warm"})
    assert existing.json() == manual.json(), "acceptance must not relink a manual preference"

    assert (await client.delete(other_chat, headers=headers)).status_code == 204
    assert len((await client.get(memory, headers=headers)).json()) == 2
    assert (await client.delete(source_chat, headers=headers)).status_code == 204
    assert (await client.post(path, headers=headers, json=choice)).status_code == 404
    remaining = (await client.get(memory, headers=headers)).json()
    assert [item["id"] for item in remaining] == [manual_id]
    _, fresh = await create_chat()
    await send(fresh, "Give me a workshop checklist")
    assert replies[-1] == [{"kind": "tone", "value": "warm"}]


@pytest.mark.asyncio
async def test_source_migration_rollback_only_drops_suggested_values(db_session, student_profile):
    from uuid import uuid4

    from sqlalchemy import text

    from app.models.personal_conversation import PersonalConversation, PersonalTurn
    from tests.migrations import downgrade, migrate

    org = await create_organization(db_session)
    chat = PersonalConversation(org_id=org.id, owner_id=student_profile.id, turn_count=1)
    db_session.add(chat)
    await db_session.flush()
    turn = PersonalTurn(conversation_id=chat.id, turn_id=uuid4(), sequence=1,
                        prompt="I always prefer bullet points.", reply="Synthetic answer")
    db_session.add(turn)
    await db_session.flush()
    db_session.add_all([
        PersonalPreference(org_id=org.id, owner_id=student_profile.id, kind="format", value="bullets",
                           source_conversation_id=chat.id, source_turn_id=turn.turn_id),
        PersonalPreference(org_id=org.id, owner_id=student_profile.id, kind="tone", value="warm"),
    ])
    await db_session.flush()

    connection = await db_session.connection()
    await connection.run_sync(downgrade, "f013ac420006")
    assert (await connection.execute(text("SELECT kind FROM personal_preferences"))).scalars().all() == ["tone"]
    assert (await connection.execute(text("SELECT count(*) FROM personal_turns"))).scalar_one() == 1
    await connection.run_sync(migrate)
    assert (await connection.execute(text(
        "SELECT kind, source_conversation_id, source_turn_id FROM personal_preferences"
    ))).all() == [("tone", None, None)]
