from unittest.mock import AsyncMock

import pytest
from sqlmodel import select

from app.exceptions import NotFoundError, TencentProviderError, ValidationError
from app.models.chat_group_map import ChatGroupMap
from app.models.chat_provider_identity_map import ChatProviderIdentityMap
from app.models.enums import ChatMembershipStatus, ChatProviderType, MediaStatus
from app.models.media_asset import MediaAsset
from app.services.chat_service import ChatService
from app.services.tencent_chat_service import TencentChatService
from app.services.user_service import update_my_avatar
from tests.factories import create_activity, create_organization, create_student


@pytest.mark.asyncio
async def test_issue_tencent_auth_creates_identity_and_syncs_profile(db_session, monkeypatch) -> None:
    student = await create_student(db_session, name="Chat Student")

    import_mock = AsyncMock()
    set_profile_mock = AsyncMock()
    monkeypatch.setattr(TencentChatService, "import_account", import_mock)
    monkeypatch.setattr(TencentChatService, "set_profile", set_profile_mock)
    monkeypatch.setattr(
        TencentChatService,
        "get_auth_payload",
        lambda provider_user_id: {
            "sdk_app_id": 123,
            "user_id": provider_user_id,
            "user_sig": "sig",
            "expires_in_seconds": 3600,
        },
    )

    payload = await ChatService.issue_tencent_auth(db_session, student.user)

    assert payload.sdk_app_id == 123
    assert payload.user_sig == "sig"

    identity = (
        await db_session.exec(
            select(ChatProviderIdentityMap).where(
                ChatProviderIdentityMap.cams_user_id == student.user.id,
                ChatProviderIdentityMap.provider == ChatProviderType.TENCENT,
            )
        )
    ).first()
    assert identity is not None
    assert identity.last_profile_synced_at is not None
    assert identity.last_profile_sync_error is None
    assert identity.last_auth_issued_at is not None
    import_mock.assert_awaited_once()
    set_profile_mock.assert_awaited_once()


@pytest.mark.asyncio
async def test_issue_tencent_auth_continues_when_profile_sync_fails(db_session, monkeypatch) -> None:
    student = await create_student(db_session, name="Chat Student")

    monkeypatch.setattr(
        TencentChatService,
        "import_account",
        AsyncMock(side_effect=RuntimeError("sync unavailable")),
    )
    monkeypatch.setattr(TencentChatService, "set_profile", AsyncMock())
    monkeypatch.setattr(
        TencentChatService,
        "get_auth_payload",
        lambda provider_user_id: {
            "sdk_app_id": 999,
            "user_id": provider_user_id,
            "user_sig": "sig",
            "expires_in_seconds": 3600,
        },
    )

    payload = await ChatService.issue_tencent_auth(db_session, student.user)

    assert payload.sdk_app_id == 999
    result = await db_session.exec(
        select(ChatProviderIdentityMap).where(ChatProviderIdentityMap.cams_user_id == student.user.id)
    )
    identity = result.first()
    assert identity is not None
    assert identity.last_profile_synced_at is None
    assert "sync unavailable" in (identity.last_profile_sync_error or "")


@pytest.mark.asyncio
async def test_ensure_direct_conversation_returns_target_bootstrap_payload(db_session, monkeypatch) -> None:
    source = await create_student(db_session, name="Source Student")
    target = await create_student(db_session, name="Target Student")
    target.user.avatar_url = "https://cdn.test/target.png"
    db_session.add(target.user)
    await db_session.commit()

    import_mock = AsyncMock()
    set_profile_mock = AsyncMock()
    monkeypatch.setattr(TencentChatService, "import_account", import_mock)
    monkeypatch.setattr(TencentChatService, "set_profile", set_profile_mock)

    payload = await ChatService.ensure_direct_conversation(
        db_session,
        source.user,
        target.user.id,
    )

    target_identity = await ChatService.ensure_identity_map(db_session, target.user.id)

    assert payload.target_user_id == target.user.id
    assert payload.target_provider_user_id == target_identity.provider_user_id
    assert payload.conversation_id == f"C2C{target_identity.provider_user_id}"
    assert payload.target_display_name == target.user.name
    assert payload.target_avatar_url == target.user.avatar_url
    assert import_mock.await_count == 2
    assert set_profile_mock.await_count == 2


@pytest.mark.asyncio
async def test_ensure_direct_conversation_rejects_self_chat(db_session) -> None:
    student = await create_student(db_session, name="Solo Student")

    with pytest.raises(ValidationError, match="yourself"):
        await ChatService.ensure_direct_conversation(db_session, student.user, student.user.id)


@pytest.mark.asyncio
async def test_ensure_direct_conversation_requires_existing_active_target(db_session) -> None:
    source = await create_student(db_session, name="Source Student")

    with pytest.raises(NotFoundError, match="Target user not found"):
        await ChatService.ensure_direct_conversation(db_session, source.user, "missing-user-id")

    inactive = await create_student(db_session, name="Inactive Student")
    inactive.user.is_active = False
    db_session.add(inactive.user)
    await db_session.commit()

    with pytest.raises(NotFoundError, match="Target user not found"):
        await ChatService.ensure_direct_conversation(db_session, source.user, inactive.user.id)


