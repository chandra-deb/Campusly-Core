"""Core V3 Slice 1 Composable Scheduler Engine, Reconciliation Hooks, H5 REST Service & Sweeps.

Conforms strictly to `campusly-ai-engine/docs/contracts/core-scheduler-v3.md`:
    - Global deadlock-free lock order on every multi-table TX:
        1. `activities` (`id ASC FOR UPDATE`)
        2. `scheduled_actions` (`chain_depth ASC, id ASC FOR UPDATE`)
    - Zero DB transactions held open across Messaging Engine or AI Engine HTTP calls.
    - Immutable approved `action_payload` outside audited `PATCH` / `reschedule` / `resume`
      (verified via `expected_edit_rev` + `payload_sha256` + append-only `scheduled_action_events`).
    - 1-row `FOR UPDATE SKIP LOCKED` due & expired-lease claim with 90s fencing leases.
    - Atomic TX2 finalize for non-publish Core-DB actions; crash-safe `db_committed` TX2/TX3
      + single post-TX3 non-group effects for `publish_activity(create_group=True)`.
    - Poison-safe DM notification outbox sweep (`force_resync=True` 404 recovery) & FK/outbox-safe
      retention sweep, guarded by non-blocking PostgreSQL advisory locks for multi-worker Gunicorn.
"""
from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hmac
import json
import logging
from types import SimpleNamespace
from typing import Any, Literal, Optional
import uuid

from pydantic import TypeAdapter
import redis.asyncio as redis
import sqlalchemy as sa
from sqlalchemy.orm import selectinload
from sqlmodel import func, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.ai.client import AIEngineClient, AIEngineUnavailableError
from app.ai.runtime import get_optional_ai_client
from app.core import database as core_database
from app.core.config import settings
from app.exceptions import (
    AuthorizationError,
    ConflictError,
    NotFoundError,
    ServiceUnavailableError,
    ValidationError,
)
from app.messaging.engine_client import (
    EngineError,
    EngineHTTPStatusError,
    MessagingEngineClient,
)
from app.messaging.runtime import get_engine_client
from app.models.activity import Activity
from app.models.activity_session import ActivitySession
from app.models.attendance_window import AttendanceWindow
from app.models.enums import ActivityStatus, SessionStatus
from app.models.messaging import MessagingGroup
from app.models.organization import Organization
from app.models.scheduled_action import ScheduledAction, ScheduledActionEvent
from app.models.user import User
from app.schemas.ai_tools_v2 import (
    VERSIONED_SCHEDULE_ACTION_TYPES,
    AddGroupKnowledgeAction,
    AfterScheduleTrigger,
    AtTimeTrigger,
    EditableScheduleTrigger,
    GroupDeliveryErrorOut,
    GroupDeliveryItemOut,
    PatchScheduledActionRequest,
    ProposalExecutionResultOut,
    PublishActivityAction,
    RelativeToEventTrigger,
    RemoveGroupKnowledgeAction,
    ResumeScheduledActionRequest,
    SchedulableAction,
    SchedulablePostGroupNoticeAction,
    ScheduleActionAction,
    ScheduledActionDetailOut,
    ScheduledActionEventOut,
    ScheduledActionsListOut,
    ScheduledActionSummaryOut,
    ScheduleTrigger,
    UpdateGroupKnowledgeAction,
    compute_activity_facts_version,
    compute_activity_version,
    compute_scheduled_payload_hash,
    format_campus_local_label,
    format_notice_wire_text,
)
from app.services.activity_service import ActivityService
from app.services.activity_cluster_service import (
    get_eligible_sessions,
    lock_cluster_activities_root_first,
    reschedule_cluster_member_jobs,
    resolve_host_id,
    sync_cluster_redis_caches,
)
from app.services.ai_assistant_service import (
    AssistantProxyHTTPError,
    notify_activity_updated,
)
from app.services.messaging_service import MessagingService
from app.services.notification_service import notify_activity_published_background
from app.services.permission_service import (
    POWER_ACTIVITY_READ_INTERNAL,
    POWER_GROUP_ASSISTANT_MANAGE,
    POWER_GROUP_NOTICE_SEND,
    POWER_PERSONAL_ASSISTANT_USE,
    PermissionService,
)
from app.services.scheduler_service import (
    cancel_priority_finalization,
    schedule_attendance_reminder,
    schedule_block_consumption,
    schedule_priority_finalization,
    schedule_waitlist_expiration,
)
from app.utils.datetime_utils import ensure_timezone_aware

logger = logging.getLogger(__name__)

ACTIVE_SCHEDULE_STATUSES: tuple[str, ...] = (
    "waiting_parent",
    "pending",
    "running",
    "paused_stale",
)
TERMINAL_SCHEDULE_STATUSES: tuple[str, ...] = ("succeeded", "failed", "cancelled")
ALL_SCHEDULE_STATUSES: frozenset[str] = frozenset(
    ACTIVE_SCHEDULE_STATUSES + TERMINAL_SCHEDULE_STATUSES
)
EXTERNAL_SCHEDULABLE_ACTION_TYPES: frozenset[str] = frozenset(
    {
        "post_group_notice",
        "add_group_knowledge",
        "update_group_knowledge",
        "remove_group_knowledge",
    }
)

ACTIVE_SCHEDULE_CAP = 25
MIN_SCHEDULE_LEAD_SECONDS = 60
MAX_SCHEDULE_HORIZON_DAYS = 365
RELATIVE_RESOLVE_TOLERANCE_SECONDS = 60
LEASE_DURATION_SECONDS = 90
SWEEP_MAX_PER_TICK = 20
NOTIFY_SWEEP_BATCH_SIZE = 50
MAX_DM_NOTIFY_ATTEMPTS = 10
_MAX_WIRE_TEXT_BYTES = 7600
_EXEC_BACKOFF_SECONDS: tuple[int, ...] = (15, 60, 300, 900)
_DM_NOTIFY_BACKOFF_SECONDS: tuple[int, ...] = (30, 120, 300, 900, 1800, 3600)
_NOTIFY_SWEEP_LOCK_KEY = 613842901
_RETENTION_SWEEP_LOCK_KEY = 613842902

_SCHEDULABLE_ACTION_ADAPTER: TypeAdapter[SchedulableAction] = TypeAdapter(SchedulableAction)


# ------------------------------------------------------------------
# Split Post-Commit Side Effect Helpers (Shared by Immediate & Scheduled)
# ------------------------------------------------------------------


@dataclass(frozen=True)
class GroupCreateOutcome:
    """Result of idempotent `ensure_activity_group_created` (`client_key=pa-act-{activity_id}`)."""

    status: Literal["created", "disabled", "transient_error", "permanent_error"]
    conversation_id: Optional[str] = None
    group_id: Optional[str] = None
    group_name: Optional[str] = None
    assistant_enabled: bool = False
    error: Optional[str] = None


async def run_live_updated_post_effects(
    effect: Any,
    *,
    redis_client: Optional[redis.Redis],
    session_maker: Callable[[], AsyncSession],
    ai_client: Optional[AIEngineClient],
) -> None:
    """Best-effort post-commit effects for live activity/session updates (ZERO DB tx across HTTP)."""
    if getattr(effect, "reschedule_priority", False) and effect.registration_close is not None:
        try:
            schedule_priority_finalization(effect.activity_id, effect.registration_close)
        except Exception as exc:
            logger.warning(
                "Non-blocking priority reschedule failed: activity_id=%s error=%s",
                effect.activity_id,
                type(exc).__name__,
            )
    elif getattr(effect, "cancel_priority", False):
        try:
            cancel_priority_finalization(effect.activity_id)
        except Exception as exc:
            logger.warning(
                "Non-blocking priority cancel failed: activity_id=%s error=%s",
                effect.activity_id,
                type(exc).__name__,
            )
    if (
        getattr(effect, "reschedule_block_consumption", False)
        and effect.registration_close is not None
    ):
        try:
            schedule_block_consumption(effect.activity_id, effect.registration_close)
        except Exception as exc:
            logger.warning(
                "Non-blocking block consumption reschedule failed: activity_id=%s error=%s",
                effect.activity_id,
                type(exc).__name__,
            )
    if redis_client is not None:
        try:
            async with session_maker() as session:
                act_obj = await session.get(Activity, effect.activity_id)
                if act_obj is not None:
                    await ActivityService.sync_live_activity_cache_after_update(
                        session=session,
                        redis_client=redis_client,
                        activity=act_obj,
                    )
                    host_id = resolve_host_id(act_obj)
                    await sync_cluster_redis_caches(session, redis_client, host_id)
                    await reschedule_cluster_member_jobs(session, host_id)
                else:
                    await redis_client.delete(
                        f"activity:{effect.activity_id}:details",
                        f"activity:{effect.activity_id}:warmed",
                    )
        except Exception as exc:
            logger.warning(
                "Non-blocking Redis cache sync failed: activity_id=%s error=%s",
                effect.activity_id,
                type(exc).__name__,
            )
    await notify_activity_updated(
        activity_id=effect.activity_id,
        reason=effect.reason,
        session_maker=session_maker,
        ai_client=ai_client,
    )


async def run_publish_non_group_effects(
    effect: Any,
    *,
    redis_client: Optional[redis.Redis],
    session_maker: Callable[[], AsyncSession],
    ai_client: Optional[AIEngineClient],
) -> None:
    """Best-effort post-publish effects (reminders, push, Redis warm, V1 recheck).

    Called ONCE after final `succeeded` commit (TX 2 when `create_group=False`, or TX 3 when
    `create_group=True`), so `create_group` retries never re-send the all-students push.
    """
    try:
        if effect.entry_mode != "WALK_IN":
            if effect.start_date is not None:
                schedule_attendance_reminder(effect.activity_id, effect.start_date)
            if effect.registration_close is not None:
                schedule_block_consumption(effect.activity_id, effect.registration_close)
            if getattr(effect, "registration_mode", "INDIVIDUAL") == "TEAM":
                from app.services.team_scheduler import schedule_team_activity

                await schedule_team_activity(effect.activity_id)
            else:
                if effect.start_date is not None:
                    schedule_waitlist_expiration(effect.activity_id, effect.start_date)
                if effect.is_priority_activity and effect.registration_close is not None:
                    schedule_priority_finalization(
                        effect.activity_id, effect.registration_close
                    )
        if getattr(effect, "notify_students", True):
            notify_activity_published_background(effect.activity_id, effect.title)
    except Exception as exc:
        logger.warning(
            "Non-blocking post-publish scheduling failed: activity_id=%s error=%s",
            effect.activity_id,
            type(exc).__name__,
        )

    if redis_client is not None:
        try:
            async with session_maker() as session:
                await ActivityService.warm_activity_cache(
                    session=session,
                    redis_client=redis_client,
                    activity_id=effect.activity_id,
                )
                act_obj = await session.get(Activity, effect.activity_id)
                if act_obj is not None:
                    await sync_cluster_redis_caches(
                        session, redis_client, resolve_host_id(act_obj)
                    )
        except Exception as exc:
            logger.warning(
                "Non-blocking post-publish Redis warm failed: activity_id=%s error=%s",
                effect.activity_id,
                type(exc).__name__,
            )

    await notify_activity_updated(
        activity_id=effect.activity_id,
        reason=effect.reason,
        session_maker=session_maker,
        ai_client=ai_client,
    )


async def ensure_activity_group_created(
    caller: User,
    effect: Any,
    *,
    engine_client: Optional[MessagingEngineClient],
    session_maker: Callable[[], AsyncSession],
    ai_client: Optional[AIEngineClient],
) -> GroupCreateOutcome:
    """Idempotently provision the activity group (`client_key=pa-act-{activity_id}`) outside DB TX."""
    if not settings.MESSAGING_ENABLED or engine_client is None:
        return GroupCreateOutcome(status="disabled")

    try:
        msg_svc = MessagingService(
            engine_client=engine_client,
            session_maker=session_maker,
            ai_client=ai_client,
        )
        grp_resp, _ = await msg_svc.create_group(
            caller=caller,
            name=(effect.title or f"Activity {effect.activity_id}")[:100],
            description=(effect.description or "")[:500],
            client_key=f"pa-act-{effect.activity_id}",
            org_id=effect.org_id,
            activity_ids=[effect.activity_id],
            enable_assistant=(ai_client is not None),
            assistant_mode="auto",
        )
        grp_id_str: Optional[str] = None
        try:
            conv_uuid = uuid.UUID(grp_resp.conversation_id)
            async with session_maker() as session:
                gid_row = (
                    await session.exec(
                        select(MessagingGroup.id).where(
                            MessagingGroup.conversation_id == conv_uuid
                        )
                    )
                ).first()
                if gid_row is not None:
                    grp_id_str = str(gid_row)
        except Exception:
            grp_id_str = None
        return GroupCreateOutcome(
            status="created",
            conversation_id=grp_resp.conversation_id,
            group_id=grp_id_str,
            group_name=grp_resp.name,
            assistant_enabled=bool(grp_resp.assistant_enabled),
        )
    except (ServiceUnavailableError, EngineError) as exc:
        if isinstance(exc, EngineHTTPStatusError) and 400 <= exc.status_code < 500:
            return GroupCreateOutcome(
                status="permanent_error",
                error=f"{exc.error_code or exc.status_code}",
            )
        logger.warning(
            "Transient activity group creation failure on publish: activity_id=%s error=%s",
            effect.activity_id,
            type(exc).__name__,
        )
        return GroupCreateOutcome(
            status="transient_error",
            error=str(exc)[:200],
        )
    except (AuthorizationError, ValidationError, NotFoundError, ConflictError) as exc:
        logger.warning(
            "Permanent activity group creation failure on publish: activity_id=%s error=%s",
            effect.activity_id,
            type(exc).__name__,
        )
        return GroupCreateOutcome(
            status="permanent_error",
            error=getattr(exc, "message", str(exc))[:200],
        )
    except Exception as exc:
        logger.warning(
            "Unexpected activity group creation failure on publish: activity_id=%s error=%s",
            effect.activity_id,
            type(exc).__name__,
        )
        return GroupCreateOutcome(
            status="transient_error",
            error=type(exc).__name__,
        )


def _serialize_published_effect(effect: Any) -> dict[str, Any]:
    return {
        "activity_id": int(effect.activity_id),
        "kind": str(effect.kind),
        "reason": str(effect.reason),
        "create_group": bool(effect.create_group),
        "title": str(effect.title or ""),
        "description": effect.description,
        "org_id": int(effect.org_id),
        "entry_mode": str(effect.entry_mode),
        "registration_mode": str(getattr(effect, "registration_mode", "INDIVIDUAL")),
        "notify_students": bool(getattr(effect, "notify_students", True)),
        "start_date": effect.start_date.isoformat() if effect.start_date is not None else None,
        "registration_close": (
            effect.registration_close.isoformat()
            if effect.registration_close is not None
            else None
        ),
        "is_priority_activity": bool(effect.is_priority_activity),
    }


def _deserialize_published_effect(data: Mapping[str, Any]) -> SimpleNamespace:
    def _parse_dt(val: Any) -> Optional[datetime]:
        if isinstance(val, str) and val.strip():
            return ensure_timezone_aware(datetime.fromisoformat(val))
        return None

    return SimpleNamespace(
        activity_id=int(data["activity_id"]),
        kind=str(data.get("kind") or "published"),
        reason=str(data.get("reason") or "activity_published"),
        create_group=bool(data.get("create_group", False)),
        title=str(data.get("title") or ""),
        description=data.get("description"),
        org_id=int(data.get("org_id") or 0),
        entry_mode=str(data.get("entry_mode") or "REGISTERED"),
        registration_mode=str(data.get("registration_mode") or "INDIVIDUAL"),
        notify_students=bool(data.get("notify_students", True)),
        start_date=_parse_dt(data.get("start_date")),
        registration_close=_parse_dt(data.get("registration_close")),
        is_priority_activity=bool(data.get("is_priority_activity", False)),
    )


# ------------------------------------------------------------------
# Trigger Resolution, Text Sanitization & Event Builders
# ------------------------------------------------------------------


def _clean_notification_text(raw: str, max_len: int, *, fallback: str = "Update") -> str:
    cleaned = "".join(
        ch for ch in (raw or "") if ch != "\x00" and not (0xD800 <= ord(ch) <= 0xDFFF)
    ).strip()
    if not cleaned:
        cleaned = fallback
    if len(cleaned) <= max_len:
        return cleaned
    return cleaned[: max(1, max_len - 1)].rstrip() + "…"


def _sanitize_suggestions(
    suggestions: Optional[Sequence[Mapping[str, str]]],
) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    if not suggestions:
        return out
    for item in suggestions[:4]:
        lbl = _clean_notification_text(str(item.get("label") or ""), 80, fallback="")
        msg = _clean_notification_text(str(item.get("message") or ""), 240, fallback="")
        if lbl and msg:
            out.append({"label": lbl, "message": msg})
    return out


