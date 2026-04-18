from unittest.mock import AsyncMock

import pytest

from app.services.tencent_chat_service import TencentChatService
from tests.factories import create_student


@pytest.mark.asyncio
async def test_ensure_direct_conversation_endpoint_returns_bootstrap_payload(
    client,
    db_session,
    student_user,
    student_token,
    monkeypatch,
) -> None:
    target = await create_student(db_session, name="Endpoint Target")
    target.user.avatar_url = "https://cdn.test/endpoint-target.png"
    db_session.add(target.user)
    await db_session.commit()

    monkeypatch.setattr(TencentChatService, "import_account", AsyncMock())
    monkeypatch.setattr(TencentChatService, "set_profile", AsyncMock())

    response = await client.post(
        f"/api/chat/direct-conversations/{target.user.id}/ensure",
        headers={"Authorization": f"Bearer {student_token}"},
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["target_user_id"] == target.user.id
    assert payload["target_provider_user_id"].startswith("cams_")
    assert payload["conversation_id"] == f"C2C{payload['target_provider_user_id']}"
    assert payload["target_display_name"] == target.user.name
    assert payload["target_avatar_url"] == target.user.avatar_url


@pytest.mark.asyncio
async def test_ensure_direct_conversation_endpoint_rejects_self_chat(
    client,
    student_user,
    student_token,
) -> None:
    response = await client.post(
        f"/api/chat/direct-conversations/{student_user.id}/ensure",
        headers={"Authorization": f"Bearer {student_token}"},
    )

    assert response.status_code == 400
    assert response.json()["message"] == "Cannot create a direct conversation with yourself"


@pytest.mark.asyncio
async def test_ensure_direct_conversation_endpoint_returns_404_for_missing_target(
    client,
    student_token,
) -> None:
    response = await client.post(
        "/api/chat/direct-conversations/missing-user-id/ensure",
        headers={"Authorization": f"Bearer {student_token}"},
    )

    assert response.status_code == 404
    assert response.json()["message"] == "Target user not found"