@pytest.mark.asyncio
async def test_join_activity_group_syncs_profile_before_member_add(db_session, monkeypatch) -> None:
    student = await create_student(db_session, name="Join Student")
    organization = await create_organization(db_session)
    activity = await create_activity(
        db_session,
        org=organization,
        created_by=student.user.id,
    )

    call_order: list[str] = []

    async def fake_import(*_args, **_kwargs):
        call_order.append("import")

    async def fake_profile(*_args, **_kwargs):
        call_order.append("profile")

    async def fake_add_member(*_args, **_kwargs):
        call_order.append("add_member")

    monkeypatch.setattr(TencentChatService, "import_account", fake_import)
    monkeypatch.setattr(TencentChatService, "set_profile", fake_profile)
    monkeypatch.setattr(TencentChatService, "add_group_member", fake_add_member)
    monkeypatch.setattr(TencentChatService, "create_group", AsyncMock())

    response = await ChatService.join_activity_group(db_session, student.user, activity.id)

    assert response.membership_status == ChatMembershipStatus.JOINED
    assert call_order == ["import", "profile", "add_member"]


@pytest.mark.asyncio
async def test_leave_activity_group_removes_member_then_marks_left(db_session, monkeypatch) -> None:
    student = await create_student(db_session, name="Leave Student")
    organization = await create_organization(db_session)
    activity = await create_activity(
        db_session,
        org=organization,
        created_by=student.user.id,
    )
    monkeypatch.setattr(TencentChatService, "create_group", AsyncMock())

    await ChatService.ensure_activity_group(db_session, activity.id, student.user.id)
    identity = await ChatService.ensure_identity_map(db_session, student.user.id)

    remove_mock = AsyncMock()
    monkeypatch.setattr(TencentChatService, "remove_group_member", remove_mock)

    response = await ChatService.leave_activity_group(db_session, student.user, activity.id)

    remove_mock.assert_awaited_once_with(response.external_chat_group_id, identity.provider_user_id)
    assert response.membership_status == ChatMembershipStatus.LEFT


@pytest.mark.asyncio
async def test_leave_activity_group_treats_member_absent_error_code_as_success(db_session, monkeypatch) -> None:
    student = await create_student(db_session, name="Leave Student")
    organization = await create_organization(db_session)
    activity = await create_activity(
        db_session,
        org=organization,
        created_by=student.user.id,
    )
    monkeypatch.setattr(TencentChatService, "create_group", AsyncMock())

    await ChatService.ensure_activity_group(db_session, activity.id, student.user.id)

    async def fake_remove_group_member(*_args, **_kwargs):
        raise TencentProviderError(
            "TRTC Action Failed: member missing",
            error_code=10007,
            action_status="FAIL",
            raw_response={"ErrorCode": 10007, "ErrorInfo": "member missing"},
        )

    monkeypatch.setattr(TencentChatService, "remove_group_member", fake_remove_group_member)

    response = await ChatService.leave_activity_group(db_session, student.user, activity.id)

    assert response.membership_status == ChatMembershipStatus.LEFT


@pytest.mark.asyncio
async def test_delete_activity_group_destroys_provider_group_then_deletes_mapping(db_session, monkeypatch) -> None:
    student = await create_student(db_session, name="Delete Student")
    organization = await create_organization(db_session)
    activity = await create_activity(
        db_session,
        org=organization,
        created_by=student.user.id,
    )
    monkeypatch.setattr(TencentChatService, "create_group", AsyncMock())

    group = await ChatService.ensure_activity_group(db_session, activity.id, student.user.id)

    destroy_mock = AsyncMock()
    monkeypatch.setattr(TencentChatService, "destroy_group", destroy_mock)

    deleted = await ChatService.delete_activity_group(db_session, activity.id)

    assert deleted is True
    destroy_mock.assert_awaited_once_with(group.external_chat_group_id)
    assert await db_session.get(ChatGroupMap, group.id) is None


@pytest.mark.asyncio
async def test_delete_activity_group_treats_missing_provider_group_error_code_as_success(db_session, monkeypatch) -> None:
    student = await create_student(db_session, name="Delete Student")
    organization = await create_organization(db_session)
    activity = await create_activity(
        db_session,
        org=organization,
        created_by=student.user.id,
    )
    monkeypatch.setattr(TencentChatService, "create_group", AsyncMock())

    group = await ChatService.ensure_activity_group(db_session, activity.id, student.user.id)

    async def fake_destroy_group(*_args, **_kwargs):
        raise TencentProviderError(
            "TRTC Action Failed: group missing",
            error_code=10010,
            action_status="FAIL",
            raw_response={"ErrorCode": 10010, "ErrorInfo": "group missing"},
        )

    monkeypatch.setattr(TencentChatService, "destroy_group", fake_destroy_group)

    deleted = await ChatService.delete_activity_group(db_session, activity.id)

    assert deleted is True
    assert await db_session.get(ChatGroupMap, group.id) is None


@pytest.mark.asyncio
async def test_update_my_avatar_syncs_tencent_profile_non_blocking(db_session, monkeypatch) -> None:
    student = await create_student(db_session, name="Avatar Student")
    asset = MediaAsset(
        original_filename="avatar.png",
        file_size_bytes=1024,
        content_type="image/png",
        bucket_path="users/avatar.png",
        public_url="https://cdn.test/avatar.png",
        status=MediaStatus.READY,
        uploaded_by_user_id=student.user.id,
    )
    db_session.add(asset)
    await db_session.commit()

    monkeypatch.setattr(
        TencentChatService,
        "import_account",
        AsyncMock(side_effect=RuntimeError("provider down")),
    )
    monkeypatch.setattr(TencentChatService, "set_profile", AsyncMock())

    response = await update_my_avatar(
        session=db_session,
        user=student.user,
        media_asset_id=asset.id,
    )

    assert response.avatar_url == asset.public_url
    refreshed_user = await db_session.get(type(student.user), student.user.id)
    assert refreshed_user is not None
    assert refreshed_user.avatar_url == asset.public_url
    result = await db_session.exec(
        select(ChatProviderIdentityMap).where(ChatProviderIdentityMap.cams_user_id == student.user.id)
    )
    identity = result.first()
    assert identity is not None
    assert "provider down" in (identity.last_profile_sync_error or "")
