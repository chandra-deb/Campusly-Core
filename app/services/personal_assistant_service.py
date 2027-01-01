"""Core Personal Assistant Service: personal DM provisioning, 3-step proposal protocol, and receipt sweep.

Invariants:
    - Zero database transactions are held open across Messaging Engine or AI Engine HTTP calls.
    - Every write triggered by `POST /api/messaging/assistant/proposals/{id}/decisions` executes
      locally inside Core in ONE PostgreSQL transaction (`execute_approved_proposal`), never
      delegated to AI Engine.
    - Committed `ai_approval_receipts` rows are authoritative: if Step 3 (`finalize-decision`)
      blips due to an AI Engine outage, Core still returns `200` with receipt-overlaid
      `ProposalDetailOut`, overlays receipts on `GET /proposals/{id}`, and reconciles unsynced
      rows via APScheduler `sweep_unsynced_proposal_receipts`.
"""
from __future__ import annotations

from collections import Counter
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
import logging
import re
from typing import Any, Callable, Optional
import uuid

from pydantic import TypeAdapter, ValidationError as PydanticValidationError
import redis.asyncio as redis
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.ai.client import (
    AIEngineClient,
    AIEngineConflictError,
    AIEngineError,
    AIEngineProxyResult,
    AIEngineUnavailableError,
)
from app.ai.runtime import get_optional_ai_client
from app.ai.tokens import format_personal_agent_sub
from app.core import database as core_database
from app.core.config import settings
from app.exceptions import AuthorizationError, ServiceUnavailableError
from app.messaging.engine_client import EngineError, MessagingEngineClient
from app.models.activity import Activity
from app.models.activity_session import ActivitySession
from app.models.enums import OrgRole
from app.models.messaging import AIApprovalReceipt, AIPersonalDm
from app.models.organization import Organization
from app.models.organization_role import OrganizationRole
from app.models.student import Student
from app.models.user import User, UserType
from app.schemas.ai_tools_v2 import (
    EXTERNAL_EXECUTION_ACTION_TYPES,
    AIBeginDecisionOut,
    CreateActivityBundleAction,
    GrantPowerRequestPayload,
    GroupDeliveryErrorOut,
    PersonalDmOrgOut,
    PersonalDmOut,
    ProposalDecisionRequest,
    ProposalDecisionSummaryOut,
    ProposalDetailOut,
    ProposalDraftPatchRequest,
    ProposalErrorOut,
    ProposalExecutionResultOut,
    ProposalStatus,
    ProposalVariant,
    PublishActivityAction,
    ScheduleActionAction,
    ScheduleActionRequestPayload,
    SubmitPresidentRequestAction,
    V2Action,
    ValidateProposalInput,
    build_receipt_idempotency_key,
    compute_proposal_content_hash,
    serialize_v2_action,
)
from app.services.activity_service import ActivityService
from app.services.ai_assistant_service import (
    AssistantProxyHTTPError,
    notify_activity_updated,
)
from app.services.messaging_service import MessagingService
from app.services.notification_service import notify_activity_published_background
from app.services.permission_service import (
    POWER_ACTIVITY_CREATE,
    POWER_ACTIVITY_PUBLISH,
    POWER_GROUP_NOTICE_SEND,
    POWER_PERSONAL_ASSISTANT_USE,
    PermissionService,
)
from app.services.power_catalog import POWER_PRESETS
from app.services.personal_assistant_executor import (
    ProposalExecutionError,
    ProposalExecutionOutcome,
    check_action_authorization,
    decision_overrides_match,
    deliver_post_publish_notice_outside_tx,
    execute_approved_proposal,
    execute_external_proposal,
    proposal_error_status_code,
    run_validate_proposal_phase_b,
    validate_proposal_phase_a_in_readonly_tx,
)
from app.services.scheduled_action_service import resolve_relative_anchor_timestamp
from app.services.scheduler_service import (
    cancel_priority_finalization,
    schedule_attendance_reminder,
    schedule_block_consumption,
    schedule_priority_finalization,
    schedule_waitlist_expiration,
)

logger = logging.getLogger(__name__)

_ASSISTANT_DISPLAY_NAME = "Campusly Assistant"
_SAFE_ERROR_CODE_RE = re.compile(r"^[a-z0-9_]{1,64}$")
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
_V2_ACTIONS_ADAPTER: TypeAdapter[list[V2Action]] = TypeAdapter(list[V2Action])
_MISSING_PUBLISH_BLOCKER = "Missing activity.publish permission."


def _parse_ai_error(result: AIEngineProxyResult, default_code: str) -> tuple[str, str]:
    try:
        parsed = json.loads(result.body.decode("utf-8"))
    except Exception:
        return default_code, "Proposal operation failed"
    if not isinstance(parsed, dict):
        return default_code, "Proposal operation failed"
    raw_code = parsed.get("error")
    code = (
        raw_code
        if isinstance(raw_code, str) and _SAFE_ERROR_CODE_RE.fullmatch(raw_code)
        else default_code
    )
    raw_msg = parsed.get("message")
    msg = raw_msg if isinstance(raw_msg, str) and raw_msg.strip() else code.replace("_", " ")
    return code, msg[:500]


def _receipt_to_finalize_payload(receipt: AIApprovalReceipt) -> dict[str, Any]:
    error_obj: Optional[dict[str, str]] = None
    if receipt.error_code:
        error_obj = {
            "code": receipt.error_code,
            "message": receipt.error_message or receipt.error_code,
        }
    return {
        "revision": receipt.revision,
        "decision": receipt.decision,
        "variant": receipt.variant,
        "receipt_id": str(receipt.id),
        "content_hash": receipt.content_hash,
        "execution_status": receipt.execution_status,
        "execution_result": receipt.execution_result,
        "error": error_obj,
        "revert_to_pending": False,
    }


def _overlay_receipt_on_proposal(
    proposal: ProposalDetailOut,
    receipt: Optional[AIApprovalReceipt],
    org_name: Optional[str] = None,
) -> ProposalDetailOut:
    """Apply Core's authoritative `ai_approval_receipts` row & `org_name` onto a ProposalDetailOut."""
    updates: dict[str, Any] = {}
    if org_name:
        updates["org_name"] = org_name

    if receipt is not None and receipt.revision == proposal.revision:
        mapped_status: ProposalStatus
        if receipt.execution_status == "succeeded":
            mapped_status = "executed"
        elif receipt.execution_status == "cancelled":
            mapped_status = "cancelled"
        else:
            mapped_status = "failed"

        updates["status"] = mapped_status
        updates["allowed_variants"] = []
        updates["decision"] = ProposalDecisionSummaryOut(
            decision=receipt.decision,  # type: ignore[arg-type]
            variant=receipt.variant,  # type: ignore[arg-type]
            decided_at=receipt.decided_at,
        )
        if receipt.execution_result is not None:
            updates["execution_result"] = ProposalExecutionResultOut.model_validate(
                receipt.execution_result
            )
        if receipt.error_code:
            updates["error"] = ProposalErrorOut(
                code=receipt.error_code,
                message=receipt.error_message or receipt.error_code,
            )
        if receipt.decided_at > proposal.updated_at:
            updates["updated_at"] = receipt.decided_at

    if not updates:
        return proposal
    return proposal.model_copy(update=updates)


def _fallback_proposal_from_receipt(
    *,
    begin_data: Optional[AIBeginDecisionOut],
    receipt: AIApprovalReceipt,
    org_name: str,
) -> ProposalDetailOut:
    """Construct an authoritative `ProposalDetailOut` when AI Engine Step 3 finalize blips."""
    mapped_status: ProposalStatus = (
        "executed"
        if receipt.execution_status == "succeeded"
        else "cancelled"
        if receipt.execution_status == "cancelled"
        else "failed"
    )
    actions = begin_data.actions if begin_data is not None else []
    kind = str(actions[0].get("type", "action")) if actions and isinstance(actions[0], dict) else "action"
    exec_result = (
        ProposalExecutionResultOut.model_validate(receipt.execution_result)
        if receipt.execution_result is not None
        else None
    )
    summary = (
        exec_result.summary
        if exec_result is not None
        else (receipt.error_message or ("Proposal cancelled." if mapped_status == "cancelled" else "Proposal processed."))
    )
    title = (
        str(actions[0].get("title"))
        if actions and isinstance(actions[0], dict) and isinstance(actions[0].get("title"), str)
        else summary[:120]
    )
    pref_variant = receipt.variant or "execute"
    return ProposalDetailOut(
        proposal_id=str(receipt.proposal_id),
        conversation_id=begin_data.conversation_id if begin_data is not None else "",
        org_id=receipt.org_id,
        org_name=org_name,
        revision=receipt.revision,
        status=mapped_status,
        origin=begin_data.origin if begin_data is not None else "self",
        requested_by_user_id=(
            begin_data.requested_by_user_id if begin_data is not None else None
        ),
        requested_by_name=(
            begin_data.requested_by_name if begin_data is not None else None
        ),
        request_reason=(
            begin_data.request_reason if begin_data is not None else None
        ),
        kind=kind,
        title=title,
        summary=summary,
        cloned_from=None,
        changes_from_previous=[],
        allowed_variants=[],
        preferred_variant=pref_variant,  # type: ignore[arg-type]
        publish_blockers=[],
        warnings=[],
        expires_at=receipt.decided_at + timedelta(hours=24),
        created_at=receipt.decided_at,
        updated_at=receipt.decided_at,
        actions=actions,
        decision=ProposalDecisionSummaryOut(
            decision=receipt.decision,  # type: ignore[arg-type]
            variant=receipt.variant,  # type: ignore[arg-type]
            decided_at=receipt.decided_at,
        ),
        execution_result=exec_result,
        error=(
            ProposalErrorOut(
                code=receipt.error_code,
                message=receipt.error_message or receipt.error_code,
            )
            if receipt.error_code
            else None
        ),
    )


