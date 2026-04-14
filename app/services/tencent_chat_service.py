"""Tencent chat provider adapter.

For MVP we keep provider calls abstracted in one place. In `mock` mode,
credentials and group operations are deterministic and local.
"""

import base64
import hashlib
import hmac
import json
import random
import re
import time
import zlib

import httpx
from TLSSigAPIv2 import TLSSigAPIv2

from app.core.config import settings
from app.exceptions import CAMSException, ValidationError
from app.models.enums import ChatScopeType


class TencentChatService:
    """Provider-level operations for auth payloads and group controls."""

    @staticmethod
    def sanitize_user_id(cams_user_id: str) -> str:
        """Tencent-friendly user id derived from CAMS user id."""
        value = re.sub(r"[^a-zA-Z0-9_]", "_", cams_user_id)
        # TRTC UserID must not exceed 32 bytes
        return f"cams_{value}"[:32]

    @staticmethod
    def generate_user_sig(provider_user_id: str) -> str:
        """Generate a short-lived signature payload."""
        expire = settings.TENCENT_USERSIG_EXPIRE_SECONDS
        secret = settings.TENCENT_SECRET_KEY or "mock-secret"
        sdkappid = settings.TENCENT_SDK_APP_ID if hasattr(settings, "TENCENT_SDK_APP_ID") and getattr(settings, "TENCENT_SDK_APP_ID") else 0
        api = TLSSigAPIv2(sdkappid, secret)
        return api.gen_sig(provider_user_id, expire)

    @staticmethod
    def get_auth_payload(provider_user_id: str) -> dict:
        """Build Tencent login payload for the mobile client."""
        if settings.CHAT_PROVIDER_MODE == "tencent" and (
            not hasattr(settings, "TENCENT_SDK_APP_ID") or settings.TENCENT_SDK_APP_ID <= 0 or not settings.TENCENT_SECRET_KEY
        ):
            raise ValidationError("Tencent provider mode requires SDK app id and secret key")

        sdkappid = getattr(settings, "TENCENT_SDK_APP_ID", 0)

        return {
            "sdk_app_id": sdkappid,
            "user_id": provider_user_id,
            "user_sig": TencentChatService.generate_user_sig(provider_user_id),
            "expires_in_seconds": settings.TENCENT_USERSIG_EXPIRE_SECONDS,
        }

    @staticmethod
    def ensure_group(scope_type: ChatScopeType, scope_id: int) -> str:
        """Return deterministic external group id for mapped scope."""
        prefix = "act" if scope_type == ChatScopeType.ACTIVITY else "org"
        return f"cams_{prefix}_{scope_id}"

    @staticmethod
    async def _post_to_trtc(service_name: str, command: str, payload: dict) -> dict:
        """Generic helper to handle TRTC REST API POST requests."""
        if settings.CHAT_PROVIDER_MODE != "tencent":
            # For local or mock testing
            return {"ActionStatus": "OK", "ErrorCode": 0, "mocked": True}
            
        random_int = random.randint(0, 4294967295)
        domain = getattr(settings, "TENCENT_API_DOMAIN", "adminapisg.tim.qq.com")
        url = f"https://{domain}/v4/{service_name}/{command}"
        
        admin_id = getattr(settings, "TENCENT_ADMIN_ID", "administrator")
        usersig = TencentChatService.generate_user_sig(admin_id)
        sdkappid = getattr(settings, "TENCENT_SDK_APP_ID", 0)
        
        # Build query parameters dict - httpx will correctly URL-encode them
        params = {
            "sdkappid": sdkappid,
            "identifier": admin_id,
            "usersig": usersig,
            "random": random_int,
            "contenttype": "json"
        }
        
        async with httpx.AsyncClient(timeout=5.0, proxy=None, trust_env=False) as client:
            response = await client.post(url, params=params, json=payload)
            response.raise_for_status()
            data = response.json()
            
            if data.get("ErrorCode") != 0 or data.get("ActionStatus") != "OK":
                print(f"RAW TRTC RESPONSE: {data}")  # <-- Add this to see the real error

                error_msg = data.get("ErrorInfo", "Unknown TRTC error")
                raise CAMSException(f"TRTC Action Failed: {error_msg}")
                
            return data

    @staticmethod
    async def create_group(external_group_id: str, group_name: str) -> None:
        """Call TRTC to create a group if it doesn't exist."""
        payload = {
            "Type": "Public",
            "GroupId": external_group_id,
            "Name": group_name
        }
        try:
            await TencentChatService._post_to_trtc("group_open_http_svc", "create_group", payload)
        except Exception as e:
            # Tencent returns ErrorCode 10021 or 10025 if group already exists, which is fine
            if "already exists" in str(e) or "10021" in str(e) or "10025" in str(e):
                pass
            else:
                raise

    @staticmethod
    async def add_group_member(external_group_id: str, provider_user_id: str) -> None:
        """Call TRTC to add a user to a group."""
        payload = {
            "GroupId": external_group_id,
            "MemberList": [{"Member_Account": provider_user_id}]
        }
        try:
            await TencentChatService._post_to_trtc("group_open_http_svc", "add_group_member", payload)
        except Exception as e:
            # Error 10013 means user is already a member
            if "already" in str(e) or "10013" in str(e):
                pass
            else:
                raise

    @staticmethod
    async def mute_member(external_group_id: str, provider_user_id: str) -> None:
        """Call TRTC to mute a user."""
        payload = {
            "GroupId": external_group_id,
            "Members_Account": [provider_user_id],
            "MuteTime": 4294967295  # Max mute time
        }
        await TencentChatService._post_to_trtc("group_open_http_svc", "forbid_send_msg", payload)

    @staticmethod
    async def remove_member(external_group_id: str, provider_user_id: str) -> None:
        """Call TRTC to remove a member."""
        payload = {
            "GroupId": external_group_id,
            "MemberToDel_Account": [provider_user_id],
        }
        await TencentChatService._post_to_trtc("group_open_http_svc", "delete_group_member", payload)
