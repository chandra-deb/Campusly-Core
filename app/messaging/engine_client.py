"""Async HTTP client for the standalone Messaging Engine v1 API.

Design invariants:
    - Mints a fresh least-privilege token per outbound HTTP call (never caches or logs tokens).
    - Refuses HTTP redirects (follow_redirects=False).
    - Holds zero database connections or transactions.
    - Distinguishes concrete HTTP status errors from ambiguous transport timeouts.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
import logging
import re
from typing import Any, Optional
import uuid

import httpx

from app.messaging.tokens import MessagingTokenMinter

logger = logging.getLogger(__name__)

_MAX_MEMBER_PAGES = 500
_MAX_CONVERSATION_PAGES = 10
_DEFAULT_TIMEOUT = httpx.Timeout(connect=3.0, read=10.0, write=5.0, pool=5.0)
_CLIENT_KEY_RE = re.compile(r"^[A-Za-z0-9._-]{1,128}$")
_MAX_MESSAGE_TEXT_BYTES = 8192
_MAX_METADATA_BYTES = 4096


@dataclass(frozen=True)
class EngineMember:
    """A single member row returned by Engine GET /v1/conversations/{id}/members."""

    principal: str
    kind: str
    sub: str
    role: str
    joined_at: str


class EngineError(Exception):
    """Base error raised by MessagingEngineClient."""


class EngineHTTPStatusError(EngineError):
    """Concrete HTTP non-success response received from the Messaging Engine."""

    def __init__(self, status_code: int, error_code: Optional[str] = None, message: Optional[str] = None) -> None:
        self.status_code = status_code
        self.error_code = error_code
        detail = message or f"Messaging Engine returned HTTP {status_code}"
        if error_code:
            detail = f"{detail} ({error_code})"
        super().__init__(detail)


class EngineTimeoutError(EngineError):
    """Ambiguous transport timeout while awaiting a Messaging Engine response."""


class EngineTransportError(EngineError):
    """Network or protocol transport failure talking to the Messaging Engine."""


def _parse_error_code(response: httpx.Response) -> Optional[str]:
    try:
        payload = response.json()
    except Exception:
        return None
    if isinstance(payload, dict):
        err = payload.get("error")
        if isinstance(err, str) and err:
            return err
    return None


def _parse_principal(principal: str) -> tuple[str, str]:
    kind, sep, sub = principal.partition(":")
    if not sep or kind not in ("human", "agent", "service") or not sub:
        raise EngineHTTPStatusError(502, "invalid_engine_response", "Malformed principal in Engine response")
    return kind, sub


class MessagingEngineClient:
    """Thin async HTTP client for Core -> Messaging Engine calls."""

    def __init__(
        self,
        *,
        base_url: str,
        minter: MessagingTokenMinter,
        http_client: Optional[httpx.AsyncClient] = None,
        timeout: httpx.Timeout = _DEFAULT_TIMEOUT,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._minter = minter
        self._owns_client = http_client is None
        self._client = http_client or httpx.AsyncClient(
            follow_redirects=False,
            timeout=timeout,
        )

    def __repr__(self) -> str:
        return f"MessagingEngineClient(base_url={self._base_url!r}, minter={self._minter!r})"

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def _request(
        self,
        method: str,
        path: str,
        *,
        bearer_token: str,
        params: Optional[dict[str, Any]] = None,
        json_body: Optional[dict[str, Any]] = None,
        empty_body: bool = False,
    ) -> httpx.Response:
        url = f"{self._base_url}{path}"
        headers = {
            "Authorization": f"Bearer {bearer_token}",
            "Accept": "application/json",
        }
        kwargs: dict[str, Any] = {
            "headers": headers,
            "params": params,
        }
        if empty_body:
            kwargs["content"] = b""
        elif json_body is not None:
            kwargs["json"] = json_body

        try:
            return await self._client.request(method, url, **kwargs)
        except httpx.TimeoutException as exc:
            raise EngineTimeoutError("Messaging Engine request timed out") from exc
        except httpx.HTTPError as exc:
            raise EngineTransportError(f"Messaging Engine transport error: {type(exc).__name__}") from exc

    async def provision_conversation(self, body: dict[str, Any]) -> str:
        """POST /v1/conversations with a fresh service `provision` token. Returns canonical UUID string."""
        minted = self._minter.mint_service_token("provision")
        response = await self._request(
            "POST",
            "/v1/conversations",
            bearer_token=minted.token,
            json_body=body,
        )
        if response.status_code != 200:
            raise EngineHTTPStatusError(response.status_code, _parse_error_code(response))
        try:
            data = response.json()
            conv_id = str(uuid.UUID(data["id"]))
        except Exception as exc:
            raise EngineHTTPStatusError(502, "invalid_engine_response", "Invalid conversation ID in Engine response") from exc
        return conv_id

    async def list_all_members_as_service(self, conversation_id: str) -> list[EngineMember]:
        """Paginate GET /v1/conversations/{id}/members with fresh service `members:read` tokens."""
        members: list[EngineMember] = []
        cursor: Optional[str] = None
        for _ in range(_MAX_MEMBER_PAGES):
            minted = self._minter.mint_service_token("members:read")
            params: dict[str, Any] = {"limit": 100}
            if cursor is not None:
                params["cursor"] = cursor
            response = await self._request(
                "GET",
                f"/v1/conversations/{conversation_id}/members",
                bearer_token=minted.token,
                params=params,
            )
            if response.status_code != 200:
                raise EngineHTTPStatusError(response.status_code, _parse_error_code(response))
            try:
                payload = response.json()
                raw_members = payload["members"]
                if not isinstance(raw_members, list):
                    raise TypeError("members must be a list")
                for item in raw_members:
                    principal = item["principal"]
                    kind, sub = _parse_principal(principal)
                    role = item["role"]
                    joined_at = item["joined_at"]
                    members.append(
                        EngineMember(
                            principal=principal,
                            kind=kind,
                            sub=sub,
                            role=role,
                            joined_at=joined_at,
                        )
                    )
                next_cursor = payload.get("next_cursor")
            except EngineHTTPStatusError:
                raise
            except Exception as exc:
                raise EngineHTTPStatusError(502, "invalid_engine_response", "Invalid member page from Engine") from exc

            if not next_cursor:
                return members
            if not isinstance(next_cursor, str) or next_cursor == cursor:
                raise EngineHTTPStatusError(502, "invalid_engine_response", "Invalid pagination cursor from Engine")
            cursor = next_cursor

        raise EngineHTTPStatusError(502, "pagination_limit_exceeded", "Member pagination exceeded maximum page cap")

    async def list_user_group_conversations(self, user_id: str) -> list[tuple[str, str]]:
        """Paginate GET /v1/conversations?kind=group&limit=100 with fresh human `history` tokens.

        Returns `list[(canonical_uuid_str, role)]` where role is `"manager"` or `"member"`.
        Hard-capped at `_MAX_CONVERSATION_PAGES` pages (1000 groups). Never queries direct rooms.
        """
        conversations: list[tuple[str, str]] = []
        cursor: Optional[str] = None
        seen_cursors: set[str] = set()
        for page_index in range(_MAX_CONVERSATION_PAGES):
            minted = self._minter.mint_human_token(user_id=user_id, scopes="history")
            params: dict[str, Any] = {"kind": "group", "limit": 100}
            if cursor is not None:
                params["cursor"] = cursor
            response = await self._request(
                "GET",
                "/v1/conversations",
                bearer_token=minted.token,
                params=params,
            )
            if response.status_code != 200:
                raise EngineHTTPStatusError(response.status_code, _parse_error_code(response))
            try:
                payload = response.json()
                raw_convs = payload["conversations"]
                if not isinstance(raw_convs, list):
                    raise TypeError("conversations must be a list")
                for item in raw_convs:
                    if not isinstance(item, dict):
                        raise TypeError("conversation item must be an object")
                    kind = item.get("kind")
                    if kind != "group":
                        raise ValueError("unexpected or missing conversation kind in group inbox response")
                    conv_id = str(uuid.UUID(item["id"]))
                    role = item["role"]
                    if role not in ("manager", "member"):
                        raise ValueError("invalid conversation role")
                    conversations.append((conv_id, role))
                next_cursor = payload.get("next_cursor")
            except EngineHTTPStatusError:
                raise
            except Exception as exc:
                raise EngineHTTPStatusError(
                    502,
                    "invalid_engine_response",
                    "Invalid conversation inbox page from Engine",
                ) from exc

            if not next_cursor:
                return conversations
            if (
                not isinstance(next_cursor, str)
                or next_cursor == cursor
                or next_cursor in seen_cursors
            ):
                raise EngineHTTPStatusError(
                    502,
                    "invalid_engine_response",
                    "Invalid pagination cursor from Engine",
                )
            if cursor is not None:
                seen_cursors.add(cursor)
            cursor = next_cursor
            if page_index == _MAX_CONVERSATION_PAGES - 1:
                logger.warning(
                    "Truncated user group inbox pagination at hard cap (%d pages)",
                    _MAX_CONVERSATION_PAGES,
                )

        return conversations

    async def check_human_membership(self, conversation_id: str, user_id: str) -> bool:
        """O(1) membership check via internal human `members:read` with limit=1."""
        minted = self._minter.mint_human_token(user_id=user_id, scopes="members:read")
        response = await self._request(
            "GET",
            f"/v1/conversations/{conversation_id}/members",
            bearer_token=minted.token,
            params={"limit": 1},
        )
        if response.status_code == 200:
            return True
        if response.status_code == 404:
            return False
        raise EngineHTTPStatusError(response.status_code, _parse_error_code(response))

    async def add_member(self, conversation_id: str, user_id: str) -> None:
        """POST /v1/conversations/{id}/members/add omitting `role` (idempotent on existing managers)."""
        minted = self._minter.mint_service_token("members:write")
        response = await self._request(
            "POST",
            f"/v1/conversations/{conversation_id}/members/add",
            bearer_token=minted.token,
            json_body={"kind": "human", "sub": user_id},
        )
        if response.status_code != 204:
            raise EngineHTTPStatusError(response.status_code, _parse_error_code(response))

    async def add_agent_member(self, conversation_id: str, agent_sub: str) -> None:
        """POST /v1/conversations/{id}/members/add for a kind='agent' member (idempotent)."""
        minted = self._minter.mint_service_token("members:write")
        response = await self._request(
            "POST",
            f"/v1/conversations/{conversation_id}/members/add",
            bearer_token=minted.token,
            json_body={"kind": "agent", "sub": agent_sub},
        )
        if response.status_code != 204:
            raise EngineHTTPStatusError(response.status_code, _parse_error_code(response))

    async def remove_agent_member(self, conversation_id: str, agent_sub: str) -> int:
        """POST /v1/conversations/{id}/members/remove for a kind='agent' member (idempotent 204/404)."""
        minted = self._minter.mint_service_token("members:write")
        response = await self._request(
            "POST",
            f"/v1/conversations/{conversation_id}/members/remove",
            bearer_token=minted.token,
            json_body={"kind": "agent", "sub": agent_sub},
        )
        if response.status_code in (204, 404):
            return response.status_code
        raise EngineHTTPStatusError(response.status_code, _parse_error_code(response))

    async def get_agent_last_seq(self, conversation_id: str, agent_sub: str) -> int:
        """GET /v1/conversations/{id}/messages?limit=1 as the agent to read current `last_seq`."""
        minted = self._minter.mint_agent_token(agent_sub, ttl_seconds=60)
        response = await self._request(
            "GET",
            f"/v1/conversations/{conversation_id}/messages",
            bearer_token=minted.token,
            params={"limit": 1},
        )
        if response.status_code != 200:
            raise EngineHTTPStatusError(response.status_code, _parse_error_code(response))
        try:
            payload = response.json()
            last_seq = payload["last_seq"]
            if isinstance(last_seq, bool) or not isinstance(last_seq, int) or last_seq < 0:
                raise ValueError("last_seq must be a non-negative integer")
            return last_seq
        except Exception as exc:
            raise EngineHTTPStatusError(
                502, "invalid_engine_response", "Invalid history last_seq from Engine"
            ) from exc

    async def set_member_role(self, conversation_id: str, user_id: str, role: str) -> None:
        """POST /v1/conversations/{id}/members/role with fresh service `members:write` token."""
        minted = self._minter.mint_service_token("members:write")
        response = await self._request(
            "POST",
            f"/v1/conversations/{conversation_id}/members/role",
            bearer_token=minted.token,
            json_body={"kind": "human", "sub": user_id, "role": role},
        )
        if response.status_code != 204:
            raise EngineHTTPStatusError(response.status_code, _parse_error_code(response))

    async def send_message_as_human(
        self,
        conversation_id: str,
        user_id: str,
        *,
        client_key: str,
        text: str,
        reply_to_seq: Optional[int] = None,
        metadata: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        """POST /v1/conversations/{id}/messages as an authenticated human (`scopes='send'`).

        Enforces Messaging Schema v6 `client_key` regex (`^[A-Za-z0-9._-]{1,128}$`, zero colons),
        UTF-8 byte cap (`<= 8192` B), and optional metadata byte cap (`<= 4096` B).
        """
        if not isinstance(client_key, str) or not _CLIENT_KEY_RE.fullmatch(client_key):
            raise ValueError("client_key must match ^[A-Za-z0-9._-]{1,128}$")
        if not isinstance(text, str) or not text.strip():
            raise ValueError("message text must be non-blank")
        if "\x00" in text:
            raise ValueError("message text must not contain NUL bytes")
        if len(text.encode("utf-8")) > _MAX_MESSAGE_TEXT_BYTES:
            raise ValueError(f"message text exceeds {_MAX_MESSAGE_TEXT_BYTES} UTF-8 bytes")
        if reply_to_seq is not None and (isinstance(reply_to_seq, bool) or reply_to_seq < 1):
            raise ValueError("reply_to_seq must be a positive integer")
        if metadata is not None:
            if not isinstance(metadata, dict):
                raise ValueError("metadata must be a dict")
            meta_bytes = json.dumps(
                metadata,
                separators=(",", ":"),
                ensure_ascii=False,
                sort_keys=True,
                allow_nan=False,
            ).encode("utf-8")
            if len(meta_bytes) > _MAX_METADATA_BYTES:
                raise ValueError(f"metadata exceeds {_MAX_METADATA_BYTES} UTF-8 bytes")

        minted = self._minter.mint_human_token(
            user_id=user_id,
            scopes="send",
            ttl_seconds=60,
        )
        body: dict[str, Any] = {
            "client_key": client_key,
            "text": text,
        }
        if reply_to_seq is not None:
            body["reply_to_seq"] = reply_to_seq
        if metadata is not None:
            body["metadata"] = metadata

        response = await self._request(
            "POST",
            f"/v1/conversations/{conversation_id}/messages",
            bearer_token=minted.token,
            json_body=body,
        )
        if response.status_code not in (200, 201):
            raise EngineHTTPStatusError(response.status_code, _parse_error_code(response))
        try:
            payload = response.json()
            if not isinstance(payload, dict) or "id" not in payload or "seq" not in payload:
                raise ValueError("missing id/seq in send response")
            return payload
        except EngineHTTPStatusError:
            raise
        except Exception as exc:
            raise EngineHTTPStatusError(
                502,
                "invalid_engine_response",
                "Invalid message payload from Messaging Engine",
            ) from exc

    async def delete_group(self, conversation_id: str) -> int:
        """POST /v1/conversations/{id}/delete with zero-byte body and service `conversations:delete` token.

        Returns 204 or 404; raises on other status codes or transport errors.
        """
        minted = self._minter.mint_service_token("conversations:delete")
        response = await self._request(
            "POST",
            f"/v1/conversations/{conversation_id}/delete",
            bearer_token=minted.token,
            empty_body=True,
        )
        if response.status_code in (204, 404):
            return response.status_code
        raise EngineHTTPStatusError(response.status_code, _parse_error_code(response))
