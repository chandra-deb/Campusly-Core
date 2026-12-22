"""Async HTTP client for Core -> AI Engine internal API (`/v1/groups/*`).

Design invariants:
    - Mints a fresh narrow-scope Core -> AI Ed25519 JWT per call (never cached or logged).
    - Disables HTTP redirects (`follow_redirects=False`) and sets explicit timeouts.
    - Holds zero database connections or transactions.
    - Converts AI Engine 5xx/429/401/403/timeout/transport errors into `AIEngineUnavailableError`
      so internal service errors never log out H5 users or break chat.
"""
from __future__ import annotations

from dataclasses import dataclass
import logging
from typing import Any, Optional

import httpx

from app.ai.tokens import CoreToAITokenMinter

logger = logging.getLogger(__name__)

_DEFAULT_TIMEOUT = httpx.Timeout(connect=3.0, read=10.0, write=5.0, pool=5.0)


class AIEngineError(Exception):
    """Base exception for Core -> AI Engine calls."""


class AIEngineUnavailableError(AIEngineError):
    """AI Engine is offline, timed out, returned 5xx/429, or rejected internal service auth."""


class AIEngineConflictError(AIEngineError):
    """AI Engine returned 409 Conflict during group registration."""


@dataclass(frozen=True)
class AIEngineProxyResult:
    """Pass-through HTTP response from AI Engine (2xx or client-actionable 404/409/422)."""

    status_code: int
    body: bytes
    content_type: str


class AIEngineClient:
    """Thin async HTTP client for Core -> AI Engine requests."""

    def __init__(
        self,
        *,
        base_url: str,
        minter: CoreToAITokenMinter,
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
        return f"AIEngineClient(base_url={self._base_url!r}, minter={self._minter!r})"

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def _request(
        self,
        method: str,
        path: str,
        *,
        scope: str,
        actor_id: Optional[str] = None,
        params: Optional[dict[str, Any]] = None,
        json_body: Optional[dict[str, Any]] = None,
        empty_body: bool = False,
    ) -> httpx.Response:
        token = self._minter.sign(scope, actor_id=actor_id)
        url = f"{self._base_url}{path}"
        headers = {
            "Authorization": f"Bearer {token}",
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
            logger.warning("AI Engine request timed out: method=%s path=%s", method, path)
            raise AIEngineUnavailableError("AI Engine request timed out") from exc
        except httpx.HTTPError as exc:
            logger.warning(
                "AI Engine transport error: method=%s path=%s error=%s",
                method,
                path,
                type(exc).__name__,
            )
            raise AIEngineUnavailableError(f"AI Engine transport error: {type(exc).__name__}") from exc

    async def register_group(
        self,
        *,
        group_id: str,
        org_id: str,
        conversation_id: str,
        agent_sub: str,
        agent_joined_seq: int = 0,
        mode: str = "auto",
        actor_id: Optional[str] = None,
    ) -> None:
        """Idempotently register a group with AI Engine via PUT /v1/groups/{group_id}."""
        resp = await self._request(
            "PUT",
            f"/v1/groups/{group_id}",
            scope="groups:write",
            actor_id=actor_id,
            json_body={
                "org_id": org_id,
                "conversation_id": conversation_id,
                "agent_sub": agent_sub,
                "agent_joined_seq": agent_joined_seq,
                "mode": mode,
            },
        )
        if resp.status_code == 204:
            return
        if resp.status_code == 409:
            raise AIEngineConflictError("AI Engine reported group registration conflict")
        logger.warning(
            "AI Engine register_group unexpected status: group_id=%s status=%s",
            group_id,
            resp.status_code,
        )
        raise AIEngineUnavailableError(f"AI Engine returned HTTP {resp.status_code}")

    async def delete_group(
        self,
        *,
        group_id: str,
        actor_id: Optional[str] = None,
    ) -> None:
        """Idempotently delete a group in AI Engine via DELETE /v1/groups/{group_id}."""
        resp = await self._request(
            "DELETE",
            f"/v1/groups/{group_id}",
            scope="groups:write",
            actor_id=actor_id,
            empty_body=True,
        )
        if resp.status_code in (204, 404):
            return
        logger.warning(
            "AI Engine delete_group unexpected status: group_id=%s status=%s",
            group_id,
            resp.status_code,
        )
        raise AIEngineUnavailableError(f"AI Engine returned HTTP {resp.status_code}")

    async def proxy(
        self,
        method: str,
        path: str,
        *,
        scope: str,
        actor_id: Optional[str] = None,
        params: Optional[dict[str, Any]] = None,
        json_body: Optional[dict[str, Any]] = None,
        empty_body: bool = False,
    ) -> AIEngineProxyResult:
        """Forward a Leader Panel / settings call and preserve actionable 2xx/404/409/422 responses."""
        resp = await self._request(
            method,
            path,
            scope=scope,
            actor_id=actor_id,
            params=params,
            json_body=json_body,
            empty_body=empty_body,
        )
        if resp.status_code in (401, 403):
            logger.error(
                "AI Engine rejected Core service token: method=%s path=%s status=%s",
                method,
                path,
                resp.status_code,
            )
            raise AIEngineUnavailableError("AI Engine service authentication failed")
        if resp.status_code == 429 or resp.status_code >= 500:
            logger.warning(
                "AI Engine unavailable: method=%s path=%s status=%s",
                method,
                path,
                resp.status_code,
            )
            raise AIEngineUnavailableError(f"AI Engine returned HTTP {resp.status_code}")
        if 200 <= resp.status_code < 300 or resp.status_code in (404, 409, 422):
            return AIEngineProxyResult(
                status_code=resp.status_code,
                body=bytes(resp.content),
                content_type=resp.headers.get("content-type", "application/json"),
            )
        logger.warning(
            "AI Engine unexpected proxy status: method=%s path=%s status=%s",
            method,
            path,
            resp.status_code,
        )
        raise AIEngineUnavailableError(f"AI Engine returned HTTP {resp.status_code}")