def _decode_ai_proposal(result: AIEngineProxyResult) -> ProposalDetailOut:
    """Decode and strictly validate an AI Engine `ProposalDetailOut` payload."""
    try:
        raw = json.loads(result.body.decode("utf-8"))
        if not isinstance(raw, dict):
            raise ValueError("AI proposal payload must be a JSON object")
        if "org_name" not in raw or raw["org_name"] is None:
            raw = {**raw, "org_name": ""}
        return ProposalDetailOut.model_validate(raw)
    except (ValueError, TypeError, PydanticValidationError) as exc:
        logger.warning("Invalid AI proposal response schema: error=%s", type(exc).__name__)
        raise AssistantProxyHTTPError(
            503,
            "assistant_unavailable",
            "Assistant returned an invalid proposal payload",
        ) from None


_PYDANTIC_UNION_TAG_SEGMENTS: frozenset[str] = frozenset(
    {
        "at_time",
        "relative_to_event",
        "after_schedule",
        "create_activity_bundle",
        "update_activity",
        "publish_activity",
        "add_session",
        "update_session",
        "delete_session",
        "create_attendance_window",
        "extend_attendance_window",
        "activate_attendance_window",
        "deactivate_attendance_window",
        "assign_session_volunteers",
        "remove_session_volunteer",
        "post_group_notice",
        "answer_group_escalation",
        "resolve_group_conflict",
        "dismiss_group_escalation",
        "add_group_knowledge",
        "update_group_knowledge",
        "remove_group_knowledge",
        "add_org_member",
        "update_org_member_powers",
        "update_org_member_title",
        "remove_org_member",
        "assign_acting_president",
        "revoke_acting_president",
        "add_org_group_leader",
        "submit_president_request",
        "schedule_action",
        "reschedule_scheduled_action",
        "cancel_scheduled_action",
        "resume_scheduled_action",
        "grant_org_member_powers",
    }
)


def _format_pydantic_validation_errors(
    exc: PydanticValidationError,
) -> list[dict[str, Any]]:
    """Convert Pydantic ValidationError into structured draft-patch `errors[]` items."""
    items: list[dict[str, Any]] = []
    for err in exc.errors():
        loc = list(err.get("loc") or ())
        action_index = 0
        idx = 0
        if idx < len(loc) and loc[idx] == "actions":
            idx += 1
            if idx < len(loc) and isinstance(loc[idx], int):
                action_index = loc[idx]
                idx += 1
                if idx < len(loc) and isinstance(loc[idx], str):
                    seg = loc[idx]
                    if seg in _PYDANTIC_UNION_TAG_SEGMENTS or (
                        seg[:1].isupper() and "[" not in seg
                    ):
                        idx += 1

        field_parts: list[str] = []
        prev_was_union_container = False
        for seg in loc[idx:]:
            if isinstance(seg, int):
                if field_parts:
                    field_parts[-1] = f"{field_parts[-1]}[{seg}]"
                else:
                    field_parts.append(f"[{seg}]")
                prev_was_union_container = False
                continue
            seg_str = str(seg)
            if "[" in seg_str or seg_str.startswith("function-"):
                continue
            if prev_was_union_container and (
                seg_str in _PYDANTIC_UNION_TAG_SEGMENTS or seg_str[:1].isupper()
            ):
                prev_was_union_container = False
                continue
            field_parts.append(seg_str)
            prev_was_union_container = seg_str in ("trigger", "action", "requested_action")

        field = ".".join(field_parts) if field_parts else None
        field_path = (
            f"actions[{action_index}].{field}" if field else f"actions[{action_index}]"
        )
        msg = str(err.get("msg") or "Invalid value")
        if msg.startswith("Value error, "):
            msg = msg[len("Value error, "):]
        items.append(
            {
                "action_index": action_index,
                "field": field,
                "field_path": field_path,
                "code": str(err.get("type") or "validation_error"),
                "message": msg,
            }
        )
    return items


def _check_action_type_lock(
    current_actions: list[dict[str, Any]],
    candidate_actions: list[dict[str, Any]],
) -> None:
    """Enforce §2.1 top-level action-type lock on direct draft PATCH."""
    current_types = [
        a.get("type") for a in current_actions if isinstance(a, dict)
    ]
    new_types = [
        a.get("type") if isinstance(a, dict) else None for a in candidate_actions
    ]
    if not current_types:
        return

    if all(t == "schedule_action" for t in current_types):
        if not candidate_actions or not all(t == "schedule_action" for t in new_types):
            raise AssistantProxyHTTPError(
                422,
                "action_type_change_unsupported",
                "Direct edits cannot switch top-level action types; ask the assistant in chat to change the proposal type.",
                extra={
                    "errors": [
                        {
                            "action_index": 0,
                            "field": "type",
                            "field_path": "actions[0].type",
                            "code": "action_type_change_unsupported",
                            "message": "Direct edits can add, remove, or edit schedule steps but cannot switch action types.",
                        }
                    ]
                },
            )
        return

    if new_types != current_types:
        raise AssistantProxyHTTPError(
            422,
            "action_type_change_unsupported",
            "Direct edits cannot switch top-level action types; ask the assistant in chat to change the proposal type.",
            extra={
                "errors": [
                    {
                        "action_index": 0,
                        "field": "type",
                        "field_path": "actions[0].type",
                        "code": "action_type_change_unsupported",
                        "message": "Direct edits cannot switch top-level action types.",
                    }
                ]
            },
        )


def parse_draft_patch_request(raw_body: Any) -> ProposalDraftPatchRequest:
    """Validate draft PATCH envelope into `ProposalDraftPatchRequest`, mapping errors to standard 422 JSON."""
    if not isinstance(raw_body, dict):
        raise AssistantProxyHTTPError(
            422,
            "validation_failed",
            "Request body must be a JSON object",
            extra={
                "errors": [
                    {
                        "action_index": 0,
                        "field": None,
                        "field_path": "body",
                        "code": "dict_type",
                        "message": "Request body must be a JSON object",
                    }
                ]
            },
        )
    try:
        return ProposalDraftPatchRequest.model_validate(raw_body)
    except PydanticValidationError as exc:
        items: list[dict[str, Any]] = []
        is_invalid_variant = False
        for err in exc.errors():
            loc = list(err.get("loc") or ())
            field_parts = [str(seg) for seg in loc if not isinstance(seg, int)]
            field = ".".join(field_parts) if field_parts else None
            field_path = field or "body"
            code = str(err.get("type") or "validation_error")
            msg = str(err.get("msg") or "Invalid request")
            if msg.startswith("Value error, "):
                msg = msg[len("Value error, "):]
            if field == "preferred_variant" and code == "literal_error":
                is_invalid_variant = True
                code = "invalid_variant"
            items.append(
                {
                    "action_index": 0,
                    "field": field,
                    "field_path": field_path,
                    "code": code,
                    "message": msg,
                }
            )
        err_code = "invalid_variant" if is_invalid_variant and len(items) == 1 else "validation_failed"
        first_msg = items[0]["message"] if items else "Invalid draft patch request"
        raise AssistantProxyHTTPError(
            422,
            err_code,
            first_msg,
            extra={"errors": items},
        ) from None


def _extract_relative_trigger_entries(
    actions: list[dict[str, Any]],
) -> list[tuple[Optional[str], str, dict[str, Any]]]:
    """Return `(stable_key, inner_type, trigger_dict)` for all `relative_to_event` triggers."""
    found: list[tuple[Optional[str], str, dict[str, Any]]] = []
    for idx, act in enumerate(actions):
        if not isinstance(act, dict):
            continue
        act_type = act.get("type")
        if act_type == "schedule_action":
            trig = act.get("trigger")
            if isinstance(trig, dict) and trig.get("type") == "relative_to_event":
                step_ref = act.get("step_ref")
                stable_key = (
                    f"ref:{step_ref.strip()}"
                    if isinstance(step_ref, str) and step_ref.strip()
                    else None
                )
                inner_act = act.get("action")
                inner_type = (
                    str(inner_act.get("type"))
                    if isinstance(inner_act, dict) and isinstance(inner_act.get("type"), str)
                    else ""
                )
                found.append((stable_key, f"schedule_action:{inner_type}", trig))
        elif act_type in ("reschedule_scheduled_action", "resume_scheduled_action"):
            trig = act.get("trigger")
            if isinstance(trig, dict) and trig.get("type") == "relative_to_event":
                sa_id = act.get("scheduled_action_id")
                stable_key = (
                    f"sa:{sa_id.strip()}"
                    if isinstance(sa_id, str) and sa_id.strip()
                    else f"idx:{idx}"
                )
                found.append((stable_key, str(act_type), trig))
        elif act_type == "submit_president_request":
            req_act = act.get("requested_action")
            if isinstance(req_act, dict) and req_act.get("type") == "schedule_action":
                trig = req_act.get("trigger")
                if isinstance(trig, dict) and trig.get("type") == "relative_to_event":
                    found.append((f"req:{idx}", "submit_president_request:schedule_action", trig))
    return found


def _relative_trigger_signature(trig: dict[str, Any]) -> tuple[Any, Any, Any, Any]:
    return (
        trig.get("activity_id"),
        trig.get("session_id"),
        trig.get("anchor"),
        trig.get("offset_minutes"),
    )


