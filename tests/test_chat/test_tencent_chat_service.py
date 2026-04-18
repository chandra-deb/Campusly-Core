from unittest.mock import AsyncMock

import pytest

from app.services.tencent_chat_service import TencentChatService


@pytest.mark.asyncio
async def test_import_account_omits_blank_avatar(monkeypatch) -> None:
    post_mock = AsyncMock(return_value={"ActionStatus": "OK", "ErrorCode": 0})
    monkeypatch.setattr(TencentChatService, "_post_to_trtc", post_mock)

    await TencentChatService.import_account("cams_user_1", "User One", "   ")

    post_mock.assert_awaited_once_with(
        "im_open_login_svc",
        "account_import",
        {
            "Identifier": "cams_user_1",
            "Nick": "User One",
        },
    )


@pytest.mark.asyncio
async def test_set_profile_sends_nick_and_avatar(monkeypatch) -> None:
    post_mock = AsyncMock(return_value={"ActionStatus": "OK", "ErrorCode": 0})
    monkeypatch.setattr(TencentChatService, "_post_to_trtc", post_mock)

    await TencentChatService.set_profile("cams_user_1", "User One", "https://cdn.test/avatar.png")

    post_mock.assert_awaited_once_with(
        "profile",
        "portrait_set",
        {
            "From_Account": "cams_user_1",
            "ProfileItem": [
                {"Tag": TencentChatService.PROFILE_NICK_TAG, "Value": "User One"},
                {"Tag": TencentChatService.PROFILE_IMAGE_TAG, "Value": "https://cdn.test/avatar.png"},
            ],
        },
    )


@pytest.mark.asyncio
async def test_get_profile_requests_expected_tags(monkeypatch) -> None:
    post_mock = AsyncMock(return_value={"UserProfileItem": []})
    monkeypatch.setattr(TencentChatService, "_post_to_trtc", post_mock)

    payload = await TencentChatService.get_profile(["cams_user_1", "cams_user_2"])

    assert payload == {"UserProfileItem": []}
    post_mock.assert_awaited_once_with(
        "profile",
        "portrait_get",
        {
            "To_Account": ["cams_user_1", "cams_user_2"],
            "TagList": [
                TencentChatService.PROFILE_NICK_TAG,
                TencentChatService.PROFILE_IMAGE_TAG,
            ],
        },
    )


@pytest.mark.asyncio
async def test_remove_group_member_uses_delete_member_api(monkeypatch) -> None:
    post_mock = AsyncMock(return_value={"ActionStatus": "OK", "ErrorCode": 0})
    monkeypatch.setattr(TencentChatService, "_post_to_trtc", post_mock)

    await TencentChatService.remove_group_member("cams_act_1", "cams_user_1")

    post_mock.assert_awaited_once_with(
        "group_open_http_svc",
        "delete_group_member",
        {
            "GroupId": "cams_act_1",
            "MemberToDel_Account": ["cams_user_1"],
        },
    )


@pytest.mark.asyncio
async def test_destroy_group_uses_destroy_group_api(monkeypatch) -> None:
    post_mock = AsyncMock(return_value={"ActionStatus": "OK", "ErrorCode": 0})
    monkeypatch.setattr(TencentChatService, "_post_to_trtc", post_mock)

    await TencentChatService.destroy_group("cams_act_1")

    post_mock.assert_awaited_once_with(
        "group_open_http_svc",
        "destroy_group",
        {
            "GroupId": "cams_act_1",
        },
    )
