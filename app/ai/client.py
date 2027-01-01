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
_DRAFT_TIMEOUT = httpx.Timeout(connect=3.0, read=25.0, write=5.0, pool=5.0)
_RECHECK_TIMEOUT = httpx.Timeout(connect=1.5, read=2.0, write=2.0, pool=2.0)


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
        timeout: Optional[httpx.Timeout] = None,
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
        if timeout is not None:
            kwargs["timeout"] = timeout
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

    async def update_group_settings(
        self,
        *,
        group_id: str,
        mode: Optional[str] = None,
        paused_until: Optional[str] = None,
        include_paused_until: bool = False,
        actor_id: Optional[str] = None,
    ) -> None:
        """Best-effort PATCH /v1/groups/{group_id}/settings with scope `groups:write`."""
        body: dict[str, Any] = {}
        if mode is not None:
            body["mode"] = mode
        if include_paused_until or paused_until is not None:
            body["paused_until"] = paused_until
        if not body:
            raise ValueError("update_group_settings requires at least one field")

        resp = await self._request(
            "PATCH",
            f"/v1/groups/{group_id}/settings",
            scope="groups:write",
            actor_id=actor_id,
            json_body=body,
        )
        if resp.status_code == 200:
            return
        logger.warning(
            "AI Engine update_group_settings unexpected status: group_id=%s status=%s",
            group_id,
            resp.status_code,
        )
        raise AIEngineUnavailableError(f"AI Engine returned HTTP {resp.status_code}")

    async def draft_reply(
        self,
        *,
        actor_id: str,
        payload: dict[str, Any],
    ) -> AIEngineProxyResult:
        """POST /v1/draft-reply with scope `drafts:write` and dedicated LLM timeout.

        Returns AIEngineProxyResult for 200/409/422/429; maps 401/403/5xx/timeouts/transport
        errors to AIEngineUnavailableError without logging DM payload contents.
        """
        resp = await self._request(
            "POST",
            "/v1/draft-reply",
            scope="drafts:write",
            actor_id=actor_id,
            json_body=payload,
            timeout=_DRAFT_TIMEOUT,
        )
        if resp.status_code in (401, 403):
            logger.error(
                "AI Engine rejected Core service token on draft_reply: status=%s",
                resp.status_code,
            )
            raise AIEngineUnavailableError("AI Engine service authentication failed")
        if resp.status_code in (200, 409, 422, 429):
            return AIEngineProxyResult(
                status_code=resp.status_code,
                body=bytes(resp.content),
                content_type=resp.headers.get("content-type", "application/json"),
            )
        logger.warning(
            "AI Engine draft_reply unavailable: status=%s",
            resp.status_code,
        )
        raise AIEngineUnavailableError(f"AI Engine returned HTTP {resp.status_code}")

    async def recheck_activity_conflicts(
        self,
        *,
        activity_id: int,
        org_id: str,
        group_ids: list[str],
        reason: str,
        activity_version: Optional[str] = None,
    ) -> bool:
        """Best-effort POST /v1/activities/{activity_id}/recheck-conflicts (never raises)."""
        try:
            resp = await self._request(
                "POST",
                f"/v1/activities/{activity_id}/recheck-conflicts",
                scope="activities:recheck",
                actor_id=None,
                json_body={
                    "org_id": org_id,
                    "group_ids": group_ids,
                    "reason": reason,
                    "activity_version": activity_version,
                },
                timeout=_RECHECK_TIMEOUT,
            )
        except Exception as exc:
            logger.warning(
                "AI Engine conflict recheck failed: activity_id=%s reason=%s error=%s",
                activity_id,
                reason,
                type(exc).__name__,
            )
            return False

        if resp.status_code in (200, 202, 204):
            return True
        logger.warning(
            "AI Engine conflict recheck unexpected status: activity_id=%s reason=%s status=%s",
            activity_id,
            reason,
            resp.status_code,
        )
        return False

    # ------------------------------------------------------------------
    # V2 Personal Assistant DM & Proposal Lifecycle Methods
    # ------------------------------------------------------------------

    async def register_personal_dm(
        self,
        *,
        user_id: str,
        conversation_id: str,
        agent_sub: str,
        agent_joined_seq: int = 0,
        actor_id: Optional[str] = None,
    ) -> None:
        """Idempotently register a personal DM with AI Engine via PUT /v1/personal-dms/{user_id}."""
        resp = await self._request(
            "PUT",
            f"/v1/personal-dms/{user_id}",
            scope="personal_dms:write",
            actor_id=actor_id,
            json_body={
                "conversation_id": conversation_id,
                "agent_sub": agent_sub,
                "agent_joined_seq": agent_joined_seq,
            },
        )
        if resp.status_code == 204:
            return
        if resp.status_code == 409:
            raise AIEngineConflictError("AI Engine reported personal DM registration conflict")
        logger.warning(
            "AI Engine register_personal_dm unexpected status: user_id=%s status=%s",
            user_id,
            resp.status_code,
        )
        raise AIEngineUnavailableError(f"AI Engine returned HTTP {resp.status_code}")

    async def delete_personal_dm(
        self,
        *,
        user_id: str,
        actor_id: Optional[str] = None,
    ) -> None:
        """Idempotently unregister a personal DM in AI Engine via DELETE /v1/personal-dms/{user_id}."""
        resp = await self._request(
            "DELETE",
            f"/v1/personal-dms/{user_id}",
            scope="personal_dms:write",
            actor_id=actor_id,
            empty_body=True,
        )
        if resp.status_code in (204, 404):
            return
        logger.warning(
            "AI Engine delete_personal_dm unexpected status: user_id=%s status=%s",
            user_id,
            resp.status_code,
        )
        raise AIEngineUnavailableError(f"AI Engine returned HTTP {resp.status_code}")

    async def get_proposal(
        self,
        *,
        proposal_id: str,
        actor_id: str,
        revision: Optional[int] = None,
    ) -> AIEngineProxyResult:
        """GET /v1/proposals/{proposal_id} with scope `proposals:read` and mandatory actor_id."""
        params = {"revision": revision} if revision is not None else None
        resp = await self._request(
            "GET",
            f"/v1/proposals/{proposal_id}",
            scope="proposals:read",
            actor_id=actor_id,
            params=params,
        )
        if resp.status_code in (401, 403):
            logger.error(
                "AI Engine rejected Core service token on get_proposal: status=%s",
                resp.status_code,
            )
            raise AIEngineUnavailableError("AI Engine service authentication failed")
        if resp.status_code in (200, 404, 409, 422):
            return AIEngineProxyResult(
                status_code=resp.status_code,
                body=bytes(resp.content),
                content_type=resp.headers.get("content-type", "application/json"),
            )
        logger.warning(
            "AI Engine get_proposal unavailable: proposal_id=%s status=%s",
            proposal_id,
            resp.status_code,
        )
        raise AIEngineUnavailableError(f"AI Engine returned HTTP {resp.status_code}")

    async def patch_proposal_draft(
        self,
        *,
        proposal_id: str,
        actor_id: str,
        expected_revision: int,
        actions: list[dict[str, Any]],
        allowed_variants: list[str],
        preferred_variant: str,
        publish_blockers: list[str],
        warnings: list[str],
        expected_versions: dict[str, str],
        hydrated_entities: dict[str, Any],
        reset_to_ai_baseline: bool = False,
    ) -> AIEngineProxyResult:
        """PATCH /v1/proposals/{proposal_id}/draft with scope `proposals:write` and actor_id."""
        resp = await self._request(
            "PATCH",
            f"/v1/proposals/{proposal_id}/draft",
            scope="proposals:write",
            actor_id=actor_id,
            json_body={
                "expected_revision": expected_revision,
                "actions": actions,
                "allowed_variants": allowed_variants,
                "preferred_variant": preferred_variant,
                "publish_blockers": publish_blockers,
                "warnings": warnings,
                "expected_versions": expected_versions,
                "hydrated_entities": hydrated_entities,
                "reset_to_ai_baseline": reset_to_ai_baseline,
            },
        )
        if resp.status_code == 403:
            try:
                err_data = resp.json()
            except ValueError:
                err_data = {}
            if isinstance(err_data, dict) and err_data.get("error") == "member_request_read_only":
                return AIEngineProxyResult(
                    status_code=403,
                    body=bytes(resp.content),
                    content_type=resp.headers.get("content-type", "application/json"),
                )
            logger.error(
                "AI Engine rejected Core service token on patch_proposal_draft: status=%s",
                resp.status_code,
            )
            raise AIEngineUnavailableError("AI Engine service authentication failed")
        if resp.status_code == 401:
            logger.error(
                "AI Engine rejected Core service token on patch_proposal_draft: status=%s",
                resp.status_code,
            )
            raise AIEngineUnavailableError("AI Engine service authentication failed")
        if resp.status_code in (200, 404, 409, 422):
            return AIEngineProxyResult(
                status_code=resp.status_code,
                body=bytes(resp.content),
                content_type=resp.headers.get("content-type", "application/json"),
            )
        logger.warning(
            "AI Engine patch_proposal_draft unavailable: proposal_id=%s status=%s",
            proposal_id,
            resp.status_code,
        )
        raise AIEngineUnavailableError(f"AI Engine returned HTTP {resp.status_code}")

    async def begin_proposal_decision(
        self,
        *,
        proposal_id: str,
        actor_id: str,
        revision: int,
        decision: str,
        variant: Optional[str] = None,
    ) -> AIEngineProxyResult:
        """POST /v1/proposals/{proposal_id}/begin-decision with scope `proposals:write`."""
        resp = await self._request(
            "POST",
            f"/v1/proposals/{proposal_id}/begin-decision",
            scope="proposals:write",
            actor_id=actor_id,
            json_body={
                "revision": revision,
                "decision": decision,
                "variant": variant,
            },
        )
        if resp.status_code in (401, 403):
            logger.error(
                "AI Engine rejected Core service token on begin_proposal_decision: status=%s",
                resp.status_code,
            )
            raise AIEngineUnavailableError("AI Engine service authentication failed")
        if resp.status_code in (200, 404, 409, 422):
            return AIEngineProxyResult(
                status_code=resp.status_code,
                body=bytes(resp.content),
                content_type=resp.headers.get("content-type", "application/json"),
            )
        logger.warning(
            "AI Engine begin_proposal_decision unavailable: proposal_id=%s status=%s",
            proposal_id,
            resp.status_code,
        )
        raise AIEngineUnavailableError(f"AI Engine returned HTTP {resp.status_code}")

    async def finalize_proposal_decision(
        self,
        *,
        proposal_id: str,
        actor_id: str,
        payload: dict[str, Any],
    ) -> AIEngineProxyResult:
        """POST /v1/proposals/{proposal_id}/finalize-decision with scope `proposals:write`."""
        resp = await self._request(
            "POST",
            f"/v1/proposals/{proposal_id}/finalize-decision",
            scope="proposals:write",
            actor_id=actor_id,
            json_body=payload,
        )
        if resp.status_code in (401, 403):
            logger.error(
                "AI Engine rejected Core service token on finalize_proposal_decision: status=%s",
                resp.status_code,
            )
            raise AIEngineUnavailableError("AI Engine service authentication failed")
        if resp.status_code in (200, 404, 409, 422):
            return AIEngineProxyResult(
                status_code=resp.status_code,
                body=bytes(resp.content),
                content_type=resp.headers.get("content-type", "application/json"),
            )
        logger.warning(
            "AI Engine finalize_proposal_decision unavailable: proposal_id=%s status=%s",
            proposal_id,
            resp.status_code,
        )
        raise AIEngineUnavailableError(f"AI Engine returned HTTP {resp.status_code}")

    # ------------------------------------------------------------------
    # V3-M2 Command Center: Group Escalations/Knowledge & Member Requests
    # ------------------------------------------------------------------

    async def get_group_escalation(
        self,
        *,
        group_id: str,
        escalation_id: int,
        actor_id: Optional[str] = None,
    ) -> AIEngineProxyResult:
        """GET /v1/groups/{group_id}/escalations/{escalation_id} (scope `escalations:read`)."""
        return await self.proxy(
            "GET",
            f"/v1/groups/{group_id}/escalations/{escalation_id}",
            scope="escalations:read",
            actor_id=actor_id,
        )

    async def list_group_knowledge(
        self,
        *,
        group_id: str,
        actor_id: Optional[str] = None,
        limit: int = 200,
        cursor: Optional[int] = None,
    ) -> AIEngineProxyResult:
        """GET /v1/groups/{group_id}/knowledge (scope `knowledge:read`)."""
        params: dict[str, Any] = {"limit": max(1, min(limit, 200))}
        if cursor is not None:
            params["cursor"] = cursor
        return await self.proxy(
            "GET",
            f"/v1/groups/{group_id}/knowledge",
            scope="knowledge:read",
            actor_id=actor_id,
            params=params,
        )

    async def answer_group_escalation(
        self,
        *,
        group_id: str,
        escalation_id: int,
        actor_id: str,
        payload: dict[str, Any],
    ) -> AIEngineProxyResult:
        """POST /v1/groups/{group_id}/escalations/{escalation_id}/answer (`escalations:write`)."""
        return await self.proxy(
            "POST",
            f"/v1/groups/{group_id}/escalations/{escalation_id}/answer",
            scope="escalations:write",
            actor_id=actor_id,
            json_body=payload,
        )

    async def resolve_group_conflict(
        self,
        *,
        group_id: str,
        conflict_id: int,
        actor_id: str,
        payload: dict[str, Any],
    ) -> AIEngineProxyResult:
        """POST /v1/groups/{group_id}/conflicts/{conflict_id}/resolve (`escalations:write`)."""
        return await self.proxy(
            "POST",
            f"/v1/groups/{group_id}/conflicts/{conflict_id}/resolve",
            scope="escalations:write",
            actor_id=actor_id,
            json_body=payload,
        )

    async def dismiss_group_escalation(
        self,
        *,
        group_id: str,
        escalation_id: int,
        actor_id: str,
    ) -> AIEngineProxyResult:
        """POST /v1/groups/{group_id}/escalations/{escalation_id}/dismiss (`escalations:write`)."""
        return await self.proxy(
            "POST",
            f"/v1/groups/{group_id}/escalations/{escalation_id}/dismiss",
            scope="escalations:write",
            actor_id=actor_id,
            empty_body=True,
        )

    async def create_group_knowledge(
        self,
        *,
        group_id: str,
        actor_id: str,
        payload: dict[str, Any],
    ) -> AIEngineProxyResult:
        """POST /v1/groups/{group_id}/knowledge (scope `knowledge:write`)."""
        return await self.proxy(
            "POST",
            f"/v1/groups/{group_id}/knowledge",
            scope="knowledge:write",
            actor_id=actor_id,
            json_body=payload,
        )

    async def update_group_knowledge(
        self,
        *,
        group_id: str,
        item_id: int,
        actor_id: str,
        payload: dict[str, Any],
    ) -> AIEngineProxyResult:
        """PATCH /v1/groups/{group_id}/knowledge/{item_id} (scope `knowledge:write`)."""
        return await self.proxy(
            "PATCH",
            f"/v1/groups/{group_id}/knowledge/{item_id}",
            scope="knowledge:write",
            actor_id=actor_id,
            json_body=payload,
        )

    async def delete_group_knowledge(
        self,
        *,
        group_id: str,
        item_id: int,
        actor_id: str,
    ) -> AIEngineProxyResult:
        """DELETE /v1/groups/{group_id}/knowledge/{item_id} (scope `knowledge:write`)."""
        return await self.proxy(
            "DELETE",
            f"/v1/groups/{group_id}/knowledge/{item_id}",
            scope="knowledge:write",
            actor_id=actor_id,
            empty_body=True,
        )

    async def get_open_member_request_count(
        self,
        *,
        org_id: int,
        requested_by_user_id: str,
        actor_id: Optional[str] = None,
    ) -> AIEngineProxyResult:
        """GET /v1/proposals/member-requests/open-count (scope `proposals:read`)."""
        return await self.proxy(
            "GET",
            "/v1/proposals/member-requests/open-count",
            scope="proposals:read",
            actor_id=actor_id,
            params={
                "org_id": org_id,
                "requested_by_user_id": requested_by_user_id,
            },
        )

    async def create_member_request_proposal(
        self,
        *,
        actor_id: str,
        payload: dict[str, Any],
    ) -> AIEngineProxyResult:
        """POST /v1/proposals/member-request (scope `proposals:write`, actor_id=requester)."""
        resp = await self._request(
            "POST",
            "/v1/proposals/member-request",
            scope="proposals:write",
            actor_id=actor_id,
            json_body=payload,
        )
        if resp.status_code in (401, 403):
            logger.error(
                "AI Engine rejected Core service token on create_member_request_proposal: status=%s",
                resp.status_code,
            )
            raise AIEngineUnavailableError("AI Engine service authentication failed")
        if resp.status_code in (200, 201, 404, 409, 422):
            return AIEngineProxyResult(
                status_code=resp.status_code,
                body=bytes(resp.content),
                content_type=resp.headers.get("content-type", "application/json"),
            )
        logger.warning(
            "AI Engine create_member_request_proposal unavailable: status=%s",
            resp.status_code,
        )
        raise AIEngineUnavailableError(f"AI Engine returned HTTP {resp.status_code}")

    # ------------------------------------------------------------------
    # V3 Slice 1 Scheduler: Core -> AI Personal DM Notifications
    # ------------------------------------------------------------------

    async def send_personal_dm_notification(
        self,
        *,
        user_id: str,
        payload: dict[str, Any],
    ) -> AIEngineProxyResult:
        """POST /v1/personal-dms/{user_id}/notifications (scope `personal_dms:notify`)."""
        resp = await self._request(
            "POST",
            f"/v1/personal-dms/{user_id}/notifications",
            scope="personal_dms:notify",
            actor_id=None,
            json_body=payload,
        )
        if resp.status_code in (401, 403):
            logger.error(
                "AI Engine rejected Core service token on send_personal_dm_notification: status=%s",
                resp.status_code,
            )
            raise AIEngineUnavailableError("AI Engine service authentication failed")
        if resp.status_code in (200, 202, 404, 409, 422):
            return AIEngineProxyResult(
                status_code=resp.status_code,
                body=bytes(resp.content),
                content_type=resp.headers.get("content-type", "application/json"),
            )
        logger.warning(
            "AI Engine send_personal_dm_notification unavailable: user_id=%s status=%s",
            user_id,
            resp.status_code,
        )
        raise AIEngineUnavailableError(f"AI Engine returned HTTP {resp.status_code}")