async def _refresh_relative_triggers_in_readonly_tx(
    session: AsyncSession,
    *,
    org_id: int,
    current_actions: list[dict[str, Any]],
    candidate_actions: list[dict[str, Any]],
    is_reset: bool,
) -> None:
    """Re-derive `expected_resolved_run_at` when user PATCH edits relative trigger offset/anchor."""
    current_entries = _extract_relative_trigger_entries(current_actions)
    current_by_key: dict[str, tuple[Any, Any, Any, Any]] = {}
    unkeyed_counter: Counter[tuple[str, Any, Any, Any, Any, Any]] = Counter()
    for stable_key, inner_type, trig in current_entries:
        sig = _relative_trigger_signature(trig)
        if stable_key is not None:
            current_by_key[stable_key] = sig
        else:
            unkeyed_counter[(inner_type, *sig, trig.get("expected_resolved_run_at"))] += 1

    candidate_entries = _extract_relative_trigger_entries(candidate_actions)
    if not candidate_entries:
        return

    act_cache: dict[int, tuple[Optional[Activity], dict[int, ActivitySession]]] = {}

    for stable_key, inner_type, trig in candidate_entries:
        sig = _relative_trigger_signature(trig)
        if not is_reset and trig.get("expected_resolved_run_at") is not None:
            if stable_key is not None:
                if current_by_key.get(stable_key) == sig:
                    continue
            else:
                unkeyed_key = (inner_type, *sig, trig.get("expected_resolved_run_at"))
                if unkeyed_counter[unkeyed_key] > 0:
                    unkeyed_counter[unkeyed_key] -= 1
                    continue

        raw_act_id = trig.get("activity_id")
        raw_anchor = trig.get("anchor")
        raw_offset = trig.get("offset_minutes")
        raw_sess_id = trig.get("session_id")
        if (
            not isinstance(raw_act_id, int)
            or isinstance(raw_act_id, bool)
            or not isinstance(raw_anchor, str)
            or not isinstance(raw_offset, int)
            or isinstance(raw_offset, bool)
        ):
            continue
        if raw_sess_id is not None and (
            not isinstance(raw_sess_id, int) or isinstance(raw_sess_id, bool)
        ):
            continue

        if raw_act_id not in act_cache:
            act_row = (
                await session.exec(
                    select(Activity).where(
                        Activity.id == raw_act_id,
                        Activity.org_id == org_id,
                    )
                )
            ).first()
            sess_map: dict[int, ActivitySession] = {}
            if act_row is not None:
                sess_rows = list(
                    (
                        await session.exec(
                            select(ActivitySession).where(
                                ActivitySession.activity_id == raw_act_id
                            )
                        )
                    ).all()
                )
                sess_map = {
                    int(s.id): s for s in sess_rows if s.id is not None
                }
            act_cache[raw_act_id] = (act_row, sess_map)

        act_row, sess_map = act_cache[raw_act_id]
        if act_row is None:
            continue
        anchor_ts = resolve_relative_anchor_timestamp(
            act_row,
            sess_map,
            anchor=raw_anchor,
            session_id=raw_sess_id,
        )
        if anchor_ts is None:
            continue
        resolved_run = (anchor_ts + timedelta(minutes=raw_offset)).astimezone(timezone.utc)
        trig["expected_resolved_run_at"] = resolved_run.isoformat().replace("+00:00", "Z")


def _extract_activity_id_for_action(action: V2Action) -> Optional[int]:
    """Return the primary target `activity_id` for optimistic-version recovery metadata."""
    direct = getattr(action, "activity_id", None)
    if isinstance(direct, int):
        return direct
    if isinstance(action, ScheduleActionAction):
        inner = action.action
        inner_linked = getattr(inner, "linked_activity_id", None)
        if isinstance(inner_linked, int):
            return inner_linked
        inner_act = getattr(inner, "activity_id", None)
        if isinstance(inner_act, int):
            return inner_act
        trig_act = getattr(action.trigger, "activity_id", None)
        if isinstance(trig_act, int):
            return trig_act
    if isinstance(action, SubmitPresidentRequestAction):
        req_inner = action.requested_action
        req_act = getattr(req_inner, "activity_id", None)
        if isinstance(req_act, int):
            return req_act
        if isinstance(req_inner, ScheduleActionRequestPayload):
            nested_linked = getattr(req_inner.action, "linked_activity_id", None)
            if isinstance(nested_linked, int):
                return nested_linked
            nested_act = getattr(req_inner.action, "activity_id", None)
            if isinstance(nested_act, int):
                return nested_act
            trig_act = getattr(req_inner.trigger, "activity_id", None)
            if isinstance(trig_act, int):
                return trig_act
    return None