def _build_event_detail(
    *,
    headline: str,
    body: str,
    severity: Literal["info", "success", "warning", "error"],
    suggestions: Optional[Sequence[Mapping[str, str]]] = None,
    error_code: Optional[str] = None,
    pause_reason: Optional[str] = None,
    extra: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    detail: dict[str, Any] = {
        "headline": _clean_notification_text(headline, 80, fallback="Scheduled action update"),
        "body": _clean_notification_text(body, 800, fallback="Scheduled action state changed."),
        "severity": severity,
        "suggestions": _sanitize_suggestions(suggestions),
    }
    if error_code is not None:
        detail["error_code"] = error_code[:64]
    if pause_reason is not None:
        detail["pause_reason"] = pause_reason[:64]
    if extra:
        detail.update(extra)
    return detail


def _append_lifecycle_events(
    session: AsyncSession,
    *,
    row: ScheduledAction,
    event_type: str,
    from_status: Optional[str],
    to_status: str,
    actor_user_id: Optional[str],
    now_utc: datetime,
    notify_dm: bool,
    headline: str,
    body: str,
    severity: Literal["info", "success", "warning", "error"],
    owner_suggestions: Optional[Sequence[Mapping[str, str]]] = None,
    error_code: Optional[str] = None,
    pause_reason: Optional[str] = None,
    extra: Optional[dict[str, Any]] = None,
    requester_body: Optional[str] = None,
) -> None:
    """Append event row for `owner_user_id` (+ informational-only row for `requested_by_user_id`)."""
    owner_detail = _build_event_detail(
        headline=headline,
        body=body,
        severity=severity,
        suggestions=owner_suggestions,
        error_code=error_code,
        pause_reason=pause_reason,
        extra=extra,
    )
    session.add(
        ScheduledActionEvent(
            id=uuid.uuid4(),
            scheduled_action_id=row.id,
            recipient_user_id=row.owner_user_id,
            event_type=event_type,
            actor_user_id=actor_user_id,
            edit_rev=row.edit_rev,
            from_status=from_status,
            to_status=to_status,
            detail=owner_detail,
            notify_dm=notify_dm,
            created_at=now_utc,
        )
    )

    if (
        notify_dm
        and row.requested_by_user_id is not None
        and row.requested_by_user_id != row.owner_user_id
        and event_type in ("paused_stale", "succeeded", "failed", "cancelled")
    ):
        req_detail = _build_event_detail(
            headline=headline,
            body=requester_body or body,
            severity=severity,
            suggestions=[],
            error_code=error_code,
            pause_reason=pause_reason,
            extra=extra,
        )
        session.add(
            ScheduledActionEvent(
                id=uuid.uuid4(),
                scheduled_action_id=row.id,
                recipient_user_id=row.requested_by_user_id,
                event_type=event_type,
                actor_user_id=actor_user_id,
                edit_rev=row.edit_rev,
                from_status=from_status,
                to_status=to_status,
                detail=req_detail,
                notify_dm=True,
                created_at=now_utc,
            )
        )


def resolve_relative_anchor_timestamp(
    activity: Activity,
    sessions_by_id: Mapping[int, ActivitySession],
    *,
    anchor: str,
    session_id: Optional[int],
) -> Optional[datetime]:
    """Resolve the UTC anchor timestamp for a `relative_to_event` trigger, or None if unset/deleted."""
    if anchor == "activity_start":
        return ensure_timezone_aware(activity.start_date)
    if anchor == "activity_end":
        return ensure_timezone_aware(activity.end_date)
    if anchor == "registration_open":
        return ensure_timezone_aware(activity.registration_open)
    if anchor == "registration_close":
        return ensure_timezone_aware(activity.registration_close)
    if anchor in ("session_start", "session_end"):
        if session_id is None:
            return None
        sess = sessions_by_id.get(session_id)
        if sess is None or sess.status == SessionStatus.CANCELLED:
            return None
        return ensure_timezone_aware(
            sess.start_time if anchor == "session_start" else sess.end_time
        )
    return None


def validate_schedule_time_window(
    run_at: datetime,
    now_utc: datetime,
) -> Optional[tuple[str, str]]:
    """Verify `now + 60s <= run_at <= now + 365 days`; return `(code, message)` on failure."""
    aware_run = ensure_timezone_aware(run_at)
    aware_now = ensure_timezone_aware(now_utc)
    assert aware_run is not None and aware_now is not None
    if aware_run < aware_now + timedelta(seconds=MIN_SCHEDULE_LEAD_SECONDS):
        return (
            "schedule_time_passed",
            "Scheduled time must be at least 60 seconds in the future.",
        )
    if aware_run > aware_now + timedelta(days=MAX_SCHEDULE_HORIZON_DAYS):
        return (
            "schedule_time_too_far",
            f"Scheduled time cannot be more than {MAX_SCHEDULE_HORIZON_DAYS} days in the future.",
        )
    return None


async def extract_linked_ids(
    session: AsyncSession,
    *,
    trigger: Optional[ScheduleTrigger],
    action: SchedulableAction,
) -> tuple[Optional[int], Optional[int]]:
    """Derive plain indexed `(linked_activity_id, linked_session_id)` across ALL trigger types."""
    linked_activity_id: Optional[int] = None
    linked_session_id: Optional[int] = None

    if isinstance(action, SchedulablePostGroupNoticeAction):
        linked_activity_id = action.linked_activity_id
    else:
        inner_aid = getattr(action, "activity_id", None)
        if isinstance(inner_aid, int):
            linked_activity_id = inner_aid
        inner_sid = getattr(action, "session_id", None)
        if isinstance(inner_sid, int):
            linked_session_id = inner_sid
        elif hasattr(action, "window_id") and isinstance(getattr(action, "window_id"), int):
            win = await session.get(AttendanceWindow, int(getattr(action, "window_id")))
            if win is not None:
                linked_session_id = int(win.session_id)

    if isinstance(trigger, RelativeToEventTrigger):
        if linked_activity_id is None:
            linked_activity_id = trigger.activity_id
        if trigger.session_id is not None:
            linked_session_id = trigger.session_id

    return linked_activity_id, linked_session_id


def _pause_suggestions(row: ScheduledAction) -> list[dict[str, str]]:
    sid = str(row.id)
    return [
        {
            "label": "Review & resume",
            "message": f"Review and resume scheduled action {sid}",
        },
        {
            "label": "Cancel scheduled action",
            "message": f"Cancel scheduled action {sid}",
        },
    ]


def _pause_notification_copy(
    row: ScheduledAction,
    *,
    activity_title: str,
    pause_reason: str,
    shifted_label: Optional[str] = None,
) -> tuple[str, str]:
    if pause_reason == "activity_facts_changed":
        headline = f"Paused: {row.title}"
        shift_note = (
            f" Schedule shifted to {shifted_label} and paused for review."
            if shifted_label
            else " Paused so you can review the notice text before sending."
        )
        body = f"'{activity_title}' venue or schedule changed.{shift_note}"
        return headline, body
    if pause_reason == "anchor_session_deleted":
        headline = f"Paused: {row.title}"
        body = (
            f"The linked session for '{activity_title}' was deleted. "
            "Pick a new time to resume or cancel this scheduled action."
        )
        return headline, body
    if pause_reason == "trigger_time_passed":
        headline = f"Paused: {row.title}"
        body = (
            f"'{activity_title}' moved and this scheduled action's time has already passed. "
            "Pick a new time to resume or cancel it."
        )
        return headline, body
    headline = f"Paused: {row.title}"
    body = (
        f"'{activity_title}' was modified after scheduling. "
        "Review and resume or cancel this scheduled action."
    )
    return headline, body


# ------------------------------------------------------------------
# Strict Global Lock-Order Helpers
# ------------------------------------------------------------------


async def lock_activities_asc(
    session: AsyncSession,
    activity_ids: Sequence[int],
    *,
    org_id: Optional[int] = None,
) -> dict[int, Activity]:
    """Lock referenced `activities` in canonical deadlock-free order (Host roots ASC, then targets ASC)."""
    return await lock_cluster_activities_root_first(
        session,
        activity_ids,
        org_id=org_id,
    )


async def lock_scheduled_actions_and_waiting_children(
    session: AsyncSession,
    action_ids: Sequence[uuid.UUID],
) -> list[ScheduledAction]:
    """Lock target `scheduled_actions` + their `waiting_parent` children in `(chain_depth ASC, id ASC)`."""
    unique_ids = list(dict.fromkeys(action_ids))
    if not unique_ids:
        return []
    rows = list(
        (
            await session.exec(
                select(ScheduledAction)
                .where(
                    sa.or_(
                        ScheduledAction.id.in_(unique_ids),
                        sa.and_(
                            ScheduledAction.depends_on_schedule_id.in_(unique_ids),
                            ScheduledAction.status == "waiting_parent",
                        ),
                    )
                )
                .order_by(ScheduledAction.chain_depth.asc(), ScheduledAction.id.asc())
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        ).all()
    )
    return rows


# ------------------------------------------------------------------
# Atomic Activity/Session Reconciliation Hook (`core-scheduler-v3.md` §4.4)
# ------------------------------------------------------------------


async def reconcile_scheduled_actions_for_activities_tx(
    session: AsyncSession,
    activity_ids: Sequence[int],
    *,
    event_kind: str,
    deleted_session_id: Optional[int] = None,
    exclude_schedule_id: Optional[uuid.UUID] = None,
    now_utc: Optional[datetime] = None,
) -> dict[str, int]:
    """Atomically reconcile dependent `scheduled_actions` across one or more locked activities.

    Locks ALL affected `scheduled_actions` (and their `waiting_parent` children) in ONE single
    `ORDER BY chain_depth ASC, id ASC FOR UPDATE` query, eliminating cross-activity lock-order
    inversions when reconciling a Host + its child roles together.
    """
    counts = {"shifted": 0, "paused": 0, "cancelled": 0}
    unique_ids = list(dict.fromkeys(int(aid) for aid in activity_ids if aid is not None))
    if not unique_ids:
        return counts

    state_by_aid: dict[int, tuple[Activity, dict[int, ActivitySession], str, str]] = {}
    cancelled_act_by_id: dict[int, Activity] = {}
    for aid in unique_ids:
        act = await session.get(Activity, aid)
        if act is None:
            continue
        all_sessions = await get_eligible_sessions(
            session, aid, include_cancelled=True
        )
        sessions_by_id = {int(s.id): s for s in all_sessions if s.id is not None}
        live_act_ver = compute_activity_version(act, all_sessions)
        live_facts_ver = compute_activity_facts_version(act, all_sessions)
        state_by_aid[aid] = (act, sessions_by_id, live_act_ver, live_facts_ver)
        if act.status == ActivityStatus.CANCELLED:
            cancelled_act_by_id[aid] = act

    if not state_by_aid:
        return counts

    db_now: datetime = now_utc or (
        await session.execute(sa.select(sa.func.statement_timestamp()))
    ).scalar_one()

    target_aids = list(state_by_aid.keys())
    direct_subq = select(ScheduledAction.id).where(
        ScheduledAction.linked_activity_id.in_(target_aids),
        ScheduledAction.status.in_(("waiting_parent", "pending", "paused_stale")),
    )
    if exclude_schedule_id is not None:
        direct_subq = direct_subq.where(ScheduledAction.id != exclude_schedule_id)

    where_clause = sa.or_(
        sa.and_(
            ScheduledAction.linked_activity_id.in_(target_aids),
            ScheduledAction.status.in_(("waiting_parent", "pending", "paused_stale")),
        ),
        sa.and_(
            ScheduledAction.depends_on_schedule_id.in_(direct_subq),
            ScheduledAction.status == "waiting_parent",
        ),
    )
    stmt = (
        select(ScheduledAction)
        .where(where_clause)
        .order_by(ScheduledAction.chain_depth.asc(), ScheduledAction.id.asc())
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if exclude_schedule_id is not None:
        stmt = stmt.where(ScheduledAction.id != exclude_schedule_id)

    locked_rows = list((await session.exec(stmt)).all())
    if not locked_rows:
        return counts

    # Depth-0 parents are always visited before depth-1 waiting_parent children due to ORDER BY.
    cancelled_parent_title_by_id: dict[uuid.UUID, str] = {}

    for row in locked_rows:
        cancel_title: Optional[str] = None
        if row.linked_activity_id in cancelled_act_by_id:
            cancel_title = cancelled_act_by_id[row.linked_activity_id].title
        elif (
            row.depends_on_schedule_id is not None
            and row.depends_on_schedule_id in cancelled_parent_title_by_id
        ):
            cancel_title = cancelled_parent_title_by_id[row.depends_on_schedule_id]

        # Case A: Activity CANCELLED (or parent schedule cancelled due to activity cancellation)
        if cancel_title is not None:
            if row.id is not None:
                cancelled_parent_title_by_id[row.id] = cancel_title
            prev_status = row.status
            if prev_status == "cancelled":
                continue
            row.status = "cancelled"
            row.cancelled_at = db_now
            row.cancelled_by_user_id = None
            row.pause_reason = None
            row.next_attempt_at = None
            row.error_code = "activity_cancelled"
            row.error_message = f"Activity '{cancel_title}' was cancelled."[:500]
            row.updated_at = db_now
            session.add(row)
            _append_lifecycle_events(
                session,
                row=row,
                event_type="cancelled",
                from_status=prev_status,
                to_status="cancelled",
                actor_user_id=None,
                now_utc=db_now,
                notify_dm=True,
                headline=f"Cancelled: {row.title}",
                body=f"Scheduled action '{row.title}' was auto-cancelled because '{cancel_title}' was cancelled.",
                severity="warning",
                owner_suggestions=[],
                error_code="activity_cancelled",
                extra={"event_kind": event_kind},
            )
            counts["cancelled"] += 1
            continue

        # Case B: Non-cancelled activity or session edited / published / deleted
        if row.linked_activity_id not in state_by_aid:
            continue
        if row.status == "waiting_parent":
            continue
        if row.status not in ("pending", "paused_stale"):
            continue

        act, sessions_by_id, live_act_ver, live_facts_ver = state_by_aid[row.linked_activity_id]
        prev_status = row.status
        prev_pause_reason = row.pause_reason
        old_run_at = ensure_timezone_aware(row.run_at)
        shifted = False
        new_pause_reason: Optional[str] = None

        # 1. Check deleted session match first
        if deleted_session_id is not None and row.linked_session_id == deleted_session_id:
            new_pause_reason = "anchor_session_deleted"

        # 2. Recompute relative_to_event run_at
        if row.trigger_type == "relative_to_event":
            anchor_ts = resolve_relative_anchor_timestamp(
                act,
                sessions_by_id,
                anchor=row.relative_anchor or "",
                session_id=row.linked_session_id,
            )
            if anchor_ts is None:
                if new_pause_reason is None:
                    new_pause_reason = (
                        "anchor_session_deleted"
                        if row.relative_anchor in ("session_start", "session_end")
                        else "trigger_time_passed"
                    )
            else:
                offset = row.offset_minutes or 0
                new_run_at = anchor_ts + timedelta(minutes=offset)
                if old_run_at != new_run_at:
                    row.run_at = new_run_at
                    row.next_attempt_at = None
                    shifted = True
                if new_run_at <= db_now and new_pause_reason is None:
                    new_pause_reason = "trigger_time_passed"

        # 3. Version / facts staleness checks (mandatory pause_on_change)
        if new_pause_reason is None:
            if (
                row.expected_activity_version is not None
                and row.expected_activity_version != live_act_ver
            ):
                new_pause_reason = "activity_changed"
            elif (
                row.expected_facts_version is not None
                and row.expected_facts_version != live_facts_ver
            ):
                new_pause_reason = "activity_facts_changed"

        # 4. Apply state transition
        if new_pause_reason is not None:
            row.status = "paused_stale"
            row.pause_reason = new_pause_reason
            row.next_attempt_at = None
            row.updated_at = db_now
            session.add(row)
            if prev_status == "pending" or prev_pause_reason != new_pause_reason:
                shifted_lbl = (
                    format_campus_local_label(row.run_at, row.display_timezone)
                    if shifted
                    else None
                )
                headline, body = _pause_notification_copy(
                    row,
                    activity_title=act.title,
                    pause_reason=new_pause_reason,
                    shifted_label=shifted_lbl,
                )
                _append_lifecycle_events(
                    session,
                    row=row,
                    event_type="paused_stale",
                    from_status=prev_status,
                    to_status="paused_stale",
                    actor_user_id=None,
                    now_utc=db_now,
                    notify_dm=True,
                    headline=headline,
                    body=body,
                    severity="warning",
                    owner_suggestions=_pause_suggestions(row),
                    pause_reason=new_pause_reason,
                    extra={
                        "event_kind": event_kind,
                        "shifted": shifted,
                        "run_at": row.run_at.isoformat() if row.run_at else None,
                    },
                )
                counts["paused"] += 1
        elif shifted:
            row.next_attempt_at = None
            row.updated_at = db_now
            session.add(row)
            if prev_status == "pending":
                lbl = format_campus_local_label(row.run_at, row.display_timezone) or ""
                _append_lifecycle_events(
                    session,
                    row=row,
                    event_type="rescheduled",
                    from_status="pending",
                    to_status="pending",
                    actor_user_id=None,
                    now_utc=db_now,
                    notify_dm=False,
                    headline=f"Auto-shifted: {row.title}",
                    body=f"Shifted to {lbl} after '{act.title}' schedule updated.",
                    severity="info",
                    extra={
                        "event_kind": event_kind,
                        "old_run_at": old_run_at.isoformat() if old_run_at else None,
                        "new_run_at": row.run_at.isoformat() if row.run_at else None,
                    },
                )
            counts["shifted"] += 1

    await session.flush()
    return counts


async def reconcile_scheduled_actions_for_activity_tx(
    session: AsyncSession,
    activity_id: int,
    *,
    event_kind: str,
    deleted_session_id: Optional[int] = None,
    exclude_schedule_id: Optional[uuid.UUID] = None,
    now_utc: Optional[datetime] = None,
) -> dict[str, int]:
    """Reconcile dependent `scheduled_actions` pre-commit inside the caller's locked DB TX."""
    return await reconcile_scheduled_actions_for_activities_tx(
        session,
        [activity_id],
        event_kind=event_kind,
        deleted_session_id=deleted_session_id,
        exclude_schedule_id=exclude_schedule_id,
        now_utc=now_utc,
    )


# ------------------------------------------------------------------
# Shared Audited Mutation & Cancel Write-Sets (`core-scheduler-v3.md` §4.1.1)
# ------------------------------------------------------------------


def _parse_inner_schedulable_action(row: ScheduledAction) -> SchedulableAction:
    return _SCHEDULABLE_ACTION_ADAPTER.validate_python(row.action_payload)


def _has_started_delivery(progress: Mapping[str, Any]) -> bool:
    if not progress:
        return False
    return bool(
        progress.get("delivered_cids")
        or progress.get("saved_kb_gids")
        or progress.get("db_committed")
        or progress.get("group_created")
    )


async def _check_live_inner_authority(
    session: AsyncSession,
    *,
    actor: User,
    org_id: int,
    inner_action: SchedulableAction,
) -> Optional[str]:
    from app.services.personal_assistant_executor import check_action_authorization

    if not await PermissionService.can(session, actor, POWER_PERSONAL_ASSISTANT_USE):
        return POWER_PERSONAL_ASSISTANT_USE
    return await check_action_authorization(session, actor, org_id, inner_action)


async def apply_schedule_mutation_in_tx(
    session: AsyncSession,
    *,
    row: ScheduledAction,
    actor: User,
    mode: Literal["patch", "resume"],
    expected_edit_rev: int,
    trigger: Optional[EditableScheduleTrigger] = None,
    delay_minutes: Optional[int] = None,
    updated_notice_title: Optional[str] = None,
    updated_notice_text: Optional[str] = None,
    fields_set: frozenset[str],
    locked_activities: Mapping[int, Activity],
    db_now: datetime,
) -> ScheduledAction:
    """Apply the frozen §4.1.1 trigger/notice/resume write-set inside an already-locked TX.

    Raises `AssistantProxyHTTPError` with exact contract HTTP status & machine code.
    """
    if row.owner_user_id != actor.id:
        raise AssistantProxyHTTPError(
            404, "scheduled_action_not_found", "Scheduled action not found"
        )

    inner_action = _parse_inner_schedulable_action(row)
    missing_auth = await _check_live_inner_authority(
        session, actor=actor, org_id=row.org_id, inner_action=inner_action
    )
    if missing_auth is not None:
        raise AssistantProxyHTTPError(
            403,
            "permission_denied",
            f"Missing required organizer permission: {missing_auth}.",
        )

    # Status checks
    if mode == "patch":
        if row.status == "paused_stale":
            raise AssistantProxyHTTPError(
                409,
                "schedule_paused_stale",
                "This scheduled action is paused for review; use resume instead.",
            )
        if row.status == "running":
            raise AssistantProxyHTTPError(
                409, "already_running", "Scheduled action is currently executing."
            )
        if row.status not in ("waiting_parent", "pending"):
            raise AssistantProxyHTTPError(
                409,
                "schedule_terminal",
                f"Cannot modify scheduled action in status '{row.status}'.",
            )
    else:
        if row.status != "paused_stale":
            raise AssistantProxyHTTPError(
                409,
                "schedule_not_paused",
                f"Only paused_stale scheduled actions can be resumed (current: {row.status}).",
            )

    # Optimistic concurrency check
    if row.edit_rev != expected_edit_rev:
        raise AssistantProxyHTTPError(
            409,
            "stale_scheduled_action",
            "This scheduled action was updated elsewhere. Refresh and try again.",
        )

    prev_status = row.status
    new_payload: dict[str, Any] = json.loads(json.dumps(row.action_payload))
    trigger_or_delay_changed = False

    # Validate notice text edits
    notice_fields_present = bool(
        fields_set & {"updated_notice_title", "updated_notice_text"}
    )
    if notice_fields_present:
        if row.action_type != "post_group_notice":
            raise AssistantProxyHTTPError(
                422,
                "invalid_patch_for_action",
                "Notice title/text updates are only allowed for post_group_notice scheduled actions.",
            )
        if _has_started_delivery(row.delivery_progress):
            raise AssistantProxyHTTPError(
                409,
                "delivery_already_started",
                "Cannot edit notice text after delivery has already started for one or more groups.",
            )
        eff_title = (
            updated_notice_title
            if "updated_notice_title" in fields_set
            else new_payload.get("title")
        )
        eff_text = (
            updated_notice_text
            if "updated_notice_text" in fields_set
            else str(new_payload.get("text") or "")
        )
        wire = format_notice_wire_text(eff_title, eff_text)
        if len(wire.encode("utf-8")) > _MAX_WIRE_TEXT_BYTES:
            raise AssistantProxyHTTPError(
                422,
                "validation_failed",
                f"Formatted notice text exceeds {_MAX_WIRE_TEXT_BYTES} UTF-8 bytes.",
            )
        if "updated_notice_title" in fields_set:
            if eff_title is None:
                new_payload["title"] = None
            else:
                new_payload["title"] = eff_title
        if "updated_notice_text" in fields_set:
            new_payload["text"] = eff_text

    # Helper to load sessions & facts/activity versions for a locked activity
    async def _load_activity_and_sessions(
        aid: int,
    ) -> tuple[Activity, list[ActivitySession], dict[int, ActivitySession]]:
        act = locked_activities.get(aid) or await session.get(Activity, aid)
        if act is None or act.org_id != row.org_id:
            raise AssistantProxyHTTPError(
                422, "activity_not_found", f"Activity {aid} not found in this organization."
            )
        if act.registration_mode == "TEAM":
            raise AssistantProxyHTTPError(
                422,
                "team_mode_unsupported",
                "Scheduled actions are not supported for TEAM registration activities.",
            )
        if act.status in (ActivityStatus.CANCELLED, ActivityStatus.ARCHIVED):
            raise AssistantProxyHTTPError(
                409,
                "activity_cancelled",
                f"Activity '{act.title}' is {act.status.value} and cannot be scheduled.",
            )
        sess_rows = await get_eligible_sessions(
            session, aid, include_cancelled=True
        )
        return act, sess_rows, {int(s.id): s for s in sess_rows if s.id is not None}

    # Apply trigger / delay mutations per chain_depth rules (§4.1.1)
    if row.chain_depth == 1:
        if row.status == "waiting_parent":
            if trigger is not None:
                raise AssistantProxyHTTPError(
                    422,
                    "invalid_trigger_for_chained_action",
                    "Chained actions waiting on a parent can only change delay_minutes, not trigger.",
                )
            if delay_minutes is not None:
                row.delay_minutes = int(delay_minutes)
                trigger_or_delay_changed = True
        else:
            # Armed chained row (`pending` or `paused_stale`)
            if delay_minutes is not None:
                raise AssistantProxyHTTPError(
                    422,
                    "invalid_delay_for_armed_action",
                    "Cannot change delay_minutes after the parent action has already completed.",
                )
            if trigger is not None:
                if not isinstance(trigger, AtTimeTrigger):
                    raise AssistantProxyHTTPError(
                        422,
                        "invalid_trigger_for_chained_action",
                        "Armed chained actions only accept an at_time trigger.",
                    )
                bounds_err = validate_schedule_time_window(trigger.run_at, db_now)
                if bounds_err is not None:
                    raise AssistantProxyHTTPError(
                        409 if bounds_err[0] == "schedule_time_passed" else 422,
                        bounds_err[0],
                        bounds_err[1],
                    )
                row.run_at = trigger.run_at
                trigger_or_delay_changed = True
    else:
        # Root row (`chain_depth == 0`)
        if delay_minutes is not None:
            raise AssistantProxyHTTPError(
                422,
                "invalid_delay_for_root_action",
                "delay_minutes is only valid for chained after_schedule actions.",
            )
        if trigger is not None:
            if isinstance(trigger, AtTimeTrigger):
                bounds_err = validate_schedule_time_window(trigger.run_at, db_now)
                if bounds_err is not None:
                    raise AssistantProxyHTTPError(
                        409 if bounds_err[0] == "schedule_time_passed" else 422,
                        bounds_err[0],
                        bounds_err[1],
                    )
                inner_aid, inner_sid = await extract_linked_ids(
                    session, trigger=None, action=inner_action
                )
                row.trigger_type = "at_time"
                row.run_at = trigger.run_at
                row.relative_anchor = None
                row.offset_minutes = None
                row.linked_activity_id = inner_aid
                row.linked_session_id = inner_sid
                trigger_or_delay_changed = True
            else:
                assert isinstance(trigger, RelativeToEventTrigger)
                if (
                    row.action_type == "create_attendance_window"
                    and not bool(new_payload.get("is_live", False))
                ):
                    raise AssistantProxyHTTPError(
                        422,
                        "fixed_window_relative_unsupported",
                        "Fixed attendance windows (is_live=false) cannot use relative_to_event triggers.",
                    )
                if (
                    row.linked_activity_id is not None
                    and trigger.activity_id != row.linked_activity_id
                ):
                    raise AssistantProxyHTTPError(
                        422,
                        "activity_mismatch",
                        "trigger.activity_id must match the scheduled action's linked activity.",
                    )
                act, sess_rows, sess_by_id = await _load_activity_and_sessions(trigger.activity_id)
                anchor_ts = resolve_relative_anchor_timestamp(
                    act,
                    sess_by_id,
                    anchor=trigger.anchor,
                    session_id=trigger.session_id,
                )
                if anchor_ts is None:
                    raise AssistantProxyHTTPError(
                        422,
                        "anchor_timestamp_unset",
                        f"Anchor '{trigger.anchor}' is not set or the referenced session was not found.",
                    )
                resolved_run_at = anchor_ts + timedelta(minutes=trigger.offset_minutes)
                bounds_err = validate_schedule_time_window(resolved_run_at, db_now)
                if bounds_err is not None:
                    raise AssistantProxyHTTPError(
                        409 if bounds_err[0] == "schedule_time_passed" else 422,
                        bounds_err[0],
                        bounds_err[1],
                    )
                if (
                    abs((resolved_run_at - trigger.expected_resolved_run_at).total_seconds())
                    > RELATIVE_RESOLVE_TOLERANCE_SECONDS
                ):
                    raise AssistantProxyHTTPError(
                        409,
                        "stale_schedule_time",
                        "Activity schedule shifted before confirmation; please re-confirm the new time.",
                    )

                _, inner_sid = await extract_linked_ids(
                    session, trigger=None, action=inner_action
                )
                row.trigger_type = "relative_to_event"
                row.run_at = resolved_run_at
                row.relative_anchor = trigger.anchor
                row.offset_minutes = trigger.offset_minutes
                row.linked_activity_id = trigger.activity_id
                row.linked_session_id = (
                    trigger.session_id if trigger.session_id is not None else inner_sid
                )
                # Switching an unlinked post_group_notice from at_time -> relative_to_event
                if (
                    row.action_type == "post_group_notice"
                    and row.expected_facts_version is None
                ):
                    live_facts = compute_activity_facts_version(act, sess_rows)
                    row.expected_facts_version = live_facts
                    row.stale_policy = "pause_on_change"
                    new_payload["linked_activity_id"] = trigger.activity_id
                    new_payload["expected_facts_version"] = live_facts
                trigger_or_delay_changed = True

    # Resume-specific checks & version refreshes
    if mode == "resume":
        needs_new_trigger = (
            row.pause_reason in ("trigger_time_passed", "anchor_session_deleted")
            or row.run_at is None
            or ensure_timezone_aware(row.run_at) <= db_now + timedelta(seconds=MIN_SCHEDULE_LEAD_SECONDS)  # type: ignore[operator]
        )
        if needs_new_trigger and trigger is None:
            raise AssistantProxyHTTPError(
                422,
                "trigger_required_to_resume",
                "A new future trigger time is required to resume this paused scheduled action.",
            )
        if row.linked_activity_id is not None:
            act, sess_rows, sess_by_id = await _load_activity_and_sessions(row.linked_activity_id)
            if (
                row.trigger_type == "relative_to_event"
                and trigger is None
            ):
                anchor_ts = resolve_relative_anchor_timestamp(
                    act,
                    sess_by_id,
                    anchor=row.relative_anchor or "",
                    session_id=row.linked_session_id,
                )
                if anchor_ts is None:
                    raise AssistantProxyHTTPError(
                        422,
                        "trigger_required_to_resume",
                        "The anchored event time is no longer available; supply a new trigger.",
                    )
                resolved = anchor_ts + timedelta(minutes=row.offset_minutes or 0)
                bounds_err = validate_schedule_time_window(resolved, db_now)
                if bounds_err is not None:
                    raise AssistantProxyHTTPError(
                        422,
                        "trigger_required_to_resume",
                        "The shifted trigger time is no longer in the valid future window; supply a new trigger.",
                    )
                row.run_at = resolved
            if row.action_type in VERSIONED_SCHEDULE_ACTION_TYPES:
                live_ver = compute_activity_version(act, sess_rows)
                row.expected_activity_version = live_ver
                new_payload["expected_version"] = live_ver
            if row.expected_facts_version is not None:
                live_facts = compute_activity_facts_version(act, sess_rows)
                row.expected_facts_version = live_facts
                new_payload["expected_facts_version"] = live_facts
            inner_req_sid = getattr(inner_action, "session_id", None)
            if isinstance(inner_req_sid, int):
                target_sess = sess_by_id.get(inner_req_sid)
                if target_sess is None or target_sess.status == SessionStatus.CANCELLED:
                    raise AssistantProxyHTTPError(
                        422,
                        "session_not_found",
                        f"Session {inner_req_sid} no longer exists on this activity; cancel this scheduled action instead.",
                    )

        row.status = "pending"
        row.pause_reason = None
        row.error_code = None
        row.error_message = None
        # Always reset attempts on resume (`delivery_progress` already prevents duplicate sends).
        row.attempts = 0

    # Finalize audited write-set (clear stale transient error fields on PATCH as well as resume)
    row.error_code = None
    row.error_message = None
    row.next_attempt_at = None
    row.action_payload = new_payload
    row.payload_sha256 = compute_scheduled_payload_hash(new_payload)
    row.edit_rev += 1
    row.updated_at = db_now
    session.add(row)

    event_type = (
        "resumed"
        if mode == "resume"
        else ("rescheduled" if trigger_or_delay_changed else "edited")
    )
    lbl = format_campus_local_label(row.run_at, row.display_timezone)
    body = (
        f"Resumed '{row.title}'" + (f" for {lbl}." if lbl else ".")
        if mode == "resume"
        else (
            f"Rescheduled '{row.title}'" + (f" to {lbl}." if lbl else ".")
            if trigger_or_delay_changed
            else f"Updated '{row.title}'."
        )
    )
    _append_lifecycle_events(
        session,
        row=row,
        event_type=event_type,
        from_status=prev_status,
        to_status=row.status,
        actor_user_id=actor.id,
        now_utc=db_now,
        notify_dm=False,
        headline=f"{event_type.capitalize()}: {row.title}",
        body=body,
        severity="info",
    )
    await session.flush()
    return row


async def cancel_scheduled_action_in_tx(
    session: AsyncSession,
    *,
    row: ScheduledAction,
    waiting_children: Sequence[ScheduledAction],
    actor: User,
    expected_edit_rev: int,
    db_now: datetime,
) -> tuple[ScheduledAction, list[ScheduledAction]]:
    """Cancel a scheduled action + cascade-cancel its `waiting_parent` children in-TX."""
    if row.owner_user_id != actor.id:
        raise AssistantProxyHTTPError(
            404, "scheduled_action_not_found", "Scheduled action not found"
        )
    if row.status == "cancelled":
        return row, []
    if row.status == "running":
        raise AssistantProxyHTTPError(
            409, "already_running", "Scheduled action is currently executing and cannot be cancelled."
        )
    if row.status in ("succeeded", "failed"):
        raise AssistantProxyHTTPError(
            409,
            "schedule_terminal",
            f"Scheduled action is already '{row.status}'.",
        )
    if row.edit_rev != expected_edit_rev:
        raise AssistantProxyHTTPError(
            409,
            "stale_scheduled_action",
            "This scheduled action was updated elsewhere. Refresh and try again.",
        )

    prev_status = row.status
    row.status = "cancelled"
    row.cancelled_at = db_now
    row.cancelled_by_user_id = actor.id
    row.pause_reason = None
    row.next_attempt_at = None
    row.error_code = None
    row.error_message = None
    row.updated_at = db_now
    session.add(row)
    _append_lifecycle_events(
        session,
        row=row,
        event_type="cancelled",
        from_status=prev_status,
        to_status="cancelled",
        actor_user_id=actor.id,
        now_utc=db_now,
        notify_dm=False,
        headline=f"Cancelled: {row.title}",
        body=f"Cancelled scheduled action '{row.title}'.",
        severity="info",
    )

    cancelled_children: list[ScheduledAction] = []
    for child in waiting_children:
        if child.depends_on_schedule_id != row.id or child.status != "waiting_parent":
            continue
        child.status = "cancelled"
        child.cancelled_at = db_now
        child.cancelled_by_user_id = actor.id
        child.pause_reason = None
        child.next_attempt_at = None
        child.error_code = "parent_cancelled"
        child.error_message = f"Parent scheduled action '{row.title}' was cancelled."[:500]
        child.updated_at = db_now
        session.add(child)
        _append_lifecycle_events(
            session,
            row=child,
            event_type="cancelled",
            from_status="waiting_parent",
            to_status="cancelled",
            actor_user_id=actor.id,
            now_utc=db_now,
            notify_dm=False,
            headline=f"Cancelled: {child.title}",
            body=f"Cascade-cancelled '{child.title}' because parent '{row.title}' was cancelled.",
            severity="info",
            error_code="parent_cancelled",
        )
        cancelled_children.append(child)

    await session.flush()
    return row, cancelled_children


# ------------------------------------------------------------------
# DTO Hydration & Query Helpers (`core-scheduler-v3.md` §3 & §5)
# ------------------------------------------------------------------


def _parse_status_filter(
    status_param: Optional[str],
    *,
    default_mode: Literal["active", "all"],
) -> Optional[list[str]]:
    if status_param is None or not status_param.strip():
        return list(ACTIVE_SCHEDULE_STATUSES) if default_mode == "active" else None
    raw = status_param.strip().lower()
    if raw == "all":
        return None
    if raw == "active":
        return list(ACTIVE_SCHEDULE_STATUSES)
    if raw == "history":
        return list(TERMINAL_SCHEDULE_STATUSES)
    parts = [p.strip() for p in raw.split(",") if p.strip()]
    invalid = [p for p in parts if p not in ALL_SCHEDULE_STATUSES]
    if invalid:
        raise AssistantProxyHTTPError(
            422,
            "invalid_status",
            f"Invalid scheduled action status filter: {', '.join(invalid)}",
        )
    return list(dict.fromkeys(parts))


async def hydrate_scheduled_action_summaries(
    session: AsyncSession,
    rows: Sequence[ScheduledAction],
) -> list[ScheduledActionSummaryOut]:
    """Hydrate org/activity/parent titles cleanly in batch queries (omitting `delivery_progress`)."""
    if not rows:
        return []

    org_ids = list({r.org_id for r in rows})
    act_ids = list({r.linked_activity_id for r in rows if r.linked_activity_id is not None})
    parent_ids = list(
        {r.depends_on_schedule_id for r in rows if r.depends_on_schedule_id is not None}
    )

    org_names: dict[int, str] = {}
    if org_ids:
        org_rows = (
            await session.exec(
                select(Organization.id, Organization.name).where(Organization.id.in_(org_ids))
            )
        ).all()
        org_names = {int(oid): str(name) for oid, name in org_rows if oid is not None}

    act_titles: dict[int, str] = {}
    if act_ids:
        act_rows = (
            await session.exec(
                select(Activity.id, Activity.title).where(Activity.id.in_(act_ids))
            )
        ).all()
        act_titles = {int(aid): str(title) for aid, title in act_rows if aid is not None}

    parent_titles: dict[uuid.UUID, str] = {}
    if parent_ids:
        p_rows = (
            await session.exec(
                select(ScheduledAction.id, ScheduledAction.title).where(
                    ScheduledAction.id.in_(parent_ids)
                )
            )
        ).all()
        parent_titles = {pid: str(title) for pid, title in p_rows}

    summaries: list[ScheduledActionSummaryOut] = []
    for r in rows:
        exec_res = (
            ProposalExecutionResultOut.model_validate(r.execution_result)
            if r.execution_result is not None
            else None
        )
        summaries.append(
            ScheduledActionSummaryOut(
                id=str(r.id),
                org_id=r.org_id,
                org_name=org_names.get(r.org_id, ""),
                title=r.title,
                edit_rev=r.edit_rev,
                action_type=r.action_type,
                action_payload=dict(r.action_payload or {}),
                trigger_type=r.trigger_type,  # type: ignore[arg-type]
                run_at=r.run_at,
                run_at_local_label=format_campus_local_label(r.run_at, r.display_timezone),
                display_timezone=r.display_timezone,
                linked_activity_id=r.linked_activity_id,
                linked_activity_title=(
                    act_titles.get(r.linked_activity_id)
                    if r.linked_activity_id is not None
                    else None
                ),
                linked_session_id=r.linked_session_id,
                relative_anchor=r.relative_anchor,  # type: ignore[arg-type]
                offset_minutes=r.offset_minutes,
                depends_on_schedule_id=(
                    str(r.depends_on_schedule_id)
                    if r.depends_on_schedule_id is not None
                    else None
                ),
                depends_on_title=(
                    parent_titles.get(r.depends_on_schedule_id)
                    if r.depends_on_schedule_id is not None
                    else None
                ),
                delay_minutes=r.delay_minutes,
                stale_policy=r.stale_policy,  # type: ignore[arg-type]
                status=r.status,  # type: ignore[arg-type]
                pause_reason=r.pause_reason,
                attempts=r.attempts,
                max_attempts=r.max_attempts,
                execution_result=exec_res,
                error_code=r.error_code,
                error_message=r.error_message,
                executed_at=r.executed_at,
                cancelled_at=r.cancelled_at,
                created_at=r.created_at,
            )
        )
    return summaries


async def hydrate_scheduled_action_detail(
    session: AsyncSession,
    row: ScheduledAction,
) -> ScheduledActionDetailOut:
    summaries = await hydrate_scheduled_action_summaries(session, [row])
    summary = summaries[0]
    event_rows = list(
        (
            await session.exec(
                select(ScheduledActionEvent)
                .where(
                    ScheduledActionEvent.scheduled_action_id == row.id,
                    ScheduledActionEvent.recipient_user_id == row.owner_user_id,
                )
                .order_by(
                    ScheduledActionEvent.created_at.desc(),
                    ScheduledActionEvent.id.desc(),
                )
                .limit(50)
            )
        ).all()
    )
    events = [
        ScheduledActionEventOut(
            id=str(e.id),
            event_type=e.event_type,  # type: ignore[arg-type]
            edit_rev=e.edit_rev,
            from_status=e.from_status,  # type: ignore[arg-type]
            to_status=e.to_status,  # type: ignore[arg-type]
            detail=dict(e.detail or {}),
            created_at=e.created_at,
        )
        for e in event_rows
    ]
    return ScheduledActionDetailOut(
        **summary.model_dump(),
        events=events,
    )


# ------------------------------------------------------------------
# H5 REST & AI-Tools Read/Management Service (`core-scheduler-v3.md` §5)
# ------------------------------------------------------------------


class ScheduledActionService:
    """Owner-scoped read & management service for H5 REST and `/ai-tools/v2/*`."""

    def __init__(
        self,
        *,
        session_maker: Optional[Callable[[], AsyncSession]] = None,
        engine_client: Optional[MessagingEngineClient] = None,
        ai_client: Optional[AIEngineClient] = None,
        redis_client: Optional[redis.Redis] = None,
        nudge_sweep_cb: Optional[Callable[[], None]] = None,
    ) -> None:
        self._session_maker_override = session_maker
        self._engine = engine_client
        self._ai = ai_client
        self._redis = redis_client
        self._nudge_sweep_cb = nudge_sweep_cb

    def _open_session(self) -> AsyncSession:
        maker = self._session_maker_override or core_database.async_session_maker
        return maker()

    def _session_maker(self) -> Callable[[], AsyncSession]:
        return self._session_maker_override or core_database.async_session_maker

    def _require_slice1_enabled(self) -> None:
        if not settings.AI_SCHEDULER_SLICE1_ENABLED:
            raise AssistantProxyHTTPError(
                404,
                "feature_disabled",
                "Scheduled actions are not enabled.",
            )

    def _parse_schedule_uuid(self, raw_id: str) -> uuid.UUID:
        try:
            return uuid.UUID(raw_id.strip())
        except (ValueError, TypeError, AttributeError):
            raise AssistantProxyHTTPError(
                404, "scheduled_action_not_found", "Scheduled action not found"
            ) from None

    async def list_for_ai_tools(
        self,
        *,
        actor_id: str,
        org_id: int,
        status_filter: Optional[str] = None,
        activity_id: Optional[int] = None,
        limit: int = 50,
    ) -> ScheduledActionsListOut:
        """Read-only `GET /ai-tools/v2/orgs/{org_id}/scheduled-actions` (default `status=active`)."""
        self._require_slice1_enabled()
        clamped_limit = max(1, min(50, limit))
        statuses = _parse_status_filter(status_filter, default_mode="active")

        async with self._open_session() as session:
            actor = await session.get(User, actor_id)
            if actor is None or not actor.is_active:
                raise AuthorizationError("Actor is inactive or not authorized")
            await PermissionService.require(
                session, actor, POWER_ACTIVITY_READ_INTERNAL, org_id=org_id
            )
            return await self._query_list(
                session,
                owner_user_id=actor.id,
                org_id=org_id,
                statuses=statuses,
                activity_id=activity_id,
                limit=clamped_limit,
            )

    async def get_for_ai_tools(
        self,
        *,
        actor_id: str,
        org_id: int,
        scheduled_action_id: str,
    ) -> Optional[ScheduledActionDetailOut]:
        """Read-only `GET /ai-tools/v2/orgs/{org_id}/scheduled-actions/{id}`."""
        self._require_slice1_enabled()
        try:
            sched_uuid = uuid.UUID(scheduled_action_id.strip())
        except (ValueError, TypeError, AttributeError):
            return None

        async with self._open_session() as session:
            actor = await session.get(User, actor_id)
            if actor is None or not actor.is_active:
                raise AuthorizationError("Actor is inactive or not authorized")
            await PermissionService.require(
                session, actor, POWER_ACTIVITY_READ_INTERNAL, org_id=org_id
            )
            row = (
                await session.exec(
                    select(ScheduledAction).where(
                        ScheduledAction.id == sched_uuid,
                        ScheduledAction.org_id == org_id,
                        ScheduledAction.owner_user_id == actor.id,
                    )
                )
            ).first()
            if row is None:
                return None
            return await hydrate_scheduled_action_detail(session, row)

    async def _query_list(
        self,
        session: AsyncSession,
        *,
        owner_user_id: str,
        org_id: Optional[int],
        statuses: Optional[Sequence[str]],
        activity_id: Optional[int],
        limit: int,
    ) -> ScheduledActionsListOut:
        conds = [ScheduledAction.owner_user_id == owner_user_id]
        if org_id is not None:
            conds.append(ScheduledAction.org_id == org_id)
        if statuses:
            conds.append(ScheduledAction.status.in_(list(statuses)))
        if activity_id is not None:
            conds.append(ScheduledAction.linked_activity_id == activity_id)

        total = int(
            (
                await session.exec(
                    select(func.count(ScheduledAction.id)).where(*conds)
                )
            ).one()
        )
        active_first = sa.case(
            (ScheduledAction.status.in_(ACTIVE_SCHEDULE_STATUSES), 0),
            else_=1,
        )
        rows = list(
            (
                await session.exec(
                    select(ScheduledAction)
                    .where(*conds)
                    .order_by(
                        active_first.asc(),
                        ScheduledAction.run_at.asc().nullslast(),
                        ScheduledAction.updated_at.desc(),
                        ScheduledAction.id.asc(),
                    )
                    .limit(limit)
                )
            ).all()
        )
        items = await hydrate_scheduled_action_summaries(session, rows)
        return ScheduledActionsListOut(items=items, total=total)

    async def list_for_h5(
        self,
        *,
        caller: User,
        org_id: Optional[int] = None,
        status_filter: Optional[str] = None,
        activity_id: Optional[int] = None,
        limit: int = 50,
    ) -> ScheduledActionsListOut:
        self._require_slice1_enabled()
        clamped_limit = max(1, min(50, limit))
        statuses = _parse_status_filter(status_filter, default_mode="all")
        async with self._open_session() as session:
            if not await PermissionService.can(session, caller, POWER_PERSONAL_ASSISTANT_USE):
                raise AssistantProxyHTTPError(
                    403, "permission_denied", "Organizer access is no longer active"
                )
            return await self._query_list(
                session,
                owner_user_id=caller.id,
                org_id=org_id,
                statuses=statuses,
                activity_id=activity_id,
                limit=clamped_limit,
            )

    async def get_for_h5(
        self,
        *,
        caller: User,
        scheduled_action_id: str,
    ) -> ScheduledActionDetailOut:
        self._require_slice1_enabled()
        sched_uuid = self._parse_schedule_uuid(scheduled_action_id)
        async with self._open_session() as session:
            if not await PermissionService.can(session, caller, POWER_PERSONAL_ASSISTANT_USE):
                raise AssistantProxyHTTPError(
                    403, "permission_denied", "Organizer access is no longer active"
                )
            row = (
                await session.exec(
                    select(ScheduledAction).where(
                        ScheduledAction.id == sched_uuid,
                        ScheduledAction.owner_user_id == caller.id,
                    )
                )
            ).first()
            if row is None:
                raise AssistantProxyHTTPError(
                    404, "scheduled_action_not_found", "Scheduled action not found"
                )
            return await hydrate_scheduled_action_detail(session, row)

    async def _lock_target_for_h5_mutation(
        self,
        session: AsyncSession,
        *,
        sched_uuid: uuid.UUID,
        caller: User,
        extra_activity_id: Optional[int] = None,
        include_waiting_children: bool = False,
    ) -> tuple[ScheduledAction, list[ScheduledAction], dict[int, Activity]]:
        """Lock `activities (id ASC)` FIRST, then `scheduled_actions (chain_depth ASC, id ASC)`."""
        # Peek org & activity IDs without locks so we always acquire Activity FOR UPDATE first
        # strictly within the scheduled action's own org (never locking cross-org activities).
        peek = (
            await session.exec(
                select(
                    ScheduledAction.owner_user_id,
                    ScheduledAction.linked_activity_id,
                    ScheduledAction.org_id,
                ).where(ScheduledAction.id == sched_uuid)
            )
        ).first()
        if peek is None or peek[0] != caller.id:
            raise AssistantProxyHTTPError(
                404, "scheduled_action_not_found", "Scheduled action not found"
            )
        act_ids: list[int] = []
        if peek[1] is not None:
            act_ids.append(int(peek[1]))
        if extra_activity_id is not None:
            act_ids.append(int(extra_activity_id))

        locked_acts = await lock_activities_asc(session, act_ids, org_id=int(peek[2]))
        if include_waiting_children:
            locked_rows = await lock_scheduled_actions_and_waiting_children(
                session, [sched_uuid]
            )
            target = next((r for r in locked_rows if r.id == sched_uuid), None)
            children = [r for r in locked_rows if r.id != sched_uuid]
        else:
            target = (
                await session.exec(
                    select(ScheduledAction)
                    .where(ScheduledAction.id == sched_uuid)
                    .with_for_update()
                    .execution_options(populate_existing=True)
                )
            ).first()
            children = []
        if target is None or target.owner_user_id != caller.id:
            raise AssistantProxyHTTPError(
                404, "scheduled_action_not_found", "Scheduled action not found"
            )
        return target, children, locked_acts

    async def patch_for_h5(
        self,
        *,
        caller: User,
        scheduled_action_id: str,
        request: PatchScheduledActionRequest,
    ) -> ScheduledActionDetailOut:
        self._require_slice1_enabled()
        sched_uuid = self._parse_schedule_uuid(scheduled_action_id)
        extra_aid = (
            request.trigger.activity_id
            if isinstance(request.trigger, RelativeToEventTrigger)
            else None
        )
        async with self._open_session() as session:
            db_now: datetime = (
                await session.execute(sa.select(sa.func.statement_timestamp()))
            ).scalar_one()
            target, _, locked_acts = await self._lock_target_for_h5_mutation(
                session,
                sched_uuid=sched_uuid,
                caller=caller,
                extra_activity_id=extra_aid,
            )
            await apply_schedule_mutation_in_tx(
                session,
                row=target,
                actor=caller,
                mode="patch",
                expected_edit_rev=request.expected_edit_rev,
                trigger=request.trigger,
                delay_minutes=request.delay_minutes,
                updated_notice_title=request.updated_notice_title,
                updated_notice_text=request.updated_notice_text,
                fields_set=frozenset(request.model_fields_set),
                locked_activities=locked_acts,
                db_now=db_now,
            )
            await session.commit()
            await session.refresh(target)
            return await hydrate_scheduled_action_detail(session, target)

    async def resume_for_h5(
        self,
        *,
        caller: User,
        scheduled_action_id: str,
        request: ResumeScheduledActionRequest,
    ) -> ScheduledActionDetailOut:
        self._require_slice1_enabled()
        sched_uuid = self._parse_schedule_uuid(scheduled_action_id)
        extra_aid = (
            request.trigger.activity_id
            if isinstance(request.trigger, RelativeToEventTrigger)
            else None
        )
        async with self._open_session() as session:
            db_now: datetime = (
                await session.execute(sa.select(sa.func.statement_timestamp()))
            ).scalar_one()
            target, _, locked_acts = await self._lock_target_for_h5_mutation(
                session,
                sched_uuid=sched_uuid,
                caller=caller,
                extra_activity_id=extra_aid,
            )
            await apply_schedule_mutation_in_tx(
                session,
                row=target,
                actor=caller,
                mode="resume",
                expected_edit_rev=request.expected_edit_rev,
                trigger=request.trigger,
                updated_notice_title=request.updated_notice_title,
                updated_notice_text=request.updated_notice_text,
                fields_set=frozenset(request.model_fields_set),
                locked_activities=locked_acts,
                db_now=db_now,
            )
            await session.commit()
            await session.refresh(target)
            return await hydrate_scheduled_action_detail(session, target)

    async def cancel_for_h5(
        self,
        *,
        caller: User,
        scheduled_action_id: str,
        expected_edit_rev: int,
    ) -> ScheduledActionDetailOut:
        self._require_slice1_enabled()
        sched_uuid = self._parse_schedule_uuid(scheduled_action_id)
        async with self._open_session() as session:
            if not await PermissionService.can(session, caller, POWER_PERSONAL_ASSISTANT_USE):
                raise AssistantProxyHTTPError(
                    403, "permission_denied", "Organizer access is no longer active"
                )
            db_now: datetime = (
                await session.execute(sa.select(sa.func.statement_timestamp()))
            ).scalar_one()
            target, children, _ = await self._lock_target_for_h5_mutation(
                session,
                sched_uuid=sched_uuid,
                caller=caller,
                include_waiting_children=True,
            )
            await cancel_scheduled_action_in_tx(
                session,
                row=target,
                waiting_children=children,
                actor=caller,
                expected_edit_rev=expected_edit_rev,
                db_now=db_now,
            )
            await session.commit()
            await session.refresh(target)
            return await hydrate_scheduled_action_detail(session, target)

    async def run_now_for_h5(
        self,
        *,
        caller: User,
        scheduled_action_id: str,
        expected_edit_rev: int,
    ) -> ScheduledActionDetailOut:
        """Async `202 Accepted` run-now: sets `next_attempt_at = now()`, nudges sweep."""
        self._require_slice1_enabled()
        sched_uuid = self._parse_schedule_uuid(scheduled_action_id)
        async with self._open_session() as session:
            db_now: datetime = (
                await session.execute(sa.select(sa.func.statement_timestamp()))
            ).scalar_one()
            target, _, _ = await self._lock_target_for_h5_mutation(
                session,
                sched_uuid=sched_uuid,
                caller=caller,
            )
            inner_action = _parse_inner_schedulable_action(target)
            missing_auth = await _check_live_inner_authority(
                session, actor=caller, org_id=target.org_id, inner_action=inner_action
            )
            if missing_auth is not None:
                raise AssistantProxyHTTPError(
                    403,
                    "permission_denied",
                    f"Missing required organizer permission: {missing_auth}.",
                )
            if target.status == "paused_stale":
                raise AssistantProxyHTTPError(
                    409,
                    "schedule_paused_stale",
                    "This scheduled action is paused for review; resume it before running.",
                )
            if target.status == "running":
                raise AssistantProxyHTTPError(
                    409, "already_running", "Scheduled action is already executing."
                )
            if target.status == "waiting_parent":
                raise AssistantProxyHTTPError(
                    409,
                    "waiting_parent",
                    "This action is waiting for its parent scheduled action to finish first.",
                )
            if target.status != "pending":
                raise AssistantProxyHTTPError(
                    409,
                    "schedule_terminal",
                    f"Scheduled action is already '{target.status}'.",
                )
            if target.edit_rev != expected_edit_rev:
                raise AssistantProxyHTTPError(
                    409,
                    "stale_scheduled_action",
                    "This scheduled action was updated elsewhere. Refresh and try again.",
                )

            target.next_attempt_at = db_now
            target.updated_at = db_now
            session.add(target)
            await session.commit()
            await session.refresh(target)
            detail = await hydrate_scheduled_action_detail(session, target)

        if self._nudge_sweep_cb is not None:
            self._nudge_sweep_cb()
        else:
            _nudge_due_sweep(
                session_maker=self._session_maker(),
                engine_client=self._engine,
                ai_client=self._ai,
                redis_client=self._redis,
            )
        return detail


_nudge_task: Optional[asyncio.Task[Any]] = None


def _nudge_due_sweep(
    *,
    session_maker: Optional[Callable[[], AsyncSession]] = None,
    engine_client: Optional[MessagingEngineClient] = None,
    ai_client: Optional[AIEngineClient] = None,
    redis_client: Optional[redis.Redis] = None,
) -> None:
    """Best-effort fire-and-forget nudge so `run-now` executes without waiting 15s."""
    global _nudge_task
    maker = session_maker or core_database.async_session_maker
    bind = getattr(maker, "kw", {}).get("bind")
    if bind is not None and not hasattr(bind, "connect"):
        # Single-connection savepoint fixture (e.g. pytest `db_session`): do not spawn a
        # concurrent coroutine against the caller's single AsyncConnection.
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    if _nudge_task is not None and not _nudge_task.done():
        return

    async def _runner() -> None:
        try:
            await sweep_due_scheduled_actions(
                session_maker=maker,
                engine_client=engine_client,
                ai_client=ai_client,
                redis_client=redis_client,
                max_per_tick=5,
            )
        except Exception:
            logger.exception("Background run-now scheduled action sweep nudge failed")

    _nudge_task = loop.create_task(_runner())


# ------------------------------------------------------------------
# Durable 1-Row `FOR UPDATE SKIP LOCKED` Sweep & Execution Engine
# ------------------------------------------------------------------


def _exec_backoff_delta(attempts: int) -> timedelta:
    idx = max(0, min(attempts - 1, len(_EXEC_BACKOFF_SECONDS) - 1))
    return timedelta(seconds=_EXEC_BACKOFF_SECONDS[idx])


def _dm_notify_backoff_delta(attempts: int) -> timedelta:
    idx = max(0, min(attempts - 1, len(_DM_NOTIFY_BACKOFF_SECONDS) - 1))
    return timedelta(seconds=_DM_NOTIFY_BACKOFF_SECONDS[idx])


def _arm_waiting_children_in_tx(
    session: AsyncSession,
    *,
    parent: ScheduledAction,
    children: Sequence[ScheduledAction],
    db_now: datetime,
) -> None:
    for child in children:
        if child.depends_on_schedule_id != parent.id or child.status != "waiting_parent":
            continue
        child.status = "pending"
        child.run_at = db_now + timedelta(minutes=child.delay_minutes)
        child.next_attempt_at = None
        child.updated_at = db_now
        session.add(child)
        lbl = format_campus_local_label(child.run_at, child.display_timezone)
        _append_lifecycle_events(
            session,
            row=child,
            event_type="resumed",
            from_status="waiting_parent",
            to_status="pending",
            actor_user_id=None,
            now_utc=db_now,
            notify_dm=False,
            headline=f"Armed: {child.title}",
            body=(
                f"Parent '{parent.title}' finished; scheduled for {lbl}."
                if lbl
                else f"Parent '{parent.title}' finished; armed for execution."
            ),
            severity="info",
        )


def _cascade_cancel_waiting_children_in_tx(
    session: AsyncSession,
    *,
    parent: ScheduledAction,
    children: Sequence[ScheduledAction],
    db_now: datetime,
    error_code: str,
    reason_text: str,
) -> None:
    for child in children:
        if child.depends_on_schedule_id != parent.id or child.status != "waiting_parent":
            continue
        child.status = "cancelled"
        child.cancelled_at = db_now
        child.cancelled_by_user_id = None
        child.pause_reason = None
        child.next_attempt_at = None
        child.error_code = error_code[:64]
        child.error_message = reason_text[:500]
        child.updated_at = db_now
        session.add(child)
        _append_lifecycle_events(
            session,
            row=child,
            event_type="cancelled",
            from_status="waiting_parent",
            to_status="cancelled",
            actor_user_id=None,
            now_utc=db_now,
            notify_dm=True,
            headline=f"Cancelled: {child.title}",
            body=reason_text,
            severity="warning",
            error_code=error_code,
        )


def _build_partial_delivery_exhausted_result(
    row: Any,
    *,
    remaining_error_code: str = "max_attempts_exceeded",
    remaining_error_message: str = "Maximum retry attempts exceeded before delivering to this group.",
) -> ProposalExecutionResultOut:
    dp = row.delivery_progress or {}
    delivered_map: dict[str, Any] = dict(dp.get("delivered_items") or {})
    delivered_cids: list[str] = list(dp.get("delivered_cids") or [])
    saved_kb_gids: list[str] = list(dp.get("saved_kb_gids") or [])
    kb_ids = [int(i) for i in (dp.get("knowledge_item_ids") or []) if isinstance(i, int)]
    closed_conflicts = [
        int(i) for i in (dp.get("closed_conflict_ids") or []) if isinstance(i, int)
    ]

    delivered_groups: list[GroupDeliveryItemOut] = []
    failed_groups: list[GroupDeliveryErrorOut] = []

    if row.action_type == "post_group_notice":
        for cid in delivered_cids:
            raw_item = delivered_map.get(cid)
            if isinstance(raw_item, dict):
                delivered_groups.append(GroupDeliveryItemOut.model_validate(raw_item))
            else:
                delivered_groups.append(
                    GroupDeliveryItemOut(group_id="", conversation_id=cid, name=cid)
                )
        target_cids = list(row.action_payload.get("conversation_ids") or [])
        for cid in target_cids:
            if cid not in delivered_cids:
                failed_groups.append(
                    GroupDeliveryErrorOut(
                        group_id="",
                        conversation_id=cid,
                        name=cid,
                        error_code=remaining_error_code,
                        error=remaining_error_message,
                    )
                )
        summary = (
            f"Delivered to {len(delivered_groups)} group(s); "
            f"{len(failed_groups)} remaining target(s) did not complete ({remaining_error_code})."
        )
    else:
        for gid in saved_kb_gids:
            raw_item = delivered_map.get(gid)
            if isinstance(raw_item, dict):
                delivered_groups.append(GroupDeliveryItemOut.model_validate(raw_item))
            else:
                delivered_groups.append(
                    GroupDeliveryItemOut(
                        group_id=gid,
                        conversation_id="",
                        name=gid,
                        knowledge_saved=True,
                    )
                )
        if row.action_type == "add_group_knowledge":
            target_gids = [str(g) for g in (row.action_payload.get("group_ids") or [])]
        else:
            single_gid = row.action_payload.get("group_id")
            target_gids = [str(single_gid)] if single_gid else []
        for gid in target_gids:
            if gid not in saved_kb_gids:
                failed_groups.append(
                    GroupDeliveryErrorOut(
                        group_id=gid,
                        conversation_id="",
                        name=gid,
                        error_code=remaining_error_code,
                        error=remaining_error_message,
                    )
                )
        summary = (
            f"Updated group knowledge on {len(delivered_groups)} group(s); "
            f"{len(failed_groups)} remaining target(s) did not complete ({remaining_error_code})."
        )

    return ProposalExecutionResultOut(
        summary=summary,
        delivered_groups=delivered_groups,
        failed_groups=failed_groups,
        knowledge_item_ids=kb_ids,
        closed_conflict_ids=closed_conflicts,
    )


async def _claim_one_due_or_expired(
    *,
    session_maker: Callable[[], AsyncSession],
    redis_client: Optional[redis.Redis],
    ai_client: Optional[AIEngineClient],
) -> tuple[Optional[tuple[uuid.UUID, uuid.UUID]], Optional[str]]:
    """TX 1: Claim 1 due or expired-lease row via separate partial-index `SKIP LOCKED` queries.

    Returns `(claimed_pair=(sched_id, lease_token), outcome_tag)` where `outcome_tag` is set
    when TX 1 finalized an already-exhausted (`attempts >= max_attempts`) row directly.
    """
    post_publish_effect: Optional[Any] = None
    finalized_tag: Optional[str] = None

    async with session_maker() as session:
        db_now: datetime = (
            await session.execute(sa.select(sa.func.statement_timestamp()))
        ).scalar_one()

        # Query A (`idx_sa_due`)
        due_row = (
            await session.exec(
                select(ScheduledAction)
                .where(
                    ScheduledAction.status == "pending",
                    sa.func.coalesce(
                        ScheduledAction.next_attempt_at, ScheduledAction.run_at
                    )
                    <= db_now,
                )
                .order_by(
                    sa.func.coalesce(
                        ScheduledAction.next_attempt_at, ScheduledAction.run_at
                    ).asc(),
                    ScheduledAction.id.asc(),
                )
                .limit(1)
                .with_for_update(skip_locked=True)
            )
        ).first()

        # Query B (`idx_sa_expired_lease`) when Query A found nothing
        if due_row is None:
            due_row = (
                await session.exec(
                    select(ScheduledAction)
                    .where(
                        ScheduledAction.status == "running",
                        ScheduledAction.leased_until <= db_now,
                    )
                    .order_by(
                        ScheduledAction.leased_until.asc(),
                        ScheduledAction.id.asc(),
                    )
                    .limit(1)
                    .with_for_update(skip_locked=True)
                )
            ).first()

        if due_row is None:
            await session.rollback()
            return None, None

        # Exhausted attempts check BEFORE incrementing `attempts` (satisfies `ck_sa_attempts_bounds`)
        if due_row.attempts >= due_row.max_attempts:
            children = list(
                (
                    await session.exec(
                        select(ScheduledAction)
                        .where(
                            ScheduledAction.depends_on_schedule_id == due_row.id,
                            ScheduledAction.status == "waiting_parent",
                        )
                        .order_by(ScheduledAction.chain_depth.asc(), ScheduledAction.id.asc())
                        .with_for_update()
                    )
                ).all()
            )
            prev_status = due_row.status
            dp = dict(due_row.delivery_progress or {})

            if dp.get("db_committed") is True:
                # Case 1: Activity published in TX 2, group create exhausted
                eff_data = dp.get("published_effect")
                aid = (
                    int(eff_data["activity_id"])
                    if isinstance(eff_data, dict) and "activity_id" in eff_data
                    else due_row.linked_activity_id
                )
                res_out = ProposalExecutionResultOut(
                    summary=f"Published activity (creating the activity group failed after max attempts).",
                    activity_id=aid,
                    activity_status=ActivityStatus.PUBLISHED.value,
                    group_conversation_id=None,
                )
                due_row.status = "succeeded"
                due_row.executed_at = db_now
                due_row.lease_token = None
                due_row.leased_until = None
                due_row.next_attempt_at = None
                due_row.execution_result = res_out.model_dump(mode="json")
                due_row.error_code = "group_create_failed"
                due_row.error_message = "Activity published, but creating the activity group failed."
                due_row.updated_at = db_now
                session.add(due_row)
                _arm_waiting_children_in_tx(
                    session, parent=due_row, children=children, db_now=db_now
                )
                _append_lifecycle_events(
                    session,
                    row=due_row,
                    event_type="succeeded",
                    from_status=prev_status,
                    to_status="succeeded",
                    actor_user_id=None,
                    now_utc=db_now,
                    notify_dm=True,
                    headline=f"Published with warning: {due_row.title}",
                    body="Activity published, but creating the activity group failed.",
                    severity="warning",
                    error_code="group_create_failed",
                )
                if isinstance(eff_data, dict):
                    post_publish_effect = _deserialize_published_effect(eff_data)
                finalized_tag = "succeeded_warning"
            elif dp.get("delivered_cids") or dp.get("saved_kb_gids"):
                # Case 2: Partial external delivery already succeeded
                res_out = _build_partial_delivery_exhausted_result(due_row)
                due_row.status = "succeeded"
                due_row.executed_at = db_now
                due_row.lease_token = None
                due_row.leased_until = None
                due_row.next_attempt_at = None
                due_row.execution_result = res_out.model_dump(mode="json")
                due_row.error_code = "max_attempts_exceeded"
                due_row.error_message = res_out.summary[:500]
                due_row.updated_at = db_now
                session.add(due_row)
                _arm_waiting_children_in_tx(
                    session, parent=due_row, children=children, db_now=db_now
                )
                _append_lifecycle_events(
                    session,
                    row=due_row,
                    event_type="succeeded",
                    from_status=prev_status,
                    to_status="succeeded",
                    actor_user_id=None,
                    now_utc=db_now,
                    notify_dm=True,
                    headline=f"Partially delivered: {due_row.title}",
                    body=res_out.summary,
                    severity="warning",
                    error_code="max_attempts_exceeded",
                )
                finalized_tag = "succeeded_partial"
            else:
                # Case 3: Zero progress -> failed + cascade-cancel waiting children
                due_row.status = "failed"
                due_row.executed_at = db_now
                due_row.lease_token = None
                due_row.leased_until = None
                due_row.next_attempt_at = None
                due_row.error_code = "max_attempts_exceeded"
                due_row.error_message = "Scheduled action failed after maximum retry attempts."
                due_row.updated_at = db_now
                session.add(due_row)
                _append_lifecycle_events(
                    session,
                    row=due_row,
                    event_type="failed",
                    from_status=prev_status,
                    to_status="failed",
                    actor_user_id=None,
                    now_utc=db_now,
                    notify_dm=True,
                    headline=f"Failed: {due_row.title}",
                    body=f"Scheduled action '{due_row.title}' failed after maximum retry attempts.",
                    severity="error",
                    error_code="max_attempts_exceeded",
                )
                _cascade_cancel_waiting_children_in_tx(
                    session,
                    parent=due_row,
                    children=children,
                    db_now=db_now,
                    error_code="parent_failed",
                    reason_text=f"Cancelled because parent '{due_row.title}' failed.",
                )
                finalized_tag = "failed"

            await session.commit()
            should_run_post_publish = post_publish_effect is not None
        else:
            # Claim row with fresh fencing lease + immutable `attempted` lifecycle audit row
            prev_claim_status = due_row.status
            token = uuid.uuid4()
            due_row.attempts += 1
            due_row.status = "running"
            due_row.lease_token = token
            due_row.leased_until = db_now + timedelta(seconds=LEASE_DURATION_SECONDS)
            due_row.next_attempt_at = None
            due_row.updated_at = db_now
            session.add(due_row)
            _append_lifecycle_events(
                session,
                row=due_row,
                event_type="attempted",
                from_status=prev_claim_status,
                to_status="running",
                actor_user_id=None,
                now_utc=db_now,
                notify_dm=False,
                headline=f"Attempt {due_row.attempts}: {due_row.title}",
                body=f"Execution attempt {due_row.attempts} of {due_row.max_attempts} started.",
                severity="info",
            )
            sched_id = due_row.id
            await session.commit()
            return (sched_id, token), None

    # Session is now completely closed before running post-commit publish effects.
    if should_run_post_publish and post_publish_effect is not None:
        await run_publish_non_group_effects(
            post_publish_effect,
            redis_client=redis_client,
            session_maker=session_maker,
            ai_client=ai_client,
        )
    return None, finalized_tag


async def _fenced_finalize_terminal_or_retry(
    *,
    session_maker: Callable[[], AsyncSession],
    sched_id: uuid.UUID,
    lease_token: uuid.UUID,
    target_status: Literal["pending", "paused_stale", "succeeded", "failed", "cancelled"],
    delivery_progress: Optional[dict[str, Any]] = None,
    execution_result: Optional[ProposalExecutionResultOut] = None,
    error_code: Optional[str] = None,
    error_message: Optional[str] = None,
    pause_reason: Optional[str] = None,
    backoff_seconds: Optional[int] = None,
    headline: Optional[str] = None,
    body: Optional[str] = None,
    severity: Literal["info", "success", "warning", "error"] = "info",
    owner_suggestions: Optional[Sequence[Mapping[str, str]]] = None,
) -> bool:
    """Fenced TX3 finalize locking `scheduled_actions` in `(chain_depth ASC, id ASC)`."""
    async with session_maker() as session:
        db_now: datetime = (
            await session.execute(sa.select(sa.func.statement_timestamp()))
        ).scalar_one()
        locked = await lock_scheduled_actions_and_waiting_children(session, [sched_id])
        row = next((r for r in locked if r.id == sched_id), None)
        if row is None or row.status != "running" or row.lease_token != lease_token:
            await session.rollback()
            return False
        children = [r for r in locked if r.id != sched_id]

        if delivery_progress is not None:
            row.delivery_progress = dict(delivery_progress)

        row.lease_token = None
        row.leased_until = None
        row.updated_at = db_now

        if target_status == "pending":
            row.status = "pending"
            row.next_attempt_at = (
                db_now + timedelta(seconds=backoff_seconds)
                if backoff_seconds is not None
                else db_now + _exec_backoff_delta(row.attempts)
            )
            if error_code is not None:
                row.error_code = error_code[:64]
            if error_message is not None:
                row.error_message = error_message[:500]
            session.add(row)
            await session.commit()
            return True

        row.next_attempt_at = None
        row.status = target_status
        if target_status == "paused_stale":
            row.pause_reason = pause_reason or "activity_changed"
            row.error_code = error_code[:64] if error_code else None
            row.error_message = error_message[:500] if error_message else None
            session.add(row)
            _append_lifecycle_events(
                session,
                row=row,
                event_type="paused_stale",
                from_status="running",
                to_status="paused_stale",
                actor_user_id=None,
                now_utc=db_now,
                notify_dm=True,
                headline=headline or f"Paused: {row.title}",
                body=body or (error_message or "Activity changed; paused for review."),
                severity="warning",
                owner_suggestions=owner_suggestions or _pause_suggestions(row),
                pause_reason=row.pause_reason,
            )
        elif target_status == "cancelled":
            row.cancelled_at = db_now
            row.cancelled_by_user_id = None
            row.pause_reason = None
            row.error_code = error_code[:64] if error_code else "activity_cancelled"
            row.error_message = error_message[:500] if error_message else "Activity was cancelled."
            session.add(row)
            _append_lifecycle_events(
                session,
                row=row,
                event_type="cancelled",
                from_status="running",
                to_status="cancelled",
                actor_user_id=None,
                now_utc=db_now,
                notify_dm=True,
                headline=headline or f"Cancelled: {row.title}",
                body=body or (row.error_message or "Scheduled action cancelled."),
                severity="warning",
                error_code=row.error_code,
            )
            _cascade_cancel_waiting_children_in_tx(
                session,
                parent=row,
                children=children,
                db_now=db_now,
                error_code=row.error_code or "parent_cancelled",
                reason_text=f"Cancelled because parent '{row.title}' was cancelled.",
            )
        elif target_status == "succeeded":
            row.executed_at = db_now
            row.pause_reason = None
            row.execution_result = (
                execution_result.model_dump(mode="json")
                if execution_result is not None
                else row.execution_result
            )
            row.error_code = error_code[:64] if error_code else None
            row.error_message = error_message[:500] if error_message else None
            session.add(row)
            _arm_waiting_children_in_tx(
                session, parent=row, children=children, db_now=db_now
            )
            _append_lifecycle_events(
                session,
                row=row,
                event_type="succeeded",
                from_status="running",
                to_status="succeeded",
                actor_user_id=None,
                now_utc=db_now,
                notify_dm=True,
                headline=headline or f"Completed: {row.title}",
                body=body or (
                    execution_result.summary if execution_result else f"Completed '{row.title}'."
                ),
                severity=severity,
                error_code=row.error_code,
            )
        else:
            # failed
            row.executed_at = db_now
            row.pause_reason = None
            if execution_result is not None:
                row.execution_result = execution_result.model_dump(mode="json")
            row.error_code = error_code[:64] if error_code else "execution_failed"
            row.error_message = error_message[:500] if error_message else "Scheduled action failed."
            session.add(row)
            _append_lifecycle_events(
                session,
                row=row,
                event_type="failed",
                from_status="running",
                to_status="failed",
                actor_user_id=None,
                now_utc=db_now,
                notify_dm=True,
                headline=headline or f"Failed: {row.title}",
                body=body or (row.error_message or f"Failed to execute '{row.title}'."),
                severity="error",
                error_code=row.error_code,
            )
            _cascade_cancel_waiting_children_in_tx(
                session,
                parent=row,
                children=children,
                db_now=db_now,
                error_code="parent_failed",
                reason_text=f"Cancelled because parent '{row.title}' failed.",
            )

        await session.commit()
        return True


async def _finish_publish_group_step(
    *,
    session_maker: Callable[[], AsyncSession],
    sched_id: uuid.UUID,
    lease_token: uuid.UUID,
    owner_user: User,
    published_effect: Any,
    attempts: int,
    max_attempts: int,
    delivery_progress: dict[str, Any],
    engine_client: Optional[MessagingEngineClient],
    ai_client: Optional[AIEngineClient],
    redis_client: Optional[redis.Redis],
) -> str:
    """Execute idempotent `ensure_activity_group_created` outside DB TX, finalize TX 3, and run push once."""
    outcome = await ensure_activity_group_created(
        owner_user,
        published_effect,
        engine_client=engine_client,
        session_maker=session_maker,
        ai_client=ai_client,
    )
    if outcome.status == "created":
        new_dp = {
            **delivery_progress,
            "db_committed": True,
            "group_created": True,
            "group_conversation_id": outcome.conversation_id,
        }
        res_out = ProposalExecutionResultOut(
            summary=f"Published {published_effect.title} and created the activity group.",
            activity_id=int(published_effect.activity_id),
            activity_status=ActivityStatus.PUBLISHED.value,
            group_conversation_id=outcome.conversation_id,
        )
        committed = await _fenced_finalize_terminal_or_retry(
            session_maker=session_maker,
            sched_id=sched_id,
            lease_token=lease_token,
            target_status="succeeded",
            delivery_progress=new_dp,
            execution_result=res_out,
            headline=f"Published: {published_effect.title}",
            body=res_out.summary,
            severity="success",
        )
        if committed:
            await run_publish_non_group_effects(
                published_effect,
                redis_client=redis_client,
                session_maker=session_maker,
                ai_client=ai_client,
            )
        return "succeeded"

    if outcome.status == "transient_error" and attempts < max_attempts:
        await _fenced_finalize_terminal_or_retry(
            session_maker=session_maker,
            sched_id=sched_id,
            lease_token=lease_token,
            target_status="pending",
            delivery_progress=delivery_progress,
            error_code="group_create_transient",
            error_message=outcome.error or "Transient error creating activity group.",
        )
        return "retried"

    # Permanent error, disabled, or max attempts exhausted: activity IS published!
    res_out = ProposalExecutionResultOut(
        summary=f"Published {published_effect.title}, but creating the activity group failed.",
        activity_id=int(published_effect.activity_id),
        activity_status=ActivityStatus.PUBLISHED.value,
        group_conversation_id=None,
    )
    committed = await _fenced_finalize_terminal_or_retry(
        session_maker=session_maker,
        sched_id=sched_id,
        lease_token=lease_token,
        target_status="succeeded",
        delivery_progress={**delivery_progress, "db_committed": True, "group_created": False},
        execution_result=res_out,
        error_code="group_create_failed",
        error_message="Activity published, but creating the activity group failed.",
        headline=f"Published with warning: {published_effect.title}",
        body="Activity published, but creating the activity group failed.",
        severity="warning",
    )
    if committed:
        await run_publish_non_group_effects(
            published_effect,
            redis_client=redis_client,
            session_maker=session_maker,
            ai_client=ai_client,
        )
    return "succeeded_warning"


async def _execute_claimed_core_db_action(
    *,
    session_maker: Callable[[], AsyncSession],
    sched_id: uuid.UUID,
    lease_token: uuid.UUID,
    sched_snapshot: SimpleNamespace,
    inner_action: SchedulableAction,
    engine_client: Optional[MessagingEngineClient],
    ai_client: Optional[AIEngineClient],
    redis_client: Optional[redis.Redis],
) -> str:
    """Execute one claimed Core-DB scheduled action with strict lock order & atomic TX2 finalize."""
    from app.services.personal_assistant_executor import (
        ProposalExecutionError,
        execute_single_core_db_action_in_tx,
    )

    # Crash-recovery resume for publish_activity(create_group=True) when TX 2 already committed!
    if (
        isinstance(inner_action, PublishActivityAction)
        and sched_snapshot.delivery_progress.get("db_committed") is True
    ):
        async with session_maker() as session:
            owner_user = await session.get(User, sched_snapshot.owner_user_id)
            if owner_user is not None:
                session.expunge(owner_user)
            eff_data = sched_snapshot.delivery_progress.get("published_effect")
            if isinstance(eff_data, dict):
                pub_eff = _deserialize_published_effect(eff_data)
            else:
                act = await session.get(Activity, inner_action.activity_id)
                assert act is not None and act.id is not None
                pub_eff = SimpleNamespace(
                    activity_id=act.id,
                    kind="published",
                    reason="activity_published",
                    create_group=True,
                    title=act.title,
                    description=act.description,
                    org_id=act.org_id,
                    entry_mode=(
                        act.entry_mode.value
                        if hasattr(act.entry_mode, "value")
                        else str(act.entry_mode)
                    ),
                    start_date=act.start_date,
                    registration_close=act.registration_close,
                    is_priority_activity=act.is_priority_activity,
                )
        if owner_user is None:
            await _fenced_finalize_terminal_or_retry(
                session_maker=session_maker,
                sched_id=sched_id,
                lease_token=lease_token,
                target_status="failed",
                error_code="permission_denied",
                error_message="Organizer account is no longer available.",
            )
            return "failed"
        return await _finish_publish_group_step(
            session_maker=session_maker,
            sched_id=sched_id,
            lease_token=lease_token,
            owner_user=owner_user,
            published_effect=pub_eff,
            attempts=sched_snapshot.attempts,
            max_attempts=sched_snapshot.max_attempts,
            delivery_progress=dict(sched_snapshot.delivery_progress),
            engine_client=engine_client,
            ai_client=ai_client,
            redis_client=redis_client,
        )

    # Normal TX 2: lock activities (id ASC) FIRST -> verify -> execute -> fence scheduled_actions SECOND
    target_aid = getattr(inner_action, "activity_id", None)
    post_effects: list[Any] = []
    defer_publish_group_effect: Optional[Any] = None
    defer_owner_user: Optional[User] = None
    defer_dp: Optional[dict[str, Any]] = None
    exec_error: Optional[ProposalExecutionError] = None
    outcome_tag = "succeeded"

    async with session_maker() as session:
        db_now: datetime = (
            await session.execute(sa.select(sa.func.statement_timestamp()))
        ).scalar_one()

        # 1. Lock referenced activity FIRST
        locked_acts = (
            await lock_activities_asc(session, [int(target_aid)])
            if isinstance(target_aid, int)
            else {}
        )
        owner_user = await session.get(User, sched_snapshot.owner_user_id)
        if owner_user is None or not owner_user.is_active:
            await session.rollback()
            await _fenced_finalize_terminal_or_retry(
                session_maker=session_maker,
                sched_id=sched_id,
                lease_token=lease_token,
                target_status="failed",
                error_code="permission_denied",
                error_message="Organizer account is no longer active.",
            )
            return "failed"

        missing_auth = await _check_live_inner_authority(
            session,
            actor=owner_user,
            org_id=sched_snapshot.org_id,
            inner_action=inner_action,
        )
        if missing_auth is not None:
            await session.rollback()
            await _fenced_finalize_terminal_or_retry(
                session_maker=session_maker,
                sched_id=sched_id,
                lease_token=lease_token,
                target_status="failed",
                error_code="permission_denied",
                error_message=f"Organizer no longer holds required permission: {missing_auth}.",
            )
            return "failed"

        if isinstance(target_aid, int):
            act = locked_acts.get(int(target_aid))
            if act is None or act.org_id != sched_snapshot.org_id:
                await session.rollback()
                await _fenced_finalize_terminal_or_retry(
                    session_maker=session_maker,
                    sched_id=sched_id,
                    lease_token=lease_token,
                    target_status="failed",
                    error_code="activity_not_found",
                    error_message=f"Activity {target_aid} no longer exists in this organization.",
                )
                return "failed"
            if act.status == ActivityStatus.CANCELLED:
                await session.rollback()
                await _fenced_finalize_terminal_or_retry(
                    session_maker=session_maker,
                    sched_id=sched_id,
                    lease_token=lease_token,
                    target_status="cancelled",
                    error_code="activity_cancelled",
                    error_message=f"Activity '{act.title}' was cancelled.",
                )
                return "cancelled"
            if act.registration_mode == "TEAM":
                await session.rollback()
                await _fenced_finalize_terminal_or_retry(
                    session_maker=session_maker,
                    sched_id=sched_id,
                    lease_token=lease_token,
                    target_status="failed",
                    error_code="team_mode_unsupported",
                    error_message="TEAM mode activities are not supported by scheduled actions.",
                )
                return "failed"

            if sched_snapshot.expected_activity_version is not None:
                assert act.id is not None
                sess_rows = await get_eligible_sessions(
                    session, act.id, include_cancelled=True
                )
                live_ver = compute_activity_version(act, sess_rows)
                if live_ver != sched_snapshot.expected_activity_version:
                    await session.rollback()
                    headline, body = _pause_notification_copy(
                        sched_snapshot,  # type: ignore[arg-type]
                        activity_title=act.title,
                        pause_reason="activity_changed",
                    )
                    await _fenced_finalize_terminal_or_retry(
                        session_maker=session_maker,
                        sched_id=sched_id,
                        lease_token=lease_token,
                        target_status="paused_stale",
                        pause_reason="activity_changed",
                        headline=headline,
                        body=body,
                    )
                    return "paused_stale"

        # 2. Execute flush-only Core-DB action inside TX 2
        try:
            result_out, effects = await execute_single_core_db_action_in_tx(
                session,
                caller=owner_user,
                org_id=sched_snapshot.org_id,
                action=inner_action,
                locked_activities=locked_acts,
                db_now=db_now,
                exclude_schedule_id=sched_id,
            )
        except ProposalExecutionError as exc:
            exec_error = exc
            await session.rollback()
        else:
            # 3. Fence-lock `scheduled_actions` SECOND (`chain_depth ASC, id ASC`)
            locked_scheds = await lock_scheduled_actions_and_waiting_children(
                session, [sched_id]
            )
            sched_row = next((r for r in locked_scheds if r.id == sched_id), None)
            if (
                sched_row is None
                or sched_row.status != "running"
                or sched_row.lease_token != lease_token
            ):
                await session.rollback()
                return "fenced_out"
            waiting_children = [r for r in locked_scheds if r.id != sched_id]

            needs_group_create = (
                isinstance(inner_action, PublishActivityAction)
                and inner_action.create_group
                and settings.MESSAGING_ENABLED
            )
            if needs_group_create:
                pub_eff = next((e for e in effects if e.kind == "published"), None)
                assert pub_eff is not None
                new_dp = {
                    **dict(sched_row.delivery_progress or {}),
                    "db_committed": True,
                    "group_created": False,
                    "published_effect": _serialize_published_effect(pub_eff),
                }
                sched_row.delivery_progress = new_dp
                sched_row.leased_until = db_now + timedelta(seconds=LEASE_DURATION_SECONDS)
                sched_row.updated_at = db_now
                session.add(sched_row)
                session.expunge(owner_user)
                await session.commit()
                defer_publish_group_effect = pub_eff
                defer_owner_user = owner_user
                defer_dp = new_dp
            else:
                # Atomic TX2 finalize: ZERO post-TX2 crash/re-run window!
                sched_row.status = "succeeded"
                sched_row.executed_at = db_now
                sched_row.lease_token = None
                sched_row.leased_until = None
                sched_row.next_attempt_at = None
                sched_row.execution_result = result_out.model_dump(mode="json")
                sched_row.error_code = None
                sched_row.error_message = None
                sched_row.updated_at = db_now
                session.add(sched_row)
                _arm_waiting_children_in_tx(
                    session,
                    parent=sched_row,
                    children=waiting_children,
                    db_now=db_now,
                )
                _append_lifecycle_events(
                    session,
                    row=sched_row,
                    event_type="succeeded",
                    from_status="running",
                    to_status="succeeded",
                    actor_user_id=None,
                    now_utc=db_now,
                    notify_dm=True,
                    headline=f"Completed: {sched_row.title}",
                    body=result_out.summary,
                    severity="success",
                )
                await session.commit()
                post_effects = list(effects)

    if exec_error is not None:
        await _fenced_finalize_terminal_or_retry(
            session_maker=session_maker,
            sched_id=sched_id,
            lease_token=lease_token,
            target_status="failed",
            error_code=exec_error.code,
            error_message=exec_error.message,
        )
        return "failed"

    if defer_publish_group_effect is not None and defer_owner_user is not None:
        assert defer_dp is not None
        return await _finish_publish_group_step(
            session_maker=session_maker,
            sched_id=sched_id,
            lease_token=lease_token,
            owner_user=defer_owner_user,
            published_effect=defer_publish_group_effect,
            attempts=sched_snapshot.attempts,
            max_attempts=sched_snapshot.max_attempts,
            delivery_progress=defer_dp,
            engine_client=engine_client,
            ai_client=ai_client,
            redis_client=redis_client,
        )

    # Best-effort post-commit effects after TX 2 committed!
    for eff in post_effects:
        if eff.kind == "published":
            await run_publish_non_group_effects(
                eff,
                redis_client=redis_client,
                session_maker=session_maker,
                ai_client=ai_client,
            )
        elif eff.kind == "live_updated":
            await run_live_updated_post_effects(
                eff,
                redis_client=redis_client,
                session_maker=session_maker,
                ai_client=ai_client,
            )
    return outcome_tag


async def _execute_claimed_external_action(
    *,
    session_maker: Callable[[], AsyncSession],
    sched_id: uuid.UUID,
    lease_token: uuid.UUID,
    sched_snapshot: SimpleNamespace,
    inner_action: SchedulableAction,
    engine_client: Optional[MessagingEngineClient],
    ai_client: Optional[AIEngineClient],
) -> str:
    """Execute one claimed external action (`post_group_notice` / `*_group_knowledge`) with ZERO DB TX across HTTP."""
    from app.services.personal_assistant_executor import (
        _build_org_notice_metadata,
        _derive_notice_knowledge,
        _fetch_conversation_members_bounded,
        _parse_json_error,
    )

    dp: dict[str, Any] = dict(sched_snapshot.delivery_progress or {})
    prior_delivered_cids: list[str] = list(dp.get("delivered_cids") or [])
    prior_saved_kb_gids: list[str] = list(dp.get("saved_kb_gids") or [])
    prior_delivered_items: dict[str, dict[str, Any]] = dict(dp.get("delivered_items") or {})
    prior_kb_ids: list[int] = [
        int(i) for i in (dp.get("knowledge_item_ids") or []) if isinstance(i, int)
    ]
    prior_closed_conflict_ids: list[int] = [
        int(i) for i in (dp.get("closed_conflict_ids") or []) if isinstance(i, int)
    ]
    has_prior_external_progress = bool(prior_delivered_cids or prior_saved_kb_gids)

    def _prior_result_or_none(err_code: str, err_msg: str) -> Optional[ProposalExecutionResultOut]:
        if not has_prior_external_progress:
            return None
        return _build_partial_delivery_exhausted_result(
            sched_snapshot,
            remaining_error_code=err_code,
            remaining_error_message=err_msg,
        )

    # --------------------------------------------------------------
    # Step 2a: Short read TX (closed completely BEFORE any HTTP!)
    # --------------------------------------------------------------
    org_name = ""
    groups_by_cid: dict[str, SimpleNamespace] = {}
    groups_by_gid: dict[str, SimpleNamespace] = {}
    target_cids: list[str] = []
    target_gids: list[str] = []
    pre_failed_groups: list[GroupDeliveryErrorOut] = []

    async with session_maker() as session:
        owner_user = await session.get(User, sched_snapshot.owner_user_id)
        if owner_user is None or not owner_user.is_active:
            await session.rollback()
            msg_inact = "Organizer account is no longer active."
            await _fenced_finalize_terminal_or_retry(
                session_maker=session_maker,
                sched_id=sched_id,
                lease_token=lease_token,
                target_status="failed",
                execution_result=_prior_result_or_none("permission_denied", msg_inact),
                error_code="permission_denied",
                error_message=msg_inact,
            )
            return "failed"

        missing_auth = await _check_live_inner_authority(
            session,
            actor=owner_user,
            org_id=sched_snapshot.org_id,
            inner_action=inner_action,
        )
        if missing_auth is not None:
            await session.rollback()
            msg_auth = f"Organizer no longer holds required permission: {missing_auth}."
            await _fenced_finalize_terminal_or_retry(
                session_maker=session_maker,
                sched_id=sched_id,
                lease_token=lease_token,
                target_status="failed",
                execution_result=_prior_result_or_none("permission_denied", msg_auth),
                error_code="permission_denied",
                error_message=msg_auth,
            )
            return "failed"

        org = await session.get(Organization, sched_snapshot.org_id)
        if org is None or not org.is_active:
            await session.rollback()
            msg_org = "Organization is no longer active."
            await _fenced_finalize_terminal_or_retry(
                session_maker=session_maker,
                sched_id=sched_id,
                lease_token=lease_token,
                target_status="failed",
                execution_result=_prior_result_or_none("permission_denied", msg_org),
                error_code="permission_denied",
                error_message=msg_org,
            )
            return "failed"
        org_name = org.name

        # Linked activity org-ownership, cancelled & facts-version check
        if sched_snapshot.linked_activity_id is not None:
            act = await session.get(Activity, sched_snapshot.linked_activity_id)
            if act is None or act.org_id != sched_snapshot.org_id:
                await session.rollback()
                msg_bad_act = "Linked activity was not found in this organization."
                await _fenced_finalize_terminal_or_retry(
                    session_maker=session_maker,
                    sched_id=sched_id,
                    lease_token=lease_token,
                    target_status="failed",
                    execution_result=_prior_result_or_none("permission_denied", msg_bad_act),
                    error_code="permission_denied",
                    error_message=msg_bad_act,
                )
                return "failed"
            if act.status == ActivityStatus.CANCELLED:
                await session.rollback()
                msg_canc = f"Activity '{act.title}' was cancelled."
                await _fenced_finalize_terminal_or_retry(
                    session_maker=session_maker,
                    sched_id=sched_id,
                    lease_token=lease_token,
                    target_status="cancelled",
                    execution_result=_prior_result_or_none("activity_cancelled", msg_canc),
                    error_code="activity_cancelled",
                    error_message=msg_canc,
                )
                return "cancelled"
            if sched_snapshot.expected_facts_version is not None:
                assert act.id is not None
                sess_rows = await get_eligible_sessions(
                    session, act.id, include_cancelled=True
                )
                live_facts = compute_activity_facts_version(act, sess_rows)
                if live_facts != sched_snapshot.expected_facts_version:
                    await session.rollback()
                    headline, body = _pause_notification_copy(
                        sched_snapshot,  # type: ignore[arg-type]
                        activity_title=act.title,
                        pause_reason="activity_facts_changed",
                    )
                    await _fenced_finalize_terminal_or_retry(
                        session_maker=session_maker,
                        sched_id=sched_id,
                        lease_token=lease_token,
                        target_status="paused_stale",
                        execution_result=_prior_result_or_none("activity_facts_changed", body),
                        pause_reason="activity_facts_changed",
                        headline=headline,
                        body=body,
                    )
                    return "paused_stale"

        if isinstance(inner_action, SchedulablePostGroupNoticeAction):
            target_cids = list(inner_action.conversation_ids)
            if inner_action.include_parent_created_group:
                parent_row = (
                    await session.get(ScheduledAction, sched_snapshot.depends_on_schedule_id)
                    if sched_snapshot.depends_on_schedule_id is not None
                    else None
                )
                parent_cid = None
                if parent_row is not None:
                    parent_cid = (parent_row.execution_result or {}).get(
                        "group_conversation_id"
                    ) or (parent_row.delivery_progress or {}).get("group_conversation_id")
                if isinstance(parent_cid, str) and parent_cid.strip():
                    norm_pcid = str(uuid.UUID(parent_cid.strip()))
                    if norm_pcid not in target_cids:
                        target_cids.append(norm_pcid)
                else:
                    pre_failed_groups.append(
                        GroupDeliveryErrorOut(
                            group_id="",
                            conversation_id="",
                            name="Activity Group",
                            error_code="parent_group_not_created",
                            error="Parent activity group was not created.",
                        )
                    )

            if target_cids:
                cid_uuids = [uuid.UUID(c) for c in target_cids]
                g_rows = list(
                    (
                        await session.exec(
                            select(MessagingGroup).where(
                                MessagingGroup.org_id == sched_snapshot.org_id,
                                MessagingGroup.status == "active",
                                MessagingGroup.conversation_id.in_(cid_uuids),
                            )
                        )
                    ).all()
                )
                for g in g_rows:
                    assert g.conversation_id is not None
                    snap = SimpleNamespace(
                        id=str(g.id),
                        conversation_id=str(g.conversation_id),
                        name=g.name,
                        assistant_enabled=bool(g.assistant_enabled),
                    )
                    groups_by_cid[snap.conversation_id] = snap
        else:
            if isinstance(inner_action, AddGroupKnowledgeAction):
                target_gids = list(inner_action.group_ids)
            elif isinstance(
                inner_action, (UpdateGroupKnowledgeAction, RemoveGroupKnowledgeAction)
            ):
                target_gids = [inner_action.group_id]

            if target_gids:
                gid_uuids = [uuid.UUID(g) for g in target_gids]
                g_rows = list(
                    (
                        await session.exec(
                            select(MessagingGroup).where(
                                MessagingGroup.org_id == sched_snapshot.org_id,
                                MessagingGroup.status == "active",
                                MessagingGroup.id.in_(gid_uuids),
                            )
                        )
                    ).all()
                )
                for g in g_rows:
                    if g.conversation_id is None:
                        continue
                    snap = SimpleNamespace(
                        id=str(g.id),
                        conversation_id=str(g.conversation_id),
                        name=g.name,
                        assistant_enabled=bool(g.assistant_enabled),
                    )
                    groups_by_gid[snap.id] = snap

    # --------------------------------------------------------------
    # Step 2b: Live Messaging Pre-Flight OUTSIDE DB TX
    # --------------------------------------------------------------
    if isinstance(inner_action, SchedulablePostGroupNoticeAction):
        undelivered_cids = [c for c in target_cids if c not in prior_delivered_cids]
        if not undelivered_cids and not prior_delivered_cids:
            # e.g. include_parent_created_group=True with 0 extra cids and parent group missing
            res_out = ProposalExecutionResultOut(
                summary="Parent activity group was not created; notice was not sent.",
                failed_groups=pre_failed_groups,
            )
            await _fenced_finalize_terminal_or_retry(
                session_maker=session_maker,
                sched_id=sched_id,
                lease_token=lease_token,
                target_status="failed",
                execution_result=res_out,
                error_code="parent_group_not_created",
                error_message="Parent activity group was not created.",
            )
            return "failed"

        if engine_client is None:
            if sched_snapshot.attempts < sched_snapshot.max_attempts:
                await _fenced_finalize_terminal_or_retry(
                    session_maker=session_maker,
                    sched_id=sched_id,
                    lease_token=lease_token,
                    target_status="pending",
                    error_code="messaging_unavailable",
                    error_message="Messaging service is unavailable.",
                )
                return "retried"
            if prior_delivered_cids:
                res_out = _build_partial_delivery_exhausted_result(sched_snapshot)  # type: ignore[arg-type]
                await _fenced_finalize_terminal_or_retry(
                    session_maker=session_maker,
                    sched_id=sched_id,
                    lease_token=lease_token,
                    target_status="succeeded",
                    execution_result=res_out,
                    error_code="messaging_unavailable",
                    error_message=res_out.summary,
                    severity="warning",
                )
                return "succeeded_partial"
            await _fenced_finalize_terminal_or_retry(
                session_maker=session_maker,
                sched_id=sched_id,
                lease_token=lease_token,
                target_status="failed",
                error_code="messaging_unavailable",
                error_message="Messaging service is unavailable.",
            )
            return "failed"

        # Check live manager role on all undelivered target groups BEFORE sending any message
        check_cids = [c for c in undelivered_cids if c in groups_by_cid]
        member_map = (
            await _fetch_conversation_members_bounded(engine_client, check_cids)
            if check_cids
            else {}
        )
        perm_failures: list[GroupDeliveryErrorOut] = list(pre_failed_groups)
        transient_preflight_failures: list[GroupDeliveryErrorOut] = []
        authorized_cids: list[str] = []

        for cid in undelivered_cids:
            grp = groups_by_cid.get(cid)
            if grp is None:
                perm_failures.append(
                    GroupDeliveryErrorOut(
                        group_id="",
                        conversation_id=cid,
                        name=cid,
                        error_code="group_not_found",
                        error="Group is no longer active in this organization.",
                    )
                )
                continue
            members, err_kind = member_map.get(cid, (None, "unavailable"))
            if err_kind == "not_found":
                perm_failures.append(
                    GroupDeliveryErrorOut(
                        group_id=grp.id,
                        conversation_id=cid,
                        name=grp.name,
                        error_code="group_not_found",
                        error=f"Group '{grp.name}' was not found in Messaging.",
                    )
                )
                continue
            if err_kind is not None or members is None:
                transient_preflight_failures.append(
                    GroupDeliveryErrorOut(
                        group_id=grp.id,
                        conversation_id=cid,
                        name=grp.name,
                        error_code="messaging_unavailable",
                        error=f"Messaging service unavailable while verifying role in '{grp.name}'.",
                    )
                )
                continue
            caller_mem = next(
                (
                    m
                    for m in members
                    if m.kind == "human" and m.sub == sched_snapshot.owner_user_id
                ),
                None,
            )
            if caller_mem is None or caller_mem.role != "manager":
                perm_failures.append(
                    GroupDeliveryErrorOut(
                        group_id=grp.id,
                        conversation_id=cid,
                        name=grp.name,
                        error_code="not_group_leader",
                        error=f"Organizer is no longer a manager of '{grp.name}'.",
                    )
                )
                continue
            authorized_cids.append(cid)

        # Precedence rule (§4.2):
        # - If zero prior deliveries and ANY target failed permanent role check (excluding
        #   only `parent_group_not_created` when other groups are valid) -> fail closed with 0 sends!
        non_parent_perm_failures = [
            f for f in perm_failures if f.error_code != "parent_group_not_created"
        ]
        if not prior_delivered_cids and non_parent_perm_failures:
            first_code = non_parent_perm_failures[0].error_code
            first_msg = non_parent_perm_failures[0].error
            res_out = ProposalExecutionResultOut(
                summary=first_msg,
                failed_groups=perm_failures + transient_preflight_failures,
            )
            await _fenced_finalize_terminal_or_retry(
                session_maker=session_maker,
                sched_id=sched_id,
                lease_token=lease_token,
                target_status="failed",
                execution_result=res_out,
                error_code=first_code,
                error_message=first_msg,
            )
            return "failed"

        # Verify ALL undelivered target groups BEFORE sending any message: any transient
        # pre-flight failure aborts this attempt with zero sends (retry with backoff while
        # attempts remain; on exhaustion finalize honest partial-succeeded or failed!).
        if transient_preflight_failures:
            if sched_snapshot.attempts < sched_snapshot.max_attempts:
                await _fenced_finalize_terminal_or_retry(
                    session_maker=session_maker,
                    sched_id=sched_id,
                    lease_token=lease_token,
                    target_status="pending",
                    error_code="messaging_unavailable",
                    error_message="Messaging service temporarily unavailable during pre-flight.",
                )
                return "retried"
            # Attempts exhausted: record EVERY undelivered target (authorized but unsent + failed)
            all_exhausted_failures = list(perm_failures) + list(transient_preflight_failures)
            for cid in authorized_cids:
                grp = groups_by_cid[cid]
                all_exhausted_failures.append(
                    GroupDeliveryErrorOut(
                        group_id=grp.id,
                        conversation_id=cid,
                        name=grp.name,
                        error_code="messaging_unavailable",
                        error="Messaging pre-flight did not complete for all target groups before max attempts.",
                    )
                )
            if prior_delivered_cids:
                delivered_list = [
                    GroupDeliveryItemOut.model_validate(prior_delivered_items[c])
                    if c in prior_delivered_items
                    else GroupDeliveryItemOut(group_id="", conversation_id=c, name=c)
                    for c in prior_delivered_cids
                ]
                res_out = ProposalExecutionResultOut(
                    summary=(
                        f"Delivered notice to {len(delivered_list)} group(s); "
                        f"{len(all_exhausted_failures)} remaining target(s) failed after max attempts."
                    ),
                    delivered_groups=delivered_list,
                    failed_groups=all_exhausted_failures,
                    knowledge_item_ids=list(prior_kb_ids),
                )
                await _fenced_finalize_terminal_or_retry(
                    session_maker=session_maker,
                    sched_id=sched_id,
                    lease_token=lease_token,
                    target_status="succeeded",
                    delivery_progress=dp,
                    execution_result=res_out,
                    error_code="messaging_unavailable",
                    error_message=res_out.summary,
                    severity="warning",
                )
                return "succeeded_partial"
            res_out = ProposalExecutionResultOut(
                summary="Messaging service unavailable after max attempts.",
                failed_groups=all_exhausted_failures,
            )
            await _fenced_finalize_terminal_or_retry(
                session_maker=session_maker,
                sched_id=sched_id,
                lease_token=lease_token,
                target_status="failed",
                execution_result=res_out,
                error_code="messaging_unavailable",
                error_message="Messaging service unavailable after max attempts.",
            )
            return "failed"

        if not authorized_cids and prior_delivered_cids:
            # All remaining targets failed permanently after earlier partial delivery
            delivered_list = [
                GroupDeliveryItemOut.model_validate(prior_delivered_items[c])
                if c in prior_delivered_items
                else GroupDeliveryItemOut(group_id="", conversation_id=c, name=c)
                for c in prior_delivered_cids
            ]
            res_out = ProposalExecutionResultOut(
                summary=(
                    f"Delivered notice to {len(delivered_list)} group(s); "
                    f"{len(perm_failures)} remaining target(s) failed permanently."
                ),
                delivered_groups=delivered_list,
                failed_groups=perm_failures,
                knowledge_item_ids=list(prior_kb_ids),
            )
            await _fenced_finalize_terminal_or_retry(
                session_maker=session_maker,
                sched_id=sched_id,
                lease_token=lease_token,
                target_status="succeeded",
                delivery_progress=dp,
                execution_result=res_out,
                error_code=perm_failures[0].error_code if perm_failures else None,
                error_message=res_out.summary,
                severity="warning",
            )
            return "succeeded_partial"

        # --------------------------------------------------------------
        # Step 2c: Micro facts re-check (every attempt, including retries!) + idempotent delivery
        # --------------------------------------------------------------
        if (
            authorized_cids
            and sched_snapshot.linked_activity_id is not None
            and sched_snapshot.expected_facts_version is not None
        ):
            async with session_maker() as micro_session:
                act = await micro_session.get(Activity, sched_snapshot.linked_activity_id)
                if act is None or act.org_id != sched_snapshot.org_id:
                    msg_bad_act = "Linked activity was not found in this organization."
                    await _fenced_finalize_terminal_or_retry(
                        session_maker=session_maker,
                        sched_id=sched_id,
                        lease_token=lease_token,
                        target_status="failed",
                        execution_result=_prior_result_or_none("permission_denied", msg_bad_act),
                        error_code="permission_denied",
                        error_message=msg_bad_act,
                    )
                    return "failed"
                if act.status == ActivityStatus.CANCELLED:
                    msg_canc = f"Activity '{act.title}' was cancelled."
                    await _fenced_finalize_terminal_or_retry(
                        session_maker=session_maker,
                        sched_id=sched_id,
                        lease_token=lease_token,
                        target_status="cancelled",
                        execution_result=_prior_result_or_none("activity_cancelled", msg_canc),
                        error_code="activity_cancelled",
                        error_message=msg_canc,
                    )
                    return "cancelled"
                assert act.id is not None
                sess_rows = await get_eligible_sessions(
                    micro_session, act.id, include_cancelled=True
                )
                live_facts = compute_activity_facts_version(act, sess_rows)
                if live_facts != sched_snapshot.expected_facts_version:
                    headline, body = _pause_notification_copy(
                        sched_snapshot,  # type: ignore[arg-type]
                        activity_title=act.title,
                        pause_reason="activity_facts_changed",
                    )
                    await _fenced_finalize_terminal_or_retry(
                        session_maker=session_maker,
                        sched_id=sched_id,
                        lease_token=lease_token,
                        target_status="paused_stale",
                        execution_result=_prior_result_or_none("activity_facts_changed", body),
                        pause_reason="activity_facts_changed",
                        headline=headline,
                        body=body,
                    )
                    return "paused_stale"

        wire_text = format_notice_wire_text(inner_action.title, inner_action.text)
        notice_meta = _build_org_notice_metadata(
            org_id=sched_snapshot.org_id,
            org_name=org_name,
            title=inner_action.title,
            proposal_id=sched_snapshot.source_proposal_id,
            scheduled_action_id=sched_id,
        )
        kb_topic, kb_statement, _ = (
            _derive_notice_knowledge(inner_action)
            if inner_action.save_as_knowledge
            else ("", "", False)
        )

        new_delivered_cids = list(prior_delivered_cids)
        new_saved_kb_gids = list(prior_saved_kb_gids)
        new_delivered_items = dict(prior_delivered_items)
        new_kb_ids = list(prior_kb_ids)
        failed_groups: list[GroupDeliveryErrorOut] = list(perm_failures)
        transient_remaining = False

        for cid in authorized_cids:
            grp = groups_by_cid[cid]
            send_ck = f"sched-{sched_id}-v{sched_snapshot.edit_rev}-{cid}"
            try:
                msg = await engine_client.send_message_as_human(
                    cid,
                    sched_snapshot.owner_user_id,
                    client_key=send_ck,
                    text=wire_text,
                    metadata=notice_meta,
                )
            except EngineHTTPStatusError as exc:
                is_trans = exc.status_code >= 500
                if is_trans:
                    transient_remaining = True
                err_code = (
                    "not_group_member"
                    if exc.status_code == 404
                    else "client_key_conflict"
                    if exc.status_code == 409
                    else "messaging_unavailable"
                    if is_trans
                    else "messaging_rejected"
                )
                failed_groups.append(
                    GroupDeliveryErrorOut(
                        group_id=grp.id,
                        conversation_id=cid,
                        name=grp.name,
                        error_code=err_code,
                        error=f"Failed to post notice in {grp.name}: {exc.error_code or exc.status_code}.",
                    )
                )
                continue
            except EngineError as exc:
                transient_remaining = True
                failed_groups.append(
                    GroupDeliveryErrorOut(
                        group_id=grp.id,
                        conversation_id=cid,
                        name=grp.name,
                        error_code="messaging_unavailable",
                        error=f"Messaging unavailable while posting to {grp.name}: {exc}",
                    )
                )
                continue

            if cid not in new_delivered_cids:
                new_delivered_cids.append(cid)

            kb_saved: Optional[bool] = None
            kb_item_id: Optional[int] = None
            kb_error: Optional[str] = None
            if (
                inner_action.save_as_knowledge
                and grp.assistant_enabled
                and grp.id not in new_saved_kb_gids
            ):
                if ai_client is None:
                    kb_saved = False
                    kb_error = "assistant_unavailable"
                else:
                    kb_body: dict[str, Any] = {
                        "topic": kb_topic,
                        "statement": kb_statement,
                        "status": "answer",
                        "author_sub": f"human:{sched_snapshot.owner_user_id}",
                        "client_key": f"sched-kb-{sched_id}-v{sched_snapshot.edit_rev}-{grp.id}",
                    }
                    if inner_action.knowledge_activity_id is not None:
                        kb_body["activity_id"] = inner_action.knowledge_activity_id
                    try:
                        kb_res = await ai_client.create_group_knowledge(
                            group_id=grp.id,
                            actor_id=sched_snapshot.owner_user_id,
                            payload=kb_body,
                        )
                        if kb_res.status_code in (200, 201):
                            kb_data = json.loads(kb_res.body.decode("utf-8"))
                            kb_saved = True
                            kb_item_id = int(kb_data["id"])
                            if grp.id not in new_saved_kb_gids:
                                new_saved_kb_gids.append(grp.id)
                            if kb_item_id not in new_kb_ids:
                                new_kb_ids.append(kb_item_id)
                        else:
                            kb_saved = False
                            e_c, e_m = _parse_json_error(kb_res.body, "knowledge_sync_failed")
                            kb_error = f"{e_c}: {e_m}"
                    except AIEngineUnavailableError:
                        kb_saved = False
                        kb_error = "assistant_unavailable"

            item_out = GroupDeliveryItemOut(
                group_id=grp.id,
                conversation_id=cid,
                name=grp.name,
                message_id=str(msg["id"]),
                seq=int(msg["seq"]),
                knowledge_saved=kb_saved,
                knowledge_item_id=kb_item_id,
                knowledge_error=kb_error,
            )
            new_delivered_items[cid] = item_out.model_dump(mode="json")

        updated_dp = {
            **dp,
            "delivered_cids": new_delivered_cids,
            "saved_kb_gids": new_saved_kb_gids,
            "delivered_items": new_delivered_items,
            "knowledge_item_ids": new_kb_ids,
        }

        # TX 3 finalize or backoff retry
        if transient_remaining and sched_snapshot.attempts < sched_snapshot.max_attempts:
            await _fenced_finalize_terminal_or_retry(
                session_maker=session_maker,
                sched_id=sched_id,
                lease_token=lease_token,
                target_status="pending",
                delivery_progress=updated_dp,
                error_code="messaging_unavailable",
                error_message="Temporary Messaging error on one or more groups; retrying.",
            )
            return "retried"

        delivered_list = [
            GroupDeliveryItemOut.model_validate(new_delivered_items[c])
            for c in new_delivered_cids
            if c in new_delivered_items
        ]
        if delivered_list:
            total_t = len(delivered_list) + len(failed_groups)
            kb_fail_count = sum(1 for item in delivered_list if item.knowledge_saved is False)
            if not failed_groups:
                summary = (
                    f"Delivered notice to {len(delivered_list)} group."
                    if len(delivered_list) == 1
                    else f"Delivered notice to {len(delivered_list)}/{total_t} groups."
                )
                if kb_fail_count > 0:
                    summary += f" Knowledge sync failed for {kb_fail_count} group(s)."
                    sev: Literal["info", "success", "warning", "error"] = "warning"
                    e_code: Optional[str] = "knowledge_sync_failed"
                    e_msg: Optional[str] = summary
                else:
                    sev = "success"
                    e_code = None
                    e_msg = None
            else:
                summary = (
                    f"Delivered notice to {len(delivered_list)}/{total_t} groups "
                    f"({len(failed_groups)} failed)."
                )
                if kb_fail_count > 0:
                    summary += f" Knowledge sync failed for {kb_fail_count} group(s)."
                sev = "warning"
                e_code = failed_groups[0].error_code
                e_msg = summary
            res_out = ProposalExecutionResultOut(
                summary=summary,
                delivered_groups=delivered_list,
                failed_groups=failed_groups,
                knowledge_item_ids=new_kb_ids,
            )
            await _fenced_finalize_terminal_or_retry(
                session_maker=session_maker,
                sched_id=sched_id,
                lease_token=lease_token,
                target_status="succeeded",
                delivery_progress=updated_dp,
                execution_result=res_out,
                error_code=e_code,
                error_message=e_msg,
                headline=(
                    f"Delivered: {sched_snapshot.title}"
                    if sev == "success"
                    else f"Partially delivered: {sched_snapshot.title}"
                ),
                body=summary,
                severity=sev,
            )
            return "succeeded" if sev == "success" else "succeeded_partial"

        first_code = failed_groups[0].error_code if failed_groups else "messaging_unavailable"
        first_msg = (
            failed_groups[0].error if failed_groups else "Failed to deliver scheduled notice."
        )
        res_out = ProposalExecutionResultOut(
            summary=first_msg,
            failed_groups=failed_groups,
        )
        await _fenced_finalize_terminal_or_retry(
            session_maker=session_maker,
            sched_id=sched_id,
            lease_token=lease_token,
            target_status="failed",
            delivery_progress=updated_dp,
            execution_result=res_out,
            error_code=first_code,
            error_message=first_msg,
        )
        return "failed"

    # --------------------------------------------------------------
    # Standalone Group Knowledge Actions (`add`/`update`/`remove_group_knowledge`)
    # --------------------------------------------------------------
    undone_gids = [g for g in target_gids if g not in prior_saved_kb_gids]
    if engine_client is None or ai_client is None:
        if sched_snapshot.attempts < sched_snapshot.max_attempts:
            await _fenced_finalize_terminal_or_retry(
                session_maker=session_maker,
                sched_id=sched_id,
                lease_token=lease_token,
                target_status="pending",
                error_code="assistant_unavailable",
                error_message="Messaging or AI Engine service is unavailable.",
            )
            return "retried"
        await _fenced_finalize_terminal_or_retry(
            session_maker=session_maker,
            sched_id=sched_id,
            lease_token=lease_token,
            target_status="failed",
            error_code="assistant_unavailable",
            error_message="Messaging or AI Engine service is unavailable.",
        )
        return "failed"

    check_cids = [
        groups_by_gid[g].conversation_id
        for g in undone_gids
        if g in groups_by_gid and groups_by_gid[g].assistant_enabled
    ]
    member_map = (
        await _fetch_conversation_members_bounded(engine_client, check_cids)
        if check_cids
        else {}
    )
    perm_kb_failures: list[GroupDeliveryErrorOut] = []
    transient_kb_preflight_failures: list[GroupDeliveryErrorOut] = []
    authorized_gids: list[str] = []

    for gid in undone_gids:
        grp = groups_by_gid.get(gid)
        if grp is None or not grp.assistant_enabled:
            perm_kb_failures.append(
                GroupDeliveryErrorOut(
                    group_id=gid,
                    conversation_id=grp.conversation_id if grp else "",
                    name=grp.name if grp else gid,
                    error_code="assistant_disabled" if grp is not None else "group_not_found",
                    error="Group not found or assistant is disabled.",
                )
            )
            continue
        members, err_kind = member_map.get(grp.conversation_id, (None, "unavailable"))
        if err_kind == "not_found":
            perm_kb_failures.append(
                GroupDeliveryErrorOut(
                    group_id=grp.id,
                    conversation_id=grp.conversation_id,
                    name=grp.name,
                    error_code="group_not_found",
                    error=f"Group '{grp.name}' not found in Messaging.",
                )
            )
            continue
        if err_kind is not None or members is None:
            transient_kb_preflight_failures.append(
                GroupDeliveryErrorOut(
                    group_id=grp.id,
                    conversation_id=grp.conversation_id,
                    name=grp.name,
                    error_code="messaging_unavailable",
                    error=f"Messaging service unavailable while verifying membership in '{grp.name}'.",
                )
            )
            continue
        caller_mem = next(
            (
                m
                for m in members
                if m.kind == "human" and m.sub == sched_snapshot.owner_user_id
            ),
            None,
        )
        if caller_mem is None:
            perm_kb_failures.append(
                GroupDeliveryErrorOut(
                    group_id=grp.id,
                    conversation_id=grp.conversation_id,
                    name=grp.name,
                    error_code="not_group_member",
                    error=f"Organizer is no longer a member of '{grp.name}'.",
                )
            )
            continue
        authorized_gids.append(gid)

    if not prior_saved_kb_gids and perm_kb_failures:
        res_out = ProposalExecutionResultOut(
            summary=perm_kb_failures[0].error,
            failed_groups=perm_kb_failures + transient_kb_preflight_failures,
        )
        await _fenced_finalize_terminal_or_retry(
            session_maker=session_maker,
            sched_id=sched_id,
            lease_token=lease_token,
            target_status="failed",
            execution_result=res_out,
            error_code=perm_kb_failures[0].error_code,
            error_message=perm_kb_failures[0].error,
        )
        return "failed"

    # Any transient pre-flight failure aborts this attempt with zero AI KB writes.
    if transient_kb_preflight_failures:
        if sched_snapshot.attempts < sched_snapshot.max_attempts:
            await _fenced_finalize_terminal_or_retry(
                session_maker=session_maker,
                sched_id=sched_id,
                lease_token=lease_token,
                target_status="pending",
                error_code="messaging_unavailable",
                error_message="Messaging service temporarily unavailable during pre-flight.",
            )
            return "retried"
        all_kb_exhausted = list(perm_kb_failures) + list(transient_kb_preflight_failures)
        for gid in authorized_gids:
            grp = groups_by_gid[gid]
            all_kb_exhausted.append(
                GroupDeliveryErrorOut(
                    group_id=grp.id,
                    conversation_id=grp.conversation_id,
                    name=grp.name,
                    error_code="messaging_unavailable",
                    error="Messaging pre-flight did not complete for all target groups before max attempts.",
                )
            )
        if prior_saved_kb_gids:
            prior_kb_delivered = [
                GroupDeliveryItemOut.model_validate(prior_delivered_items[g])
                if g in prior_delivered_items
                else GroupDeliveryItemOut(
                    group_id=g, conversation_id="", name=g, knowledge_saved=True
                )
                for g in prior_saved_kb_gids
            ]
            res_out = ProposalExecutionResultOut(
                summary=(
                    f"Updated group knowledge on {len(prior_kb_delivered)} group(s); "
                    f"{len(all_kb_exhausted)} remaining target(s) failed after max attempts."
                ),
                delivered_groups=prior_kb_delivered,
                failed_groups=all_kb_exhausted,
                knowledge_item_ids=list(prior_kb_ids),
                closed_conflict_ids=list(prior_closed_conflict_ids),
            )
            await _fenced_finalize_terminal_or_retry(
                session_maker=session_maker,
                sched_id=sched_id,
                lease_token=lease_token,
                target_status="succeeded",
                delivery_progress=dp,
                execution_result=res_out,
                error_code="messaging_unavailable",
                error_message=res_out.summary,
                severity="warning",
            )
            return "succeeded_partial"
        res_out = ProposalExecutionResultOut(
            summary="Messaging service unavailable after max attempts.",
            failed_groups=all_kb_exhausted,
        )
        await _fenced_finalize_terminal_or_retry(
            session_maker=session_maker,
            sched_id=sched_id,
            lease_token=lease_token,
            target_status="failed",
            execution_result=res_out,
            error_code="messaging_unavailable",
            error_message="Messaging service unavailable after max attempts.",
        )
        return "failed"

    new_saved_kb_gids = list(prior_saved_kb_gids)
    new_kb_delivered_items = dict(prior_delivered_items)
    new_kb_ids = list(prior_kb_ids)
    new_closed_conflict_ids = list(prior_closed_conflict_ids)
    failed_kb: list[GroupDeliveryErrorOut] = list(perm_kb_failures)
    transient_kb = False

    for gid in authorized_gids:
        grp = groups_by_gid[gid]
        try:
            if isinstance(inner_action, AddGroupKnowledgeAction):
                kb_body = {
                    "topic": inner_action.topic,
                    "statement": inner_action.statement,
                    "status": inner_action.status,
                    "author_sub": f"human:{sched_snapshot.owner_user_id}",
                    "client_key": f"sched-kba-{sched_id}-v{sched_snapshot.edit_rev}-{gid}",
                }
                if inner_action.activity_id is not None:
                    kb_body["activity_id"] = inner_action.activity_id
                res = await ai_client.create_group_knowledge(
                    group_id=gid,
                    actor_id=sched_snapshot.owner_user_id,
                    payload=kb_body,
                )
                ok_codes = (200, 201)
            elif isinstance(inner_action, UpdateGroupKnowledgeAction):
                patch_body: dict[str, Any] = {
                    "author_sub": f"human:{sched_snapshot.owner_user_id}",
                    "client_key": f"sched-kbu-{sched_id}-v{sched_snapshot.edit_rev}-{inner_action.item_id}",
                }
                for key in ("topic", "statement", "status", "activity_id"):
                    if key in sched_snapshot.action_payload:
                        patch_body[key] = sched_snapshot.action_payload[key]
                res = await ai_client.update_group_knowledge(
                    group_id=gid,
                    item_id=inner_action.item_id,
                    actor_id=sched_snapshot.owner_user_id,
                    payload=patch_body,
                )
                ok_codes = (200,)
            else:
                assert isinstance(inner_action, RemoveGroupKnowledgeAction)
                res = await ai_client.delete_group_knowledge(
                    group_id=gid,
                    item_id=inner_action.item_id,
                    actor_id=sched_snapshot.owner_user_id,
                )
                ok_codes = (200, 204)
        except AIEngineUnavailableError:
            transient_kb = True
            failed_kb.append(
                GroupDeliveryErrorOut(
                    group_id=grp.id,
                    conversation_id=grp.conversation_id,
                    name=grp.name,
                    error_code="assistant_unavailable",
                    error=f"Assistant unavailable while updating knowledge in {grp.name}.",
                )
            )
            continue

        if res.status_code not in ok_codes:
            is_trans = res.status_code >= 500
            if is_trans:
                transient_kb = True
            e_code, e_msg = _parse_json_error(res.body, "knowledge_update_failed")
            failed_kb.append(
                GroupDeliveryErrorOut(
                    group_id=grp.id,
                    conversation_id=grp.conversation_id,
                    name=grp.name,
                    error_code=e_code,
                    error=e_msg,
                )
            )
            continue

        if gid not in new_saved_kb_gids:
            new_saved_kb_gids.append(gid)
        recorded_kid: Optional[int] = None
        parsed: Optional[dict[str, Any]] = None
        if res.body and res.body.strip():
            try:
                raw_parsed = json.loads(res.body.decode("utf-8"))
                if isinstance(raw_parsed, dict):
                    parsed = raw_parsed
            except Exception:
                parsed = None

        if isinstance(inner_action, AddGroupKnowledgeAction):
            if parsed is not None and isinstance(parsed.get("id"), int):
                recorded_kid = int(parsed["id"])
        elif isinstance(inner_action, UpdateGroupKnowledgeAction):
            if parsed is not None:
                item_obj = parsed.get("item")
                if isinstance(item_obj, dict) and isinstance(item_obj.get("id"), int):
                    recorded_kid = int(item_obj["id"])
                elif isinstance(parsed.get("id"), int):
                    recorded_kid = int(parsed["id"])
                for cid_closed in parsed.get("closed_conflict_ids") or []:
                    if isinstance(cid_closed, int) and cid_closed not in new_closed_conflict_ids:
                        new_closed_conflict_ids.append(cid_closed)
            if recorded_kid is None:
                recorded_kid = inner_action.item_id
        else:
            recorded_kid = inner_action.item_id
            if parsed is not None:
                for cid_closed in parsed.get("closed_conflict_ids") or []:
                    if isinstance(cid_closed, int) and cid_closed not in new_closed_conflict_ids:
                        new_closed_conflict_ids.append(cid_closed)

        if recorded_kid is not None and recorded_kid not in new_kb_ids:
            new_kb_ids.append(recorded_kid)
        kb_item_out = GroupDeliveryItemOut(
            group_id=grp.id,
            conversation_id=grp.conversation_id,
            name=grp.name,
            knowledge_saved=True if not isinstance(inner_action, RemoveGroupKnowledgeAction) else None,
            knowledge_item_id=recorded_kid,
        )
        new_kb_delivered_items[gid] = kb_item_out.model_dump(mode="json")

    updated_dp = {
        **dp,
        "saved_kb_gids": new_saved_kb_gids,
        "delivered_items": new_kb_delivered_items,
        "knowledge_item_ids": new_kb_ids,
        "closed_conflict_ids": new_closed_conflict_ids,
    }
    if transient_kb and sched_snapshot.attempts < sched_snapshot.max_attempts:
        await _fenced_finalize_terminal_or_retry(
            session_maker=session_maker,
            sched_id=sched_id,
            lease_token=lease_token,
            target_status="pending",
            delivery_progress=updated_dp,
            error_code="assistant_unavailable",
            error_message="Temporary error updating group knowledge; retrying.",
        )
        return "retried"

    if new_saved_kb_gids:
        kb_delivered_list = [
            GroupDeliveryItemOut.model_validate(new_kb_delivered_items[g])
            if g in new_kb_delivered_items
            else GroupDeliveryItemOut(
                group_id=g, conversation_id="", name=g, knowledge_saved=True
            )
            for g in new_saved_kb_gids
        ]
        summary = (
            f"Updated group knowledge across {len(new_saved_kb_gids)} group(s)."
            if not failed_kb
            else f"Updated group knowledge on {len(new_saved_kb_gids)} group(s) ({len(failed_kb)} failed)."
        )
        sev_kb: Literal["info", "success", "warning", "error"] = (
            "success" if not failed_kb else "warning"
        )
        res_out = ProposalExecutionResultOut(
            summary=summary,
            delivered_groups=kb_delivered_list,
            failed_groups=failed_kb,
            knowledge_item_ids=new_kb_ids,
            closed_conflict_ids=new_closed_conflict_ids,
        )
        await _fenced_finalize_terminal_or_retry(
            session_maker=session_maker,
            sched_id=sched_id,
            lease_token=lease_token,
            target_status="succeeded",
            delivery_progress=updated_dp,
            execution_result=res_out,
            error_code=failed_kb[0].error_code if failed_kb else None,
            error_message=summary if failed_kb else None,
            headline=f"Completed: {sched_snapshot.title}",
            body=summary,
            severity=sev_kb,
        )
        return "succeeded" if not failed_kb else "succeeded_partial"

    first_code = failed_kb[0].error_code if failed_kb else "knowledge_update_failed"
    first_msg = failed_kb[0].error if failed_kb else "Failed to update group knowledge."
    res_out = ProposalExecutionResultOut(summary=first_msg, failed_groups=failed_kb)
    await _fenced_finalize_terminal_or_retry(
        session_maker=session_maker,
        sched_id=sched_id,
        lease_token=lease_token,
        target_status="failed",
        delivery_progress=updated_dp,
        execution_result=res_out,
        error_code=first_code,
        error_message=first_msg,
    )
    return "failed"


async def execute_claimed_scheduled_action(
    *,
    session_maker: Callable[[], AsyncSession],
    sched_id: uuid.UUID,
    lease_token: uuid.UUID,
    engine_client: Optional[MessagingEngineClient] = None,
    ai_client: Optional[AIEngineClient] = None,
    redis_client: Optional[redis.Redis] = None,
) -> str:
    """Verify payload integrity and execute one claimed `scheduled_actions` row."""
    async with session_maker() as session:
        row = await session.get(ScheduledAction, sched_id)
        if row is None or row.status != "running" or row.lease_token != lease_token:
            return "fenced_out"
        snap = SimpleNamespace(
            id=row.id,
            org_id=row.org_id,
            owner_user_id=row.owner_user_id,
            requested_by_user_id=row.requested_by_user_id,
            source_proposal_id=row.source_proposal_id,
            edit_rev=row.edit_rev,
            action_type=row.action_type,
            action_payload=dict(row.action_payload or {}),
            payload_sha256=row.payload_sha256,
            title=row.title,
            display_timezone=row.display_timezone,
            linked_activity_id=row.linked_activity_id,
            linked_session_id=row.linked_session_id,
            depends_on_schedule_id=row.depends_on_schedule_id,
            expected_activity_version=row.expected_activity_version,
            expected_facts_version=row.expected_facts_version,
            attempts=row.attempts,
            max_attempts=row.max_attempts,
            delivery_progress=dict(row.delivery_progress or {}),
        )

    recomputed = compute_scheduled_payload_hash(snap.action_payload)
    if not hmac.compare_digest(recomputed, snap.payload_sha256.lower()):
        await _fenced_finalize_terminal_or_retry(
            session_maker=session_maker,
            sched_id=sched_id,
            lease_token=lease_token,
            target_status="failed",
            error_code="payload_integrity_error",
            error_message="Scheduled action payload integrity check failed.",
        )
        return "failed"

    try:
        inner_action = _SCHEDULABLE_ACTION_ADAPTER.validate_python(snap.action_payload)
    except Exception as exc:
        await _fenced_finalize_terminal_or_retry(
            session_maker=session_maker,
            sched_id=sched_id,
            lease_token=lease_token,
            target_status="failed",
            error_code="payload_integrity_error",
            error_message=f"Invalid scheduled action payload: {type(exc).__name__}",
        )
        return "failed"

    if snap.action_type in EXTERNAL_SCHEDULABLE_ACTION_TYPES:
        return await _execute_claimed_external_action(
            session_maker=session_maker,
            sched_id=sched_id,
            lease_token=lease_token,
            sched_snapshot=snap,
            inner_action=inner_action,
            engine_client=engine_client,
            ai_client=ai_client,
        )
    return await _execute_claimed_core_db_action(
        session_maker=session_maker,
        sched_id=sched_id,
        lease_token=lease_token,
        sched_snapshot=snap,
        inner_action=inner_action,
        engine_client=engine_client,
        ai_client=ai_client,
        redis_client=redis_client,
    )


async def sweep_due_scheduled_actions(
    *,
    session_maker: Optional[Callable[[], AsyncSession]] = None,
    engine_client: Optional[MessagingEngineClient] = None,
    ai_client: Optional[AIEngineClient] = None,
    redis_client: Optional[redis.Redis] = None,
    max_per_tick: int = SWEEP_MAX_PER_TICK,
) -> dict[str, int]:
    """APScheduler job: claim 1 due/expired row per iteration (`FOR UPDATE SKIP LOCKED`) and execute."""
    counts = {
        "claimed": 0,
        "succeeded": 0,
        "succeeded_warning": 0,
        "succeeded_partial": 0,
        "paused_stale": 0,
        "cancelled": 0,
        "retried": 0,
        "failed": 0,
        "fenced_out": 0,
    }
    if not settings.AI_SCHEDULER_SLICE1_ENABLED:
        return counts
    maker = session_maker or core_database.async_session_maker
    eff_ai = ai_client if ai_client is not None else get_optional_ai_client()
    eff_engine = engine_client
    if eff_engine is None and settings.MESSAGING_ENABLED:
        try:
            eff_engine = get_engine_client()
        except ServiceUnavailableError:
            eff_engine = None
    eff_redis = redis_client
    if eff_redis is None:
        try:
            import app.main as app_main

            eff_redis = getattr(app_main, "r", None)
        except Exception:
            eff_redis = None

    for _ in range(max(1, max_per_tick)):
        claimed, finalized_tag = await _claim_one_due_or_expired(
            session_maker=maker,
            redis_client=eff_redis,
            ai_client=eff_ai,
        )
        if finalized_tag is not None:
            counts[finalized_tag] = counts.get(finalized_tag, 0) + 1
            continue
        if claimed is None:
            break

        counts["claimed"] += 1
        sched_id, lease_token = claimed
        try:
            res_tag = await execute_claimed_scheduled_action(
                session_maker=maker,
                sched_id=sched_id,
                lease_token=lease_token,
                engine_client=eff_engine,
                ai_client=eff_ai,
                redis_client=eff_redis,
            )
            counts[res_tag] = counts.get(res_tag, 0) + 1
        except Exception as exc:
            logger.exception(
                "Unhandled exception executing scheduled action %s; releasing for backoff",
                str(sched_id),
            )
            await _fenced_finalize_terminal_or_retry(
                session_maker=maker,
                sched_id=sched_id,
                lease_token=lease_token,
                target_status="pending",
                error_code="transient_error",
                error_message=f"Unexpected error ({type(exc).__name__}); retrying.",
            )
            counts["retried"] += 1

    return counts


# ------------------------------------------------------------------
# Poison-Safe DM Notification Outbox Sweep (`core-scheduler-v3.md` §4.5)
# ------------------------------------------------------------------


async def sweep_unsynced_scheduled_action_notifications(
    *,
    ai_client: Optional[AIEngineClient] = None,
    engine_client: Optional[MessagingEngineClient] = None,
    session_maker: Optional[Callable[[], AsyncSession]] = None,
    ensure_personal_dm_resync: Optional[Callable[[User], Awaitable[tuple[str, str]]]] = None,
    batch_size: int = NOTIFY_SWEEP_BATCH_SIZE,
    use_advisory_lock: bool = True,
) -> dict[str, int]:
    """Drain `scheduled_action_events` DM alerts with per-event backoff & `404 force_resync` recovery."""
    counts = {
        "sent": 0,
        "resynced_404": 0,
        "retried": 0,
        "poisoned": 0,
        "skipped_locked": 0,
    }
    client = ai_client if ai_client is not None else get_optional_ai_client()
    if client is None:
        return counts

    maker = session_maker or core_database.async_session_maker
    eff_engine = engine_client
    if eff_engine is None and settings.MESSAGING_ENABLED:
        try:
            eff_engine = get_engine_client()
        except ServiceUnavailableError:
            eff_engine = None

    lock_conn = None
    try:
        # Only take a dedicated connection advisory lock when using a real engine pool (not a
        # single-connection savepoint test fixture).
        bind = getattr(maker, "kw", {}).get("bind")
        is_bound_single_conn = bind is not None and not hasattr(bind, "connect")
        if use_advisory_lock and not is_bound_single_conn:
            lock_engine = bind if hasattr(bind, "connect") else core_database.engine
            lock_conn = await lock_engine.connect()
            got_lock = bool(
                (
                    await lock_conn.execute(
                        sa.text("SELECT pg_try_advisory_lock(:key)"),
                        {"key": _NOTIFY_SWEEP_LOCK_KEY},
                    )
                ).scalar_one()
            )
            await lock_conn.commit()
            if not got_lock:
                counts["skipped_locked"] += 1
                await lock_conn.close()
                lock_conn = None
                return counts

        # Phase 1: short read TX closed completely BEFORE outbound HTTP
        async with maker() as session:
            db_now: datetime = (
                await session.execute(sa.select(sa.func.statement_timestamp()))
            ).scalar_one()
            rows = (
                await session.exec(
                    select(
                        ScheduledActionEvent,
                        ScheduledAction.owner_user_id,
                        ScheduledAction.linked_activity_id,
                    )
                    .join(
                        ScheduledAction,
                        ScheduledAction.id == ScheduledActionEvent.scheduled_action_id,
                    )
                    .where(
                        ScheduledActionEvent.notify_dm == True,  # noqa: E712
                        ScheduledActionEvent.dm_notified_at.is_(None),
                        ScheduledActionEvent.dm_notify_attempts < MAX_DM_NOTIFY_ATTEMPTS,
                        sa.func.coalesce(
                            ScheduledActionEvent.dm_next_attempt_at,
                            ScheduledActionEvent.created_at,
                        )
                        <= db_now,
                    )
                    .order_by(
                        sa.func.coalesce(
                            ScheduledActionEvent.dm_next_attempt_at,
                            ScheduledActionEvent.created_at,
                        ).asc(),
                        ScheduledActionEvent.id.asc(),
                    )
                    .limit(batch_size)
                )
            ).all()

            snapshots = [
                SimpleNamespace(
                    event_id=evt.id,
                    scheduled_action_id=evt.scheduled_action_id,
                    recipient_user_id=evt.recipient_user_id,
                    owner_user_id=owner_uid,
                    linked_activity_id=linked_aid,
                    detail=dict(evt.detail or {}),
                    attempts=evt.dm_notify_attempts,
                )
                for evt, owner_uid, linked_aid in rows
            ]

        if not snapshots:
            return counts

        # Phase 2 & 3: deliver each event independently (poison row isolated via per-event backoff)
        for snap in snapshots:
            is_owner = snap.recipient_user_id == snap.owner_user_id
            detail = snap.detail
            severity = str(detail.get("severity") or "info")
            if severity not in ("info", "success", "warning", "error"):
                severity = "info"
            payload: dict[str, Any] = {
                "idempotency_key": f"sae-{snap.event_id}",
                "headline": _clean_notification_text(
                    str(detail.get("headline") or "Scheduled action update"), 80
                ),
                "body": _clean_notification_text(
                    str(detail.get("body") or "Scheduled action state changed."), 800
                ),
                "severity": severity,
                "suggestions": (
                    _sanitize_suggestions(detail.get("suggestions")) if is_owner else []
                ),
            }
            if is_owner:
                payload["scheduled_action_id"] = str(snap.scheduled_action_id)
            if snap.linked_activity_id is not None and snap.linked_activity_id >= 1:
                payload["activity_id"] = int(snap.linked_activity_id)

            async def _dispatch_once() -> tuple[Optional[int], Optional[str]]:
                try:
                    res = await client.send_personal_dm_notification(
                        user_id=snap.recipient_user_id,
                        payload=payload,
                    )
                    return res.status_code, None
                except AIEngineUnavailableError as exc:
                    return None, str(exc)[:200]
                except Exception as exc:
                    return None, type(exc).__name__

            status_code, err_str = await _dispatch_once()

            # 404 personal_dm_not_found -> force_resync Personal DM and retry once!
            if status_code == 404:
                resync_ok = False
                try:
                    async with maker() as user_sess:
                        recipient_user = await user_sess.get(User, snap.recipient_user_id)
                        if recipient_user is not None:
                            user_sess.expunge(recipient_user)
                    if recipient_user is not None and recipient_user.is_active:
                        if ensure_personal_dm_resync is not None:
                            await ensure_personal_dm_resync(recipient_user)
                            resync_ok = True
                        elif eff_engine is not None:
                            from app.services.personal_assistant_service import (
                                PersonalAssistantService,
                            )

                            pa_svc = PersonalAssistantService(
                                engine_client=eff_engine,
                                ai_client=client,
                                session_maker=maker,
                            )
                            await pa_svc._ensure_personal_dm_for_user(
                                target_user=recipient_user,
                                force_resync=True,
                            )
                            resync_ok = True
                except Exception as exc:
                    err_str = f"force_resync_failed:{type(exc).__name__}"[:200]

                if resync_ok:
                    counts["resynced_404"] += 1
                    status_code, err_str = await _dispatch_once()

            async with maker() as upd_session:
                db_now_upd: datetime = (
                    await upd_session.execute(sa.select(sa.func.statement_timestamp()))
                ).scalar_one()
                evt_row = (
                    await upd_session.exec(
                        select(ScheduledActionEvent)
                        .where(ScheduledActionEvent.id == snap.event_id)
                        .with_for_update()
                    )
                ).first()
                if evt_row is None or evt_row.dm_notified_at is not None:
                    await upd_session.rollback()
                    continue

                if status_code in (200, 202):
                    evt_row.dm_notified_at = db_now_upd
                    evt_row.dm_next_attempt_at = None
                    evt_row.dm_last_error = None
                    upd_session.add(evt_row)
                    await upd_session.commit()
                    counts["sent"] += 1
                else:
                    next_attempts = min(MAX_DM_NOTIFY_ATTEMPTS, evt_row.dm_notify_attempts + 1)
                    evt_row.dm_notify_attempts = next_attempts
                    evt_row.dm_last_error = (
                        err_str or f"http_{status_code}"
                    )[:200]
                    if next_attempts < MAX_DM_NOTIFY_ATTEMPTS:
                        evt_row.dm_next_attempt_at = db_now_upd + _dm_notify_backoff_delta(
                            next_attempts
                        )
                        counts["retried"] += 1
                    else:
                        evt_row.dm_next_attempt_at = None
                        counts["poisoned"] += 1
                    upd_session.add(evt_row)
                    await upd_session.commit()
    finally:
        if lock_conn is not None:
            try:
                await lock_conn.execute(
                    sa.text("SELECT pg_advisory_unlock(:key)"),
                    {"key": _NOTIFY_SWEEP_LOCK_KEY},
                )
                await lock_conn.commit()
            except Exception:
                pass
            await lock_conn.close()

    return counts


# ------------------------------------------------------------------
# FK/Outbox-Safe Daily Retention Sweep (`core-scheduler-v3.md` §4.5)
# ------------------------------------------------------------------


async def sweep_terminal_scheduled_actions(
    *,
    session_maker: Optional[Callable[[], AsyncSession]] = None,
    retention_days: Optional[int] = None,
    batch_size: int = 200,
    max_batches: int = 25,
    use_advisory_lock: bool = True,
) -> dict[str, int]:
    """Delete terminal `scheduled_actions` older than `retention_days` (FK & outbox safe).

    Deletes children before parents (`ORDER BY chain_depth DESC, id ASC`) and strictly skips:
        1. Any terminal row still referenced by a child (`depends_on_schedule_id`).
        2. Any terminal row with unsent deliverable DM alerts (`dm_notify_attempts < 10`).
    """
    counts = {"deleted": 0, "skipped_locked": 0}
    maker = session_maker or core_database.async_session_maker
    days = retention_days if retention_days is not None else settings.AI_SCHEDULED_ACTION_RETENTION_DAYS

    lock_conn = None
    try:
        bind = getattr(maker, "kw", {}).get("bind")
        is_bound_single_conn = bind is not None and not hasattr(bind, "connect")
        if use_advisory_lock and not is_bound_single_conn:
            lock_engine = bind if hasattr(bind, "connect") else core_database.engine
            lock_conn = await lock_engine.connect()
            got_lock = bool(
                (
                    await lock_conn.execute(
                        sa.text("SELECT pg_try_advisory_lock(:key)"),
                        {"key": _RETENTION_SWEEP_LOCK_KEY},
                    )
                ).scalar_one()
            )
            await lock_conn.commit()
            if not got_lock:
                counts["skipped_locked"] += 1
                await lock_conn.close()
                lock_conn = None
                return counts

        for _ in range(max_batches):
            async with maker() as session:
                db_now: datetime = (
                    await session.execute(sa.select(sa.func.statement_timestamp()))
                ).scalar_one()
                cutoff = db_now - timedelta(days=days)
                child_alias = sa.orm.aliased(ScheduledAction)
                has_child = (
                    select(child_alias.id)
                    .where(child_alias.depends_on_schedule_id == ScheduledAction.id)
                    .exists()
                )
                has_unsent_dm = (
                    select(ScheduledActionEvent.id)
                    .where(
                        ScheduledActionEvent.scheduled_action_id == ScheduledAction.id,
                        ScheduledActionEvent.notify_dm == True,  # noqa: E712
                        ScheduledActionEvent.dm_notified_at.is_(None),
                        ScheduledActionEvent.dm_notify_attempts < MAX_DM_NOTIFY_ATTEMPTS,
                    )
                    .exists()
                )
                candidate_ids = list(
                    (
                        await session.exec(
                            select(ScheduledAction.id)
                            .where(
                                ScheduledAction.status.in_(TERMINAL_SCHEDULE_STATUSES),
                                ScheduledAction.updated_at < cutoff,
                                ~has_child,
                                ~has_unsent_dm,
                            )
                            .order_by(
                                ScheduledAction.chain_depth.desc(),
                                ScheduledAction.id.asc(),
                            )
                            .limit(batch_size)
                        )
                    ).all()
                )
                if not candidate_ids:
                    await session.rollback()
                    break

                del_res = await session.execute(
                    sa.delete(ScheduledAction).where(
                        ScheduledAction.id.in_(candidate_ids),
                        ~has_child,
                        ~has_unsent_dm,
                    )
                )
                await session.commit()
                deleted_now = int(del_res.rowcount or 0)
                counts["deleted"] += deleted_now
                if deleted_now == 0:
                    break
    finally:
        if lock_conn is not None:
            try:
                await lock_conn.execute(
                    sa.text("SELECT pg_advisory_unlock(:key)"),
                    {"key": _RETENTION_SWEEP_LOCK_KEY},
                )
                await lock_conn.commit()
            except Exception:
                pass
            await lock_conn.close()

    return counts