class PersonalAssistantService:
    """Orchestrates V2 Personal DM provisioning, live proposal hydration, and 3-step decisions."""

    def __init__(
        self,
        *,
        engine_client: MessagingEngineClient,
        ai_client: Optional[AIEngineClient] = None,
        redis_client: Optional[redis.Redis] = None,
        session_maker: Optional[Callable[[], AsyncSession]] = None,
    ) -> None:
        self._engine = engine_client
        self._ai = ai_client
        self._redis = redis_client
        self._session_maker_override = session_maker

    def _open_session(self) -> AsyncSession:
        maker = self._session_maker_override or core_database.async_session_maker
        return maker()

    def _session_maker(self) -> Callable[[], AsyncSession]:
        return self._session_maker_override or core_database.async_session_maker

    async def _get_org_name(self, org_id: int) -> str:
        async with self._open_session() as session:
            name = (
                await session.exec(
                    select(Organization.name).where(Organization.id == org_id)
                )
            ).first()
            return name or ""

    async def _overlay_revocation_on_proposal(
        self,
        *,
        caller: User,
        proposal: ProposalDetailOut,
    ) -> ProposalDetailOut:
        """Overlay live mid-flight power revocations onto `pending_approval` proposals."""
        if proposal.status != "pending_approval" or not proposal.actions:
            return proposal

        try:
            parsed_actions = _V2_ACTIONS_ADAPTER.validate_python(proposal.actions)
        except PydanticValidationError as exc:
            logger.warning(
                "Could not parse proposal actions for revocation overlay: proposal_id=%s error=%s",
                proposal.proposal_id,
                type(exc).__name__,
            )
            return proposal

        if not parsed_actions:
            return proposal

        async with self._open_session() as session:
            create_bundle_act = next(
                (a for a in parsed_actions if isinstance(a, CreateActivityBundleAction)),
                None,
            )
            if create_bundle_act is not None:
                can_create = await PermissionService.can(
                    session,
                    caller,
                    POWER_ACTIVITY_CREATE,
                    org_id=proposal.org_id,
                )
                can_publish = await PermissionService.can(
                    session,
                    caller,
                    POWER_ACTIVITY_PUBLISH,
                    org_id=proposal.org_id,
                )
                if not can_create:
                    new_allowed = [
                        v for v in proposal.allowed_variants if v != "publish"
                    ]
                    new_preferred: ProposalVariant = (
                        proposal.preferred_variant
                        if proposal.preferred_variant != "publish"
                        else (new_allowed[0] if new_allowed else "draft")
                    )
                    new_blockers = list(proposal.publish_blockers)
                    if not can_publish and _MISSING_PUBLISH_BLOCKER not in new_blockers:
                        new_blockers.append(_MISSING_PUBLISH_BLOCKER)
                    return proposal.model_copy(
                        update={
                            "allowed_variants": new_allowed,
                            "preferred_variant": new_preferred,
                            "publish_blockers": new_blockers,
                            "missing_powers": [POWER_ACTIVITY_CREATE],
                        }
                    )
                if not can_publish:
                    new_allowed = [
                        v for v in proposal.allowed_variants if v != "publish"
                    ] or ["draft"]
                    new_preferred = (
                        proposal.preferred_variant
                        if proposal.preferred_variant in new_allowed
                        else new_allowed[0]
                    )
                    new_blockers = list(proposal.publish_blockers)
                    if _MISSING_PUBLISH_BLOCKER not in new_blockers:
                        new_blockers.append(_MISSING_PUBLISH_BLOCKER)
                    return proposal.model_copy(
                        update={
                            "allowed_variants": new_allowed,
                            "preferred_variant": new_preferred,
                            "publish_blockers": new_blockers,
                            "missing_powers": [],
                        }
                    )
                if (
                    "publish" in proposal.allowed_variants
                    and create_bundle_act.post_publish_notice is not None
                ):
                    can_notice = await PermissionService.can(
                        session,
                        caller,
                        POWER_GROUP_NOTICE_SEND,
                        org_id=proposal.org_id,
                    )
                    if not can_notice:
                        return proposal.model_copy(
                            update={"missing_powers": [POWER_GROUP_NOTICE_SEND]}
                        )
                return proposal.model_copy(update={"missing_powers": []})

            missing_set: set[str] = set()
            for act_item in parsed_actions:
                missing_auth = await check_action_authorization(
                    session, caller, proposal.org_id, act_item
                )
                if missing_auth is not None:
                    missing_set.add(missing_auth)
                if (
                    isinstance(act_item, PublishActivityAction)
                    and act_item.post_publish_notice is not None
                ):
                    if not await PermissionService.can(
                        session, caller, POWER_GROUP_NOTICE_SEND, org_id=proposal.org_id
                    ):
                        missing_set.add(POWER_GROUP_NOTICE_SEND)
                if isinstance(act_item, SubmitPresidentRequestAction):
                    inner_req = act_item.requested_action
                    if await PermissionService.is_real_president(
                        session, caller, proposal.org_id
                    ):
                        missing_set.add("already_org_president")
                    elif caller.user_type == UserType.ADMIN:
                        org_row = await session.get(Organization, proposal.org_id)
                        if (
                            (org_row is not None and org_row.created_by == caller.id)
                            or inner_req.type != "add_org_group_leader"
                        ):
                            missing_set.add("already_authorized")
                    else:
                        acting_row = (
                            await session.exec(
                                select(OrganizationRole.id)
                                .join(Student, Student.id == OrganizationRole.student_id)
                                .where(
                                    Student.user_id == caller.id,
                                    OrganizationRole.org_id == proposal.org_id,
                                    OrganizationRole.role == OrgRole.PRESIDENT,
                                    OrganizationRole.is_acting == True,  # noqa: E712
                                    OrganizationRole.is_active == True,  # noqa: E712
                                )
                            )
                        ).first()
                        if acting_row is not None:
                            if inner_req.type != "add_org_group_leader":
                                missing_set.add("already_authorized")
                        elif inner_req.type == "publish_activity":
                            if await PermissionService.can(
                                session, caller, POWER_ACTIVITY_PUBLISH, org_id=proposal.org_id
                            ):
                                missing_set.add("already_authorized")
                        elif isinstance(inner_req, ScheduleActionRequestPayload):
                            if inner_req.action.type == "publish_activity":
                                if await PermissionService.can(
                                    session, caller, POWER_ACTIVITY_PUBLISH, org_id=proposal.org_id
                                ):
                                    missing_set.add("already_authorized")
                        elif isinstance(inner_req, GrantPowerRequestPayload):
                            target_powers = (
                                set(POWER_PRESETS[inner_req.preset_id].direct_powers)
                                if inner_req.preset_id is not None
                                and inner_req.preset_id in POWER_PRESETS
                                else set(inner_req.powers or [])
                            )
                            if target_powers:
                                already_has_all = True
                                for target_power in sorted(target_powers):
                                    if not await PermissionService.can(
                                        session, caller, target_power, org_id=proposal.org_id
                                    ):
                                        already_has_all = False
                                        break
                                if already_has_all:
                                    missing_set.add("already_authorized")
            update_fields: dict[str, Any] = {"missing_powers": sorted(missing_set)}
            if (
                POWER_ACTIVITY_PUBLISH in missing_set
                or POWER_ACTIVITY_CREATE in missing_set
            ) and (
                "publish" in proposal.allowed_variants
                or proposal.preferred_variant == "publish"
            ):
                stripped = [v for v in proposal.allowed_variants if v != "publish"]
                update_fields["allowed_variants"] = stripped
                if proposal.preferred_variant == "publish":
                    update_fields["preferred_variant"] = stripped[0] if stripped else "draft"
            return proposal.model_copy(update=update_fields)

    async def _parse_ai_proposal(
        self,
        result: AIEngineProxyResult,
        *,
        receipt: Optional[AIApprovalReceipt] = None,
        caller: Optional[User] = None,
    ) -> ProposalDetailOut:
        proposal = _decode_ai_proposal(result)
        org_name = proposal.org_name or await self._get_org_name(proposal.org_id)
        overlaid = _overlay_receipt_on_proposal(proposal, receipt, org_name=org_name)
        if caller is not None and overlaid.status == "pending_approval":
            return await self._overlay_revocation_on_proposal(
                caller=caller, proposal=overlaid
            )
        return overlaid

    async def _mark_receipt_synced(self, receipt_id: uuid.UUID) -> None:
        async with self._open_session() as session:
            row = (
                await session.exec(
                    select(AIApprovalReceipt)
                    .where(AIApprovalReceipt.id == receipt_id)
                    .with_for_update()
                )
            ).first()
            if row is not None and row.ai_synced_at is None:
                row.ai_synced_at = (
                    await session.execute(sa.select(sa.func.statement_timestamp()))
                ).scalar_one()
                session.add(row)
                await session.commit()

    async def _ensure_personal_dm_for_user(
        self, *, target_user: User, force_resync: bool = False
    ) -> tuple[str, str]:
        """Lazily provision canonical Messaging direct DM & register with AI Engine for any user."""
        async with self._open_session() as session:
            existing_dm = (
                await session.exec(
                    select(AIPersonalDm).where(
                        AIPersonalDm.user_id == target_user.id,
                    )
                )
            ).first()
            dm_conv_id = str(existing_dm.conversation_id) if existing_dm is not None else None
            dm_agent_sub = existing_dm.agent_sub if existing_dm is not None else None
            dm_joined_seq = existing_dm.agent_joined_seq if existing_dm is not None else 0
            dm_status = existing_dm.status if existing_dm is not None else None
            dm_synced = (
                (not force_resync)
                and existing_dm.ai_synced_at is not None
                and existing_dm.status == "active"
                if existing_dm is not None
                else False
            )

        # Fail closed BEFORE creating Messaging or DB state when AI Engine is disabled.
        if (dm_conv_id is None or not dm_synced or dm_status != "active") and self._ai is None:
            raise AssistantProxyHTTPError(
                503,
                "assistant_unavailable",
                "Personal Assistant is disabled",
            )

        # Lazy canonical Messaging `direct` conversation provisioning (ZERO DB tx open!)
        if dm_conv_id is None:
            agent_sub = format_personal_agent_sub(target_user.id)
            provision_body = {
                "kind": "direct",
                "visibility": "private",
                "admission": "managed",
                "members": [
                    {"kind": "human", "sub": target_user.id},
                    {"kind": "agent", "sub": agent_sub},
                ],
            }
            try:
                provisioned_cid = await self._engine.provision_conversation(provision_body)
            except EngineError:
                raise AssistantProxyHTTPError(
                    503,
                    "messaging_unavailable",
                    "Messaging service temporarily unavailable",
                ) from None

            conv_uuid = uuid.UUID(provisioned_cid)
            async with self._open_session() as session:
                db_now = (
                    await session.execute(sa.select(sa.func.statement_timestamp()))
                ).scalar_one()
                stmt = (
                    pg_insert(AIPersonalDm)
                    .values(
                        id=uuid.uuid4(),
                        user_id=target_user.id,
                        conversation_id=conv_uuid,
                        agent_sub=agent_sub,
                        status="active",
                        agent_joined_seq=0,
                        ai_synced_at=None,
                        created_at=db_now,
                        updated_at=db_now,
                    )
                    .on_conflict_do_nothing(index_elements=["user_id"])
                    .returning(AIPersonalDm.id)
                )
                await session.execute(stmt)
                await session.commit()

                dm_row = (
                    await session.exec(
                        select(AIPersonalDm).where(AIPersonalDm.user_id == target_user.id)
                    )
                ).first()
                assert dm_row is not None
                dm_conv_id = str(dm_row.conversation_id)
                dm_agent_sub = dm_row.agent_sub
                dm_joined_seq = dm_row.agent_joined_seq
                dm_status = dm_row.status
                dm_synced = dm_row.ai_synced_at is not None and dm_row.status == "active"

        assert dm_conv_id is not None and dm_agent_sub is not None

        # Ensure registered & active with AI Engine (`PUT /v1/personal-dms/{user_id}`, ZERO DB tx open!)
        if force_resync or not dm_synced or dm_status != "active":
            assert self._ai is not None
            try:
                await self._ai.register_personal_dm(
                    user_id=target_user.id,
                    conversation_id=dm_conv_id,
                    agent_sub=dm_agent_sub,
                    agent_joined_seq=dm_joined_seq,
                    actor_id=target_user.id,
                )
            except AIEngineConflictError:
                raise AssistantProxyHTTPError(
                    409,
                    "personal_dm_conflict",
                    "Personal DM registration conflict in AI Engine",
                ) from None
            except AIEngineUnavailableError:
                raise AssistantProxyHTTPError(
                    503,
                    "assistant_unavailable",
                    "Assistant is temporarily unavailable",
                ) from None

            async with self._open_session() as session:
                dm_row = (
                    await session.exec(
                        select(AIPersonalDm)
                        .where(AIPersonalDm.user_id == target_user.id)
                        .with_for_update()
                    )
                ).first()
                if dm_row is not None:
                    db_now = (
                        await session.execute(sa.select(sa.func.statement_timestamp()))
                    ).scalar_one()
                    dm_row.status = "active"
                    dm_row.ai_synced_at = db_now
                    dm_row.updated_at = db_now
                    session.add(dm_row)
                    await session.commit()

        return dm_conv_id, dm_agent_sub

    # ------------------------------------------------------------------
    # 6.1 POST /api/messaging/assistant/personal-dm
    # ------------------------------------------------------------------

    async def open_personal_dm(self, *, caller: User) -> PersonalDmOut:
        """Check C6 eligibility, lazily provision canonical direct DM, and sync to AI Engine."""
        async with self._open_session() as session:
            eligible = await PermissionService.can(
                session, caller, POWER_PERSONAL_ASSISTANT_USE
            )
            if not eligible:
                return PersonalDmOut(
                    eligible=False,
                    conversation_id=None,
                    agent_sub=None,
                    assistant_name=None,
                    default_timezone=settings.AI_DEFAULT_TIMEZONE,
                    organizations=[],
                )
            orgs = await PermissionService.list_authorized_organizations(session, caller)

        org_outs = [
            PersonalDmOrgOut(
                org_id=o.org_id,
                name=o.name,
                role=o.role,
                is_acting=o.is_acting,
                display_title=o.display_title,
                powers=list(o.powers),
                can_manage_members=o.can_manage_members,
                can_manage_acting_presidents=o.can_manage_acting_presidents,
            )
            for o in orgs
        ]

        dm_conv_id, dm_agent_sub = await self._ensure_personal_dm_for_user(
            target_user=caller
        )

        return PersonalDmOut(
            eligible=True,
            conversation_id=dm_conv_id,
            agent_sub=dm_agent_sub,
            assistant_name=_ASSISTANT_DISPLAY_NAME,
            default_timezone=settings.AI_DEFAULT_TIMEZONE,
            organizations=org_outs,
        )

    # ------------------------------------------------------------------
    # 6.2 GET /api/messaging/assistant/proposals/{proposal_id}
    # ------------------------------------------------------------------

    async def get_proposal(
        self,
        *,
        caller: User,
        proposal_id: str,
        revision: Optional[int] = None,
    ) -> ProposalDetailOut:
        """Proxy live proposal from AI Engine and overlay authoritative Core receipt truth."""
        if self._ai is None:
            raise AssistantProxyHTTPError(
                503, "assistant_unavailable", "Personal Assistant is disabled"
            )
        try:
            proposal_uuid = uuid.UUID(proposal_id)
        except (ValueError, TypeError):
            raise AssistantProxyHTTPError(
                404, "proposal_not_found", "Proposal not found"
            ) from None

        async with self._open_session() as session:
            if not await PermissionService.can(
                session, caller, POWER_PERSONAL_ASSISTANT_USE
            ):
                raise AssistantProxyHTTPError(
                    403, "permission_denied", "Organizer access is no longer active"
                )
            receipts = list(
                (
                    await session.exec(
                        select(AIApprovalReceipt)
                        .where(
                            AIApprovalReceipt.proposal_id == proposal_uuid,
                            AIApprovalReceipt.user_id == caller.id,
                        )
                        .order_by(AIApprovalReceipt.revision.desc())
                    )
                ).all()
            )

        try:
            result = await self._ai.get_proposal(
                proposal_id=str(proposal_uuid),
                actor_id=caller.id,
                revision=revision,
            )
        except AIEngineUnavailableError:
            raise AssistantProxyHTTPError(
                503, "assistant_unavailable", "Assistant is temporarily unavailable"
            ) from None

        if result.status_code == 404:
            raise AssistantProxyHTTPError(
                404, "proposal_not_found", "Proposal not found"
            )
        if result.status_code != 200:
            code, msg = _parse_ai_error(result, "assistant_unavailable")
            raise AssistantProxyHTTPError(503, code, msg)

        proposal = _decode_ai_proposal(result)

        matching_receipt = next(
            (r for r in receipts if r.revision == proposal.revision),
            None,
        )
        org_name = proposal.org_name or await self._get_org_name(proposal.org_id)
        overlaid = _overlay_receipt_on_proposal(
            proposal, matching_receipt, org_name=org_name
        )
        if overlaid.status == "pending_approval":
            return await self._overlay_revocation_on_proposal(
                caller=caller, proposal=overlaid
            )
        return overlaid

    async def _best_effort_get_proposal_dict(
        self, *, caller: User, proposal_id: str
    ) -> Optional[dict[str, Any]]:
        try:
            detail = await self.get_proposal(caller=caller, proposal_id=proposal_id)
            return detail.model_dump(mode="json")
        except Exception:
            return None

    async def ensure_assistant_access(self, *, caller: User) -> None:
        """Verify caller holds global `personal_assistant.use` in one short DB session."""
        async with self._open_session() as session:
            if not await PermissionService.can(
                session, caller, POWER_PERSONAL_ASSISTANT_USE
            ):
                raise AssistantProxyHTTPError(
                    403, "permission_denied", "Organizer access is no longer active"
                )

    # ------------------------------------------------------------------
    # 6.2b PATCH /api/messaging/assistant/proposals/{proposal_id}/draft
    # ------------------------------------------------------------------

    async def patch_proposal_draft(
        self,
        *,
        caller: User,
        proposal_id: str,
        request: ProposalDraftPatchRequest,
    ) -> ProposalDetailOut:
        """Validate a direct user draft edit (or baseline reset) and append `rN+1` in AI Engine.

        Maintains zero DB transactions open across any AI Engine or Messaging Engine HTTP call.
        """
        if self._ai is None:
            raise AssistantProxyHTTPError(
                503, "assistant_unavailable", "Personal Assistant is disabled"
            )
        try:
            proposal_uuid = uuid.UUID(proposal_id)
        except (ValueError, TypeError):
            raise AssistantProxyHTTPError(
                404, "proposal_not_found", "Proposal not found"
            ) from None

        await self.ensure_assistant_access(caller=caller)

        # Step 1: Load live current proposal from AI Engine (ZERO DB TX open)
        try:
            curr_res = await self._ai.get_proposal(
                proposal_id=str(proposal_uuid),
                actor_id=caller.id,
            )
        except AIEngineUnavailableError:
            raise AssistantProxyHTTPError(
                503, "assistant_unavailable", "Assistant is temporarily unavailable"
            ) from None

        if curr_res.status_code == 404:
            raise AssistantProxyHTTPError(
                404, "proposal_not_found", "Proposal not found"
            )
        if curr_res.status_code != 200:
            code, msg = _parse_ai_error(curr_res, "assistant_unavailable")
            raise AssistantProxyHTTPError(503, code, msg)

        current = _decode_ai_proposal(curr_res)
        now_utc = datetime.now(timezone.utc)

        if current.origin == "member_request":
            raise AssistantProxyHTTPError(
                403,
                "member_request_read_only",
                "Member approval requests are read-only and cannot be edited directly",
            )
        if current.status == "executing":
            raise AssistantProxyHTTPError(
                409,
                "proposal_executing",
                "This proposal is currently being applied",
            )
        if current.status == "expired":
            raise AssistantProxyHTTPError(
                409,
                "proposal_expired",
                "This proposal has expired",
            )
        if current.status != "pending_approval":
            raise AssistantProxyHTTPError(
                409,
                "proposal_already_decided",
                "This proposal can no longer be edited",
            )
        expires_utc = (
            current.expires_at
            if current.expires_at.tzinfo is not None
            else current.expires_at.replace(tzinfo=timezone.utc)
        )
        if expires_utc <= now_utc:
            raise AssistantProxyHTTPError(
                409,
                "proposal_expired",
                "This proposal has expired",
            )
        if current.revision != request.expected_revision:
            raise AssistantProxyHTTPError(
                409,
                "proposal_stale_revision",
                "Proposal has been updated; refresh and try again",
            )

        async def _return_overlaid_current() -> ProposalDetailOut:
            org_name = current.org_name or await self._get_org_name(current.org_id)
            base = current if current.org_name == org_name else current.model_copy(
                update={"org_name": org_name}
            )
            return await self._overlay_revocation_on_proposal(
                caller=caller, proposal=base
            )

        # Step 2: Resolve candidate actions & preferred_variant hint (Reset vs Edit)
        candidate_raw_actions: list[dict[str, Any]]
        candidate_preferred_hint: ProposalVariant
        explicit_preferred: Optional[ProposalVariant]

        if request.reset_to_ai_baseline:
            baseline_rev = (
                current.edit_meta.ai_baseline_revision
                if current.edit_meta is not None
                else current.revision
            )
            if baseline_rev == current.revision:
                return await _return_overlaid_current()

            try:
                base_res = await self._ai.get_proposal(
                    proposal_id=str(proposal_uuid),
                    actor_id=caller.id,
                    revision=baseline_rev,
                )
            except AIEngineUnavailableError:
                raise AssistantProxyHTTPError(
                    503, "assistant_unavailable", "Assistant is temporarily unavailable"
                ) from None
            if base_res.status_code != 200:
                code, msg = _parse_ai_error(base_res, "assistant_unavailable")
                raise AssistantProxyHTTPError(503, code, msg)
            baseline = _decode_ai_proposal(base_res)
            candidate_raw_actions = deepcopy(baseline.actions)
            candidate_preferred_hint = baseline.preferred_variant
            explicit_preferred = None
        else:
            assert request.actions is not None
            _check_action_type_lock(current.actions, request.actions)
            candidate_raw_actions = deepcopy(request.actions)
            candidate_preferred_hint = current.preferred_variant
            explicit_preferred = request.preferred_variant

        # Step 3a: Readonly DB TX for anchor refresh, schema validation, and Phase A validation
        async with self._open_session() as session:
            await session.exec(sa.text("SET TRANSACTION READ ONLY"))
            try:
                actor_row = await session.get(User, caller.id)
                if actor_row is None or not actor_row.is_active:
                    raise AssistantProxyHTTPError(
                        403, "permission_denied", "Organizer access is no longer active"
                    )

                await _refresh_relative_triggers_in_readonly_tx(
                    session,
                    org_id=current.org_id,
                    current_actions=current.actions,
                    candidate_actions=candidate_raw_actions,
                    is_reset=request.reset_to_ai_baseline,
                )

                try:
                    validate_req = ValidateProposalInput(
                        org_id=current.org_id,
                        actions=candidate_raw_actions,  # type: ignore[arg-type]
                    )
                except PydanticValidationError as exc:
                    err_items = _format_pydantic_validation_errors(exc)
                    first_msg = (
                        err_items[0]["message"]
                        if err_items
                        else "Invalid draft actions"
                    )
                    raise AssistantProxyHTTPError(
                        422,
                        "validation_failed",
                        first_msg,
                        extra={"errors": err_items},
                    ) from None

                try:
                    phase_a = await validate_proposal_phase_a_in_readonly_tx(
                        session,
                        actor=actor_row,
                        request=validate_req,
                        now_utc=now_utc,
                    )
                except AuthorizationError as exc:
                    raise AssistantProxyHTTPError(
                        403, "permission_denied", str(exc)
                    ) from None

                if session.new or session.dirty or session.deleted:
                    raise RuntimeError(
                        "validate_proposal_phase_a_in_readonly_tx mutated session state"
                    )
            finally:
                await session.rollback()

        # Step 3b: Phase B external checks outside any DB TX
        try:
            validation = await run_validate_proposal_phase_b(
                phase_a=phase_a,
                engine_client=self._engine,
                ai_client=self._ai,
                viewer_user_id=caller.id,
            )
        except ServiceUnavailableError as exc:
            code = (exc.details or {}).get("code", "assistant_unavailable")
            raise AssistantProxyHTTPError(503, str(code), str(exc)) from None

        if not validation.valid or validation.errors:
            errors_payload: list[dict[str, Any]] = []
            extra_payload: dict[str, Any] = {}
            for item in validation.errors:
                field_path = (
                    f"actions[{item.action_index}].{item.field}"
                    if item.field
                    else f"actions[{item.action_index}]"
                )
                entry: dict[str, Any] = {
                    "action_index": item.action_index,
                    "field": item.field,
                    "field_path": field_path,
                    "code": item.code,
                    "message": item.message,
                }
                if item.code in ("stale_activity", "stale_facts") and (
                    0 <= item.action_index < len(validate_req.actions)
                ):
                    act_id = _extract_activity_id_for_action(
                        validate_req.actions[item.action_index]
                    )
                    if act_id is not None:
                        entry["activity_id"] = act_id
                        fresh_ver = validation.expected_versions.get(str(act_id))
                        fresh_facts = validation.expected_facts_versions.get(str(act_id))
                        if fresh_ver is not None:
                            entry["current_version"] = fresh_ver
                            extra_payload.setdefault("current_version", fresh_ver)
                        if fresh_facts is not None:
                            entry["current_facts_version"] = fresh_facts
                            extra_payload.setdefault("current_facts_version", fresh_facts)
                errors_payload.append(entry)

            extra_payload["errors"] = errors_payload
            first_msg = (
                validation.errors[0].message
                if validation.errors
                else "Draft validation failed"
            )
            raise AssistantProxyHTTPError(
                422,
                "validation_failed",
                first_msg,
                extra=extra_payload,
            )

        canonical_actions = [serialize_v2_action(a) for a in validate_req.actions]
        allowed_variants = list(validation.allowed_variants)
        if not allowed_variants:
            raise AssistantProxyHTTPError(
                422,
                "validation_failed",
                "No allowed variants for this draft",
                extra={"errors": []},
            )

        if explicit_preferred is not None:
            if explicit_preferred not in allowed_variants:
                raise AssistantProxyHTTPError(
                    422,
                    "invalid_variant",
                    f"Variant '{explicit_preferred}' is not allowed for this proposal",
                    extra={
                        "allowed_variants": allowed_variants,
                        "errors": [
                            {
                                "action_index": 0,
                                "field": "preferred_variant",
                                "field_path": "preferred_variant",
                                "code": "invalid_variant",
                                "message": f"Variant '{explicit_preferred}' is not allowed for this proposal",
                            }
                        ],
                    },
                )
            resolved_preferred: ProposalVariant = explicit_preferred
        else:
            resolved_preferred = (
                candidate_preferred_hint
                if candidate_preferred_hint in allowed_variants
                else allowed_variants[0]
            )

        # No-op idempotency short-circuit
        try:
            current_canonical = [
                serialize_v2_action(a)
                for a in _V2_ACTIONS_ADAPTER.validate_python(current.actions)
            ]
        except PydanticValidationError:
            current_canonical = current.actions

        if (
            canonical_actions == current_canonical
            and resolved_preferred == current.preferred_variant
        ):
            return await _return_overlaid_current()

        # Step 4: Append pointerless rN+1 in AI Engine (ZERO DB TX open)
        try:
            patch_res = await self._ai.patch_proposal_draft(
                proposal_id=str(proposal_uuid),
                actor_id=caller.id,
                expected_revision=request.expected_revision,
                actions=canonical_actions,
                allowed_variants=list(allowed_variants),
                preferred_variant=resolved_preferred,
                publish_blockers=list(validation.publish_blockers),
                warnings=list(validation.warnings),
                expected_versions=dict(validation.expected_versions),
                hydrated_entities=validation.hydrated_entities.model_dump(mode="json"),
                reset_to_ai_baseline=request.reset_to_ai_baseline,
            )
        except AIEngineUnavailableError:
            raise AssistantProxyHTTPError(
                503, "assistant_unavailable", "Assistant is temporarily unavailable"
            ) from None

        if patch_res.status_code == 404:
            raise AssistantProxyHTTPError(
                404, "proposal_not_found", "Proposal not found"
            )
        if patch_res.status_code == 403:
            code, msg = _parse_ai_error(patch_res, "member_request_read_only")
            raise AssistantProxyHTTPError(403, code, msg)
        if patch_res.status_code == 409:
            code, msg = _parse_ai_error(patch_res, "proposal_stale_revision")
            if code == "proposal_superseded":
                code = "proposal_stale_revision"
            raise AssistantProxyHTTPError(409, code, msg)
        if patch_res.status_code == 422:
            code, msg = _parse_ai_error(patch_res, "validation_failed")
            raise AssistantProxyHTTPError(422, code, msg)
        if patch_res.status_code != 200:
            code, msg = _parse_ai_error(patch_res, "assistant_unavailable")
            raise AssistantProxyHTTPError(503, code, msg)

        # Step 5: Overlay live auth & org metadata
        return await self._parse_ai_proposal(patch_res, caller=caller)

    # ------------------------------------------------------------------
    # Post-Commit Side Effects (ZERO DB tx open across Redis / Messaging / AI)
    # ------------------------------------------------------------------

    async def _run_post_commit_effects(
        self,
        *,
        caller: User,
        outcome: ProposalExecutionOutcome,
    ) -> None:
        if outcome.idempotent_replay or (
            not outcome.post_commit_effects and outcome.post_commit_notice is None
        ):
            return

        from app.services.scheduled_action_service import (
            ensure_activity_group_created,
            run_live_updated_post_effects,
            run_publish_non_group_effects,
        )

        group_conversation_id: Optional[str] = None
        created_groups_by_activity_id: dict[int, Any] = {}

        for effect in outcome.post_commit_effects:
            if effect.kind == "published":
                await run_publish_non_group_effects(
                    effect,
                    redis_client=self._redis,
                    session_maker=self._session_maker(),
                    ai_client=self._ai,
                )

                if effect.create_group and settings.MESSAGING_ENABLED:
                    grp_outcome = await ensure_activity_group_created(
                        caller,
                        effect,
                        engine_client=self._engine,
                        session_maker=self._session_maker(),
                        ai_client=self._ai,
                    )
                    created_groups_by_activity_id[effect.activity_id] = grp_outcome
                    if grp_outcome.status == "created" and grp_outcome.conversation_id is not None:
                        if (
                            group_conversation_id is None
                            or effect.activity_id == outcome.execution_result.activity_id
                        ):
                            group_conversation_id = grp_outcome.conversation_id

            elif effect.kind == "live_updated":
                await run_live_updated_post_effects(
                    effect,
                    redis_client=self._redis,
                    session_maker=self._session_maker(),
                    ai_client=self._ai,
                )

        updates: dict[str, Any] = {}
        if group_conversation_id is not None:
            updates["group_conversation_id"] = group_conversation_id

        if outcome.post_commit_notice is not None:
            notice_act_id = outcome.post_commit_notice.activity_id
            notice_created_group = (
                created_groups_by_activity_id.get(notice_act_id)
                if notice_act_id is not None
                else None
            )
            try:
                (
                    delivered_groups,
                    failed_groups,
                    notice_kb_ids,
                    notice_summary,
                ) = await deliver_post_publish_notice_outside_tx(
                    caller=caller,
                    notice=outcome.post_commit_notice,
                    created_group=notice_created_group,
                    engine_client=self._engine,
                    ai_client=self._ai,
                )
            except Exception as exc:
                logger.exception(
                    "Unexpected post-commit launch notice failure: proposal_id=%s",
                    str(outcome.post_commit_notice.proposal_id),
                )
                delivered_groups = []
                failed_groups = [
                    GroupDeliveryErrorOut(
                        group_id=grp.group_id,
                        conversation_id=grp.conversation_id,
                        name=grp.name,
                        error_code="notice_delivery_error",
                        error=f"Unexpected launch notice error ({type(exc).__name__}).",
                    )
                    for grp in outcome.post_commit_notice.target_groups
                ]
                if not failed_groups:
                    failed_groups.append(
                        GroupDeliveryErrorOut(
                            group_id="",
                            conversation_id="",
                            name=outcome.post_commit_notice.activity_title,
                            error_code="notice_delivery_error",
                            error=f"Unexpected launch notice error ({type(exc).__name__}).",
                        )
                    )
                notice_kb_ids = []
                notice_summary = "Launch notice delivery failed due to an unexpected error."
            updates["delivered_groups"] = delivered_groups
            updates["failed_groups"] = failed_groups
            if notice_kb_ids:
                merged_kb = list(outcome.execution_result.knowledge_item_ids)
                for kid in notice_kb_ids:
                    if kid not in merged_kb:
                        merged_kb.append(kid)
                updates["knowledge_item_ids"] = merged_kb
            if notice_summary:
                updates["summary"] = f"{outcome.execution_result.summary} {notice_summary}".strip()

        if updates:
            outcome.execution_result = outcome.execution_result.model_copy(update=updates)
            async with self._open_session() as session:
                row = (
                    await session.exec(
                        select(AIApprovalReceipt)
                        .where(AIApprovalReceipt.id == outcome.receipt.id)
                        .with_for_update()
                    )
                ).first()
                if row is not None:
                    row.execution_result = outcome.execution_result.model_dump(mode="json")
                    session.add(row)
                    await session.commit()
                    await session.refresh(row)
                    outcome.receipt = row

    # ------------------------------------------------------------------
    # 6.3 POST /api/messaging/assistant/proposals/{proposal_id}/decisions
    # ------------------------------------------------------------------

    async def decide_proposal(
        self,
        *,
        caller: User,
        proposal_id: str,
        request: ProposalDecisionRequest,
    ) -> ProposalDetailOut:
        """Execute 3-step protocol: AI begin-decision -> single Core TX -> AI finalize-decision."""
        if self._ai is None:
            raise AssistantProxyHTTPError(
                503, "assistant_unavailable", "Personal Assistant is disabled"
            )
        try:
            proposal_uuid = uuid.UUID(proposal_id)
        except (ValueError, TypeError):
            raise AssistantProxyHTTPError(
                404, "proposal_not_found", "Proposal not found"
            ) from None

        # Step 0: short read-only DB check (closed BEFORE any outbound HTTP!)
        async with self._open_session() as session:
            if not await PermissionService.can(
                session, caller, POWER_PERSONAL_ASSISTANT_USE
            ):
                raise AssistantProxyHTTPError(
                    403, "permission_denied", "Organizer access is no longer active"
                )
            existing_receipt = (
                await session.exec(
                    select(AIApprovalReceipt).where(
                        AIApprovalReceipt.proposal_id == proposal_uuid,
                        AIApprovalReceipt.revision == request.revision,
                        AIApprovalReceipt.user_id == caller.id,
                    )
                )
            ).first()

        if existing_receipt is not None:
            return await self._handle_existing_receipt(
                caller=caller,
                proposal_uuid=proposal_uuid,
                request=request,
                existing_receipt=existing_receipt,
            )

        # Step 1: Core -> AI `POST /v1/proposals/{id}/begin-decision` (ZERO DB tx open!)
        try:
            begin_res = await self._ai.begin_proposal_decision(
                proposal_id=str(proposal_uuid),
                actor_id=caller.id,
                revision=request.revision,
                decision=request.decision,
                variant=request.variant,
            )
        except AIEngineUnavailableError:
            raise AssistantProxyHTTPError(
                503,
                "assistant_unavailable",
                "Assistant is temporarily unavailable; please try again",
            ) from None

        if begin_res.status_code == 404:
            raise AssistantProxyHTTPError(
                404, "proposal_not_found", "Proposal not found"
            )
        if begin_res.status_code == 409:
            err_code, err_msg = _parse_ai_error(begin_res, "proposal_already_decided")
            # Re-check local receipt in case a concurrent double-tap just committed
            # or a previous Step 3 finalize blipped leaving AI Engine in `executing`!
            if err_code in ("proposal_already_decided", "proposal_executing"):
                async with self._open_session() as session:
                    raced = (
                        await session.exec(
                            select(AIApprovalReceipt).where(
                                AIApprovalReceipt.proposal_id == proposal_uuid,
                                AIApprovalReceipt.revision == request.revision,
                                AIApprovalReceipt.user_id == caller.id,
                            )
                        )
                    ).first()
                if raced is not None:
                    return await self._handle_existing_receipt(
                        caller=caller,
                        proposal_uuid=proposal_uuid,
                        request=request,
                        existing_receipt=raced,
                    )
            current_prop = await self._best_effort_get_proposal_dict(
                caller=caller, proposal_id=str(proposal_uuid)
            )
            extra = {"current_proposal": current_prop} if current_prop is not None else None
            raise AssistantProxyHTTPError(409, err_code, err_msg, extra=extra)
        if begin_res.status_code == 422:
            err_code, err_msg = _parse_ai_error(begin_res, "validation_failed")
            raise AssistantProxyHTTPError(422, err_code, err_msg)
        if begin_res.status_code != 200:
            raise AssistantProxyHTTPError(
                503, "assistant_unavailable", "Assistant is temporarily unavailable"
            )

        try:
            begin_data = AIBeginDecisionOut.model_validate(
                json.loads(begin_res.body.decode("utf-8"))
            )
        except Exception as exc:
            logger.warning("Invalid AI begin-decision payload: error=%s", type(exc).__name__)
            raise AssistantProxyHTTPError(
                503, "assistant_unavailable", "Assistant returned an invalid decision payload"
            ) from None

        if (
            begin_data.owner_user_id != caller.id
            or begin_data.revision != request.revision
            or begin_data.decision != request.decision
            or begin_data.variant != request.variant
        ):
            raise AssistantProxyHTTPError(
                409,
                "proposal_state_mismatch",
                "Proposal decision payload did not match requested revision or variant",
            )

        # Branch A: Cancel (AI Engine already transitioned status -> 'cancelled' in Step 1)
        if request.decision == "cancel":
            cancel_hash = (
                begin_data.content_hash.lower()
                if begin_data.content_hash and _HEX64_RE.fullmatch(begin_data.content_hash.lower())
                else compute_proposal_content_hash(
                    proposal_id=proposal_uuid,
                    revision=request.revision,
                    org_id=begin_data.org_id,
                    variant="cancel",
                    actions=begin_data.actions,
                )
            )
            cancel_idem = build_receipt_idempotency_key(
                proposal_id=proposal_uuid,
                revision=request.revision,
                variant=None,
            )
            needs_cancel_sync = begin_data.origin == "member_request"
            async with self._open_session() as session:
                db_now = (
                    await session.execute(sa.select(sa.func.statement_timestamp()))
                ).scalar_one()
                await session.execute(
                    pg_insert(AIApprovalReceipt)
                    .values(
                        id=uuid.uuid4(),
                        proposal_id=proposal_uuid,
                        revision=request.revision,
                        user_id=caller.id,
                        org_id=begin_data.org_id,
                        decision="cancel",
                        variant=None,
                        content_hash=cancel_hash,
                        idempotency_key=cancel_idem,
                        execution_status="cancelled",
                        execution_result=None,
                        error_code=None,
                        error_message=None,
                        # For `member_request`, leave unsynced until Step 3 finalize-decision
                        # succeeds so the unsynced sweep guarantees requester decline notice!
                        ai_synced_at=None if needs_cancel_sync else db_now,
                        decided_at=db_now,
                    )
                    .on_conflict_do_nothing()
                )
                await session.commit()
                cancel_receipt = (
                    await session.exec(
                        select(AIApprovalReceipt).where(
                            AIApprovalReceipt.proposal_id == proposal_uuid,
                            AIApprovalReceipt.revision == request.revision,
                            AIApprovalReceipt.user_id == caller.id,
                        )
                    )
                ).first()

            assert cancel_receipt is not None
            if cancel_receipt.decision != "cancel":
                return await self._handle_existing_receipt(
                    caller=caller,
                    proposal_uuid=proposal_uuid,
                    request=request,
                    existing_receipt=cancel_receipt,
                    begin_data=begin_data,
                )
            if needs_cancel_sync:
                try:
                    fin_res = await self._ai.finalize_proposal_decision(
                        proposal_id=str(proposal_uuid),
                        actor_id=caller.id,
                        payload=_receipt_to_finalize_payload(cancel_receipt),
                    )
                    if fin_res.status_code == 200:
                        await self._mark_receipt_synced(cancel_receipt.id)
                        return await self._parse_ai_proposal(
                            fin_res, receipt=cancel_receipt
                        )
                    logger.warning(
                        "AI Engine cancel finalize-decision returned non-200 for member_request (leaving unsynced for sweep): proposal_id=%s status=%s",
                        str(proposal_uuid),
                        fin_res.status_code,
                    )
                except (AIEngineUnavailableError, AssistantProxyHTTPError):
                    logger.warning(
                        "AI Engine unavailable on cancel finalize-decision for member_request (leaving unsynced for sweep): proposal_id=%s",
                        str(proposal_uuid),
                    )
            try:
                return await self.get_proposal(
                    caller=caller, proposal_id=str(proposal_uuid), revision=request.revision
                )
            except AssistantProxyHTTPError:
                org_name = await self._get_org_name(begin_data.org_id)
                return _fallback_proposal_from_receipt(
                    begin_data=begin_data,
                    receipt=cancel_receipt,
                    org_name=org_name,
                )

        # Branch B: Approve — Step 2 (single Core DB TX OR two-phase external execution)
        assert request.variant is not None and begin_data.content_hash is not None
        is_external = any(
            isinstance(a, dict) and a.get("type") in EXTERNAL_EXECUTION_ACTION_TYPES
            for a in begin_data.actions
        )
        try:
            if is_external:
                outcome = await execute_external_proposal(
                    session_maker=self._session_maker(),
                    engine_client=self._engine,
                    ai_client=self._ai,
                    ensure_personal_dm_for_user=lambda target_u: self._ensure_personal_dm_for_user(
                        target_user=target_u
                    ),
                    caller=caller,
                    proposal_id=proposal_uuid,
                    revision=request.revision,
                    org_id=begin_data.org_id,
                    variant=request.variant,
                    expected_content_hash=begin_data.content_hash,
                    raw_actions=begin_data.actions,
                    overrides=request.overrides,
                )
            else:
                outcome = await execute_approved_proposal(
                    session_maker=self._session_maker(),
                    caller=caller,
                    proposal_id=proposal_uuid,
                    revision=request.revision,
                    org_id=begin_data.org_id,
                    variant=request.variant,
                    expected_content_hash=begin_data.content_hash,
                    raw_actions=begin_data.actions,
                    expected_versions_map=begin_data.expected_versions,
                    requested_by_user_id=begin_data.requested_by_user_id,
                    engine_client=self._engine,
                    ai_client=self._ai,
                    overrides=request.overrides,
                )
        except ProposalExecutionError as exc:
            # Step 3 (failure): notify AI Engine (ZERO DB tx open!)
            finalize_payload: dict[str, Any]
            if exc.receipt is not None:
                finalize_payload = _receipt_to_finalize_payload(exc.receipt)
            else:
                should_revert = exc.code in (
                    "permission_denied",
                    "not_group_leader",
                    "not_group_member",
                    "transient_upstream_unavailable",
                    "invalid_override",
                )
                finalize_payload = {
                    "revision": request.revision,
                    "decision": "approve",
                    "variant": request.variant,
                    "receipt_id": str(uuid.uuid4()),
                    "content_hash": begin_data.content_hash,
                    "execution_status": "failed",
                    "execution_result": None,
                    "error": {"code": exc.code, "message": exc.message},
                    "revert_to_pending": should_revert,
                }
            current_prop: Optional[dict[str, Any]] = None
            try:
                fin_res = await self._ai.finalize_proposal_decision(
                    proposal_id=str(proposal_uuid),
                    actor_id=caller.id,
                    payload=finalize_payload,
                )
                if fin_res.status_code == 200:
                    if exc.receipt is not None:
                        await self._mark_receipt_synced(exc.receipt.id)
                    parsed = await self._parse_ai_proposal(
                        fin_res, receipt=exc.receipt, caller=caller
                    )
                    current_prop = parsed.model_dump(mode="json")
            except (AIEngineUnavailableError, AssistantProxyHTTPError):
                logger.warning(
                    "AI Engine finalize-decision unusable during failure sync: proposal_id=%s code=%s",
                    str(proposal_uuid),
                    exc.code,
                )
                if exc.receipt is not None:
                    org_name = await self._get_org_name(begin_data.org_id)
                    current_prop = _fallback_proposal_from_receipt(
                        begin_data=begin_data,
                        receipt=exc.receipt,
                        org_name=org_name,
                    ).model_dump(mode="json")

            extra = {"current_proposal": current_prop} if current_prop is not None else None
            raise AssistantProxyHTTPError(
                exc.status_code, exc.code, exc.message, extra=extra
            ) from None
        except Exception as exc:
            # Transient pre-commit failure: revert AI Engine executing -> pending_approval
            logger.exception(
                "Transient error during Core proposal execution: proposal_id=%s",
                str(proposal_uuid),
            )
            try:
                await self._ai.finalize_proposal_decision(
                    proposal_id=str(proposal_uuid),
                    actor_id=caller.id,
                    payload={
                        "revision": request.revision,
                        "decision": "approve",
                        "variant": request.variant,
                        "receipt_id": str(uuid.uuid4()),
                        "content_hash": begin_data.content_hash,
                        "execution_status": "failed",
                        "execution_result": None,
                        "error": {
                            "code": "transient_error",
                            "message": f"Temporary error ({type(exc).__name__}); please retry.",
                        },
                        "revert_to_pending": True,
                    },
                )
            except AIEngineError:
                logger.warning(
                    "Failed to revert proposal to pending_approval after transient error: proposal_id=%s",
                    str(proposal_uuid),
                )
            raise AssistantProxyHTTPError(
                503,
                "assistant_unavailable",
                "Temporary error applying changes; please retry",
            ) from None

        # Step 2.5: Post-commit Redis/APScheduler/Messaging/notify side effects (ZERO DB tx open!)
        await self._run_post_commit_effects(caller=caller, outcome=outcome)

        # Step 3: Core -> AI `POST /v1/proposals/{id}/finalize-decision` (ZERO DB tx open!)
        # If AI Engine blips here, Core ALREADY committed the authoritative receipt + writes,
        # so we leave `ai_synced_at = NULL` for the sweep and still return 200 to H5!
        try:
            fin_res = await self._ai.finalize_proposal_decision(
                proposal_id=str(proposal_uuid),
                actor_id=caller.id,
                payload=_receipt_to_finalize_payload(outcome.receipt),
            )
            if fin_res.status_code == 200:
                await self._mark_receipt_synced(outcome.receipt.id)
                return await self._parse_ai_proposal(fin_res, receipt=outcome.receipt)
            logger.warning(
                "AI Engine finalize-decision returned non-200 (leaving receipt unsynced for sweep): proposal_id=%s status=%s",
                str(proposal_uuid),
                fin_res.status_code,
            )
        except AIEngineUnavailableError:
            logger.warning(
                "AI Engine unavailable on finalize-decision (leaving receipt unsynced for sweep): proposal_id=%s",
                str(proposal_uuid),
            )
        except AssistantProxyHTTPError:
            logger.warning(
                "AI Engine finalize-decision returned invalid payload; falling back to receipt: proposal_id=%s",
                str(proposal_uuid),
            )

        org_name = await self._get_org_name(begin_data.org_id)
        return _fallback_proposal_from_receipt(
            begin_data=begin_data,
            receipt=outcome.receipt,
            org_name=org_name,
        )

    async def _handle_existing_receipt(
        self,
        *,
        caller: User,
        proposal_uuid: uuid.UUID,
        request: ProposalDecisionRequest,
        existing_receipt: AIApprovalReceipt,
        begin_data: Optional[AIBeginDecisionOut] = None,
    ) -> ProposalDetailOut:
        """Handle idempotent replay or conflicting decision against an already-committed receipt."""
        if (
            existing_receipt.decision == request.decision
            and existing_receipt.variant == request.variant
        ):
            if existing_receipt.execution_status in ("succeeded", "cancelled"):
                if existing_receipt.decision == "approve" and not decision_overrides_match(
                    existing_receipt.execution_result, request.overrides
                ):
                    current_prop = await self._best_effort_get_proposal_dict(
                        caller=caller, proposal_id=str(proposal_uuid)
                    )
                    extra = (
                        {"current_proposal": current_prop}
                        if current_prop is not None
                        else None
                    )
                    raise AssistantProxyHTTPError(
                        409,
                        "proposal_already_decided",
                        "This proposal revision was already decided with different overrides",
                        extra=extra,
                    )
                # Opportunistically reconcile unsynced receipt if AI Engine missed finalize earlier.
                if existing_receipt.ai_synced_at is None and self._ai is not None:
                    try:
                        fin_res = await self._ai.finalize_proposal_decision(
                            proposal_id=str(proposal_uuid),
                            actor_id=caller.id,
                            payload=_receipt_to_finalize_payload(existing_receipt),
                        )
                        if fin_res.status_code == 200:
                            await self._mark_receipt_synced(existing_receipt.id)
                            return await self._parse_ai_proposal(
                                fin_res, receipt=existing_receipt
                            )
                    except (AIEngineUnavailableError, AssistantProxyHTTPError):
                        pass
                try:
                    return await self.get_proposal(
                        caller=caller,
                        proposal_id=str(proposal_uuid),
                        revision=request.revision,
                    )
                except AssistantProxyHTTPError:
                    org_name = await self._get_org_name(existing_receipt.org_id)
                    return _fallback_proposal_from_receipt(
                        begin_data=begin_data,
                        receipt=existing_receipt,
                        org_name=org_name,
                    )

            err_code = existing_receipt.error_code or "validation_failed"
            err_msg = existing_receipt.error_message or "Proposal execution previously failed"
            status_code = proposal_error_status_code(err_code)
            current_prop = await self._best_effort_get_proposal_dict(
                caller=caller, proposal_id=str(proposal_uuid)
            )
            extra = {"current_proposal": current_prop} if current_prop is not None else None
            raise AssistantProxyHTTPError(status_code, err_code, err_msg, extra=extra)

        current_prop = await self._best_effort_get_proposal_dict(
            caller=caller, proposal_id=str(proposal_uuid)
        )
        extra = {"current_proposal": current_prop} if current_prop is not None else None
        raise AssistantProxyHTTPError(
            409,
            "proposal_already_decided",
            "This proposal revision has already been decided",
            extra=extra,
        )


# ------------------------------------------------------------------
# APScheduler Sweep: Reconcile Unsynced `ai_approval_receipts`
# ------------------------------------------------------------------


async def sweep_unsynced_proposal_receipts(
    *,
    ai_client: Optional[AIEngineClient] = None,
    session_maker: Optional[Callable[[], AsyncSession]] = None,
    batch_size: int = 20,
    min_age_seconds: int = 15,
    max_skipped: int = 500,
) -> dict[str, int]:
    """Periodically reconcile committed `ai_approval_receipts` where `ai_synced_at IS NULL`.

    Invariants:
        - Holds zero DB transactions across AI Engine HTTP calls.
        - Circuit-breaks immediately when AI Engine is unavailable.
        - Enforces a minimum age grace window (`min_age_seconds`) so the sweep never races
          with an in-flight `decide_proposal` request running Step 2.5 `create_group` / Step 3.
        - Uses keyset pagination on `(decided_at, id)` past permanently skipped (`404`/`409`/`422`)
          rows so poison receipts cannot cause head-of-line starvation of newer receipts.
    """
    counts = {
        "synced": 0,
        "skipped_not_found": 0,
        "skipped_conflict": 0,
        "aborted_unavailable": 0,
    }
    client = ai_client if ai_client is not None else get_optional_ai_client()
    if client is None:
        return counts

    maker = session_maker or core_database.async_session_maker
    last_cursor: Optional[tuple[Any, uuid.UUID]] = None

    while counts["synced"] < batch_size and (
        counts["skipped_not_found"] + counts["skipped_conflict"]
    ) < max_skipped:
        # Phase 1: short read-only page fetch closed BEFORE any HTTP calls.
        async with maker() as session:
            db_now = (
                await session.execute(sa.select(sa.func.statement_timestamp()))
            ).scalar_one()
            stmt = select(AIApprovalReceipt).where(AIApprovalReceipt.ai_synced_at.is_(None))
            if min_age_seconds > 0:
                cutoff = db_now - timedelta(seconds=min_age_seconds)
                stmt = stmt.where(AIApprovalReceipt.decided_at <= cutoff)
            if last_cursor is not None:
                last_decided_at, last_id = last_cursor
                stmt = stmt.where(
                    sa.tuple_(AIApprovalReceipt.decided_at, AIApprovalReceipt.id)
                    > sa.tuple_(last_decided_at, last_id)
                )
            rows = list(
                (
                    await session.exec(
                        stmt.order_by(
                            AIApprovalReceipt.decided_at.asc(),
                            AIApprovalReceipt.id.asc(),
                        ).limit(batch_size)
                    )
                ).all()
            )
            snapshots = [
                (
                    r.id,
                    r.decided_at,
                    str(r.proposal_id),
                    r.user_id,
                    _receipt_to_finalize_payload(r),
                )
                for r in rows
            ]

        if not snapshots:
            break

        # Phase 2 & 3: push each receipt to AI Engine outside any DB TX, then mark synced.
        aborted = False
        for receipt_id, decided_at, prop_id_str, user_id, payload in snapshots:
            last_cursor = (decided_at, receipt_id)
            try:
                res = await client.finalize_proposal_decision(
                    proposal_id=prop_id_str,
                    actor_id=user_id,
                    payload=payload,
                )
            except AIEngineUnavailableError:
                counts["aborted_unavailable"] += 1
                logger.warning(
                    "Aborting unsynced proposal receipt sweep (AI Engine unavailable): receipt_id=%s",
                    str(receipt_id),
                )
                aborted = True
                break

            if res.status_code == 200:
                async with maker() as session:
                    row = (
                        await session.exec(
                            select(AIApprovalReceipt)
                            .where(AIApprovalReceipt.id == receipt_id)
                            .with_for_update()
                        )
                    ).first()
                    if row is not None and row.ai_synced_at is None:
                        row.ai_synced_at = (
                            await session.execute(sa.select(sa.func.statement_timestamp()))
                        ).scalar_one()
                        session.add(row)
                        await session.commit()
                        counts["synced"] += 1
                    else:
                        await session.rollback()
                if counts["synced"] >= batch_size:
                    break
            elif res.status_code == 404:
                counts["skipped_not_found"] += 1
                logger.warning(
                    "Skipping unsynced receipt whose proposal no longer exists in AI Engine: receipt_id=%s proposal_id=%s",
                    str(receipt_id),
                    prop_id_str,
                )
            else:
                counts["skipped_conflict"] += 1
                logger.warning(
                    "Skipping conflicted unsynced proposal receipt: receipt_id=%s proposal_id=%s status=%s",
                    str(receipt_id),
                    prop_id_str,
                    res.status_code,
                )

        if aborted:
            break

    return counts
