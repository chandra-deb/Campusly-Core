"""Core Assistant Service: org/activity linking, enablement, viewer statuses, and M2 Leader Panel proxy.

Invariants:
    - Simple authorization rule: active organization PRESIDENT (real or acting) OR the creator
      of the activity can enable the assistant or link/unlink activities.
    - Leader Panel proxy endpoints enforce Messaging group membership / `manager` role
      before calling AI Engine and bind `actor_id = caller.id` in the Core -> AI JWT.
    - Zero database transactions are held open across Messaging Engine or AI Engine HTTP calls.
    - AI Engine outages return 503 `assistant_unavailable` cleanly without breaking group chat.
"""
from __future__ import annotations

import asyncio
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import logging
import re
import threading
import time
from typing import Any, Callable, Optional, Sequence
import uuid

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import selectinload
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
from app.ai.tokens import format_org_agent_sub, format_org_id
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
    EngineMember,
    MessagingEngineClient,
)
from app.models.activity import Activity
from app.models.activity_registration import ActivityRegistration
from app.models.activity_session import ActivitySession
from app.services.activity_cluster_service import get_eligible_sessions_batch
from app.utils.datetime_utils import ensure_timezone_aware
from app.models.attendance_check import AttendanceCheck
from app.models.attendance_window import AttendanceWindow
from app.models.enums import (
    ActivityEntryMode,
    ActivityStatus,
    OrgRole,
    RegistrationStatus,
    SessionStatus,
    UserType,
    WaitlistStatus,
)
from app.models.messaging import MessagingGroup, MessagingGroupActivity
from app.models.organization import Organization
from app.models.organization_role import OrganizationRole
from app.models.registration_waitlist import RegistrationWaitlist
from app.models.student import Student
from app.models.team_registration import (
    ActivityTeam,
    ActivityTeamMembership,
    CONFIRMED_TEAM_STATUSES,
)
from app.models.user import User
from app.schemas.messaging import (
    ActivityGroupItem,
    ActivityGroupsResponse,
    DraftReplyRequest,
    DraftReplyResponse,
    EligibleActivitiesResponse,
    EligibleActivityItem,
    EnableAssistantResponse,
    LedGroupItem,
    LinkedActivitiesResponse,
    LinkedActivitySummary,
    ViewerActivityStatusItem,
    ViewerStatusesResponse,
)
from app.services.ai_tools_service import (
    PUBLIC_ACTIVITY_STATUSES,
    build_public_activity,
)
from app.services.permission_service import (
    POWER_ACTIVITY_READ_INTERNAL,
    POWER_GROUP_ASSISTANT_MANAGE,
    PermissionService,
)
from app.services.registration_service import RegistrationService

logger = logging.getLogger(__name__)

_LINKABLE_EXCLUDED_STATUSES = (ActivityStatus.CANCELLED, ActivityStatus.ARCHIVED)
_ACTIVITY_GROUPS_CONCURRENCY = 8
_DRAFT_RATE_WINDOW_SECONDS = 60.0
_MAX_DRAFT_LED_GROUPS = 50
_SAFE_AI_ERROR_CODE_RE = re.compile(r"^[a-z0-9_]{1,64}$")


class _SlidingWindowRateLimiter:
    """Thread-safe in-memory per-user sliding-window rate limiter using monotonic time."""

    def __init__(self, *, window_seconds: float = _DRAFT_RATE_WINDOW_SECONDS) -> None:
        self._window_seconds = window_seconds
        self._lock = threading.Lock()
        self._hits: dict[str, deque[float]] = {}

    def check_and_record(self, key: str, *, limit: int) -> bool:
        now = time.monotonic()
        cutoff = now - self._window_seconds
        with self._lock:
            bucket = self._hits.get(key)
            if bucket is None:
                bucket = deque()
                self._hits[key] = bucket
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= limit:
                return False
            bucket.append(now)
            # Opportunistically prune empty buckets if the map grows large.
            if len(self._hits) > 1024:
                stale_keys = [
                    k for k, dq in self._hits.items()
                    if k != key and (not dq or dq[-1] <= cutoff)
                ]
                for stale_k in stale_keys:
                    self._hits.pop(stale_k, None)
            return True

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


_draft_reply_rate_limiter = _SlidingWindowRateLimiter()


def reset_draft_reply_rate_limit() -> None:
    """Clear in-memory DM draft-reply rate-limit buckets (test helper)."""
    _draft_reply_rate_limiter.reset()


@dataclass(frozen=True)
class _LedGroupRecord:
    item: LedGroupItem
    group_uuid: uuid.UUID
    conv_uuid: uuid.UUID
    org_id: int
    agent_sub: str
    effective_mode: str
    assistant_joined_seq: int
    needs_sync: bool


@dataclass(frozen=True)
class _UnsyncedGroupSnapshot:
    id: uuid.UUID
    org_id: int
    conversation_id: uuid.UUID
    agent_sub: str
    effective_mode: str
    assistant_joined_seq: int


class AssistantProxyHTTPError(Exception):
    """Structured error envelope for Leader Panel / Personal Assistant proxy endpoints."""

    def __init__(
        self,
        status_code: int,
        code: str,
        message: Optional[str] = None,
        extra: Optional[dict[str, Any]] = None,
    ) -> None:
        super().__init__(message or code)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.extra = extra


def _parse_uuid_or_not_found(raw: str) -> uuid.UUID:
    try:
        return uuid.UUID(raw)
    except (ValueError, TypeError):
        raise NotFoundError("Group not found") from None


def _find_human_member(members: Sequence[EngineMember], user_id: str) -> Optional[EngineMember]:
    target = f"human:{user_id}"
    for m in members:
        if m.principal == target:
            return m
    return None


def _first_session_venue(sessions: Sequence[ActivitySession]) -> Optional[str]:
    active = [s for s in sessions if s.status != SessionStatus.CANCELLED]
    if not active:
        return None
    active.sort(key=lambda s: (s.session_number, s.start_time))
    return active[0].location


def _registration_mode_label(activity: Activity) -> str:
    if activity.entry_mode == ActivityEntryMode.WALK_IN:
        return "walk_in"
    return "team" if activity.registration_mode == "TEAM" else "individual"


def _to_linked_summary(
    activity: Activity, sessions: Sequence[ActivitySession]
) -> LinkedActivitySummary:
    assert activity.id is not None
    return LinkedActivitySummary(
        id=activity.id,
        org_id=activity.org_id,
        title=activity.title,
        status=activity.status.value,
        start_date=activity.start_date,
        end_date=activity.end_date,
        registration_close=activity.registration_close,
        venue=_first_session_venue(sessions),
        registration_mode=_registration_mode_label(activity),
    )


async def is_active_org_president(
    session: AsyncSession, *, user_id: str, org_id: int
) -> bool:
    """Return True if `user_id` holds an active PRESIDENT role (real or acting) for active `org_id`."""
    stmt = (
        select(OrganizationRole.id)
        .join(Student, Student.id == OrganizationRole.student_id)
        .join(Organization, Organization.id == OrganizationRole.org_id)
        .where(
            Student.user_id == user_id,
            OrganizationRole.org_id == org_id,
            OrganizationRole.role == OrgRole.PRESIDENT,
            OrganizationRole.is_active == True,  # noqa: E712
            Organization.is_active == True,  # noqa: E712
        )
        .limit(1)
    )
    return (await session.exec(stmt)).first() is not None


async def resolve_and_authorize_org_activities(
    session: AsyncSession,
    *,
    caller: User,
    org_id: Optional[int],
    activity_ids: Sequence[int],
    require_org: bool,
    existing_group_id: Optional[uuid.UUID] = None,
    allow_creator_fallback: bool = True,
) -> tuple[Optional[int], list[int]]:
    """Validate optional org_id / activity_ids and enforce `group_assistant.manage` OR creator rule.

    Authorization runs BEFORE revealing activity existence/status/org-mismatch to
    unauthorized callers so activity IDs cannot be probed.
    Non-authorized activity creators (when `allow_creator_fallback=True`) may link or enable
    assistants only for groups covering activities they created (never org-wide `activity_ids=[]`
    without linked activities).
    Returns `(resolved_org_id, ordered_unique_activity_ids)`.
    """
    unique_aids: list[int] = []
    seen: set[int] = set()
    for raw_aid in activity_ids:
        if isinstance(raw_aid, bool) or not isinstance(raw_aid, int) or raw_aid < 1:
            raise ValidationError("activity_ids must contain positive integers")
        if raw_aid not in seen:
            seen.add(raw_aid)
            unique_aids.append(raw_aid)

    if len(unique_aids) > 20:
        raise ValidationError("At most 20 activities may be linked to one group")

    if org_id is None and not unique_aids:
        if require_org:
            raise ValidationError(
                "org_id or at least one activity_id is required to enable the assistant"
            )
        return None, []

    is_admin = caller.is_active and caller.user_type == UserType.ADMIN
    authorized_orgs = await PermissionService.list_authorized_organizations(session, caller)
    assistant_org_ids = {
        o.org_id
        for o in authorized_orgs
        if POWER_GROUP_ASSISTANT_MANAGE in o.powers
    }

    activities: list[Activity] = []
    if unique_aids:
        rows = (
            await session.exec(select(Activity).where(Activity.id.in_(unique_aids)))
        ).all()
        by_id = {a.id: a for a in rows if a.id is not None}

        # Authorize BEFORE leaking existence, status, or cross-org details.
        for aid in unique_aids:
            act = by_id.get(aid)
            if act is None:
                if is_admin or (org_id is not None and org_id in assistant_org_ids):
                    raise NotFoundError(f"Activity {aid} not found")
                raise AuthorizationError(
                    "Only an authorized organization assistant manager or the activity creator can enable the assistant or link activities"
                )
            has_org_power = act.org_id in assistant_org_ids
            is_allowed_creator = allow_creator_fallback and act.created_by == caller.id
            if not is_admin and not has_org_power and not is_allowed_creator:
                raise AuthorizationError(
                    "Only an authorized organization assistant manager or the activity creator can enable the assistant or link activities"
                )
            activities.append(act)

        for act in activities:
            if act.status in _LINKABLE_EXCLUDED_STATUSES:
                raise ValidationError(f"Cannot link {act.status.value.lower()} activity {act.id}")

        org_ids = {act.org_id for act in activities}
        if len(org_ids) > 1:
            raise ValidationError("All linked activities must belong to the same organization")
        inferred_org_id = next(iter(org_ids))
        if org_id is not None and org_id != inferred_org_id:
            raise ConflictError("activity_ids do not belong to the specified org_id")
        resolved_org_id = inferred_org_id
    else:
        assert org_id is not None
        resolved_org_id = org_id
        if not is_admin and resolved_org_id not in assistant_org_ids:
            has_linked_created_act = None
            if allow_creator_fallback and existing_group_id is not None:
                has_linked_created_act = (
                    await session.exec(
                        select(Activity.id)
                        .join(
                            MessagingGroupActivity,
                            MessagingGroupActivity.activity_id == Activity.id,
                        )
                        .where(
                            MessagingGroupActivity.group_id == existing_group_id,
                            Activity.org_id == resolved_org_id,
                            Activity.created_by == caller.id,
                            Activity.status.notin_(_LINKABLE_EXCLUDED_STATUSES),
                        )
                        .limit(1)
                    )
                ).first()
            if has_linked_created_act is None:
                raise AuthorizationError(
                    "Only an authorized organization assistant manager can enable an org-wide assistant without linked activities"
                )

    org = (
        await session.exec(
            select(Organization).where(
                Organization.id == resolved_org_id,
                Organization.is_active == True,  # noqa: E712
            )
        )
    ).first()
    if org is None:
        raise NotFoundError("Organization not found")

    return resolved_org_id, unique_aids


async def load_linked_activities(
    session: AsyncSession,
    group_id: uuid.UUID,
    *,
    public_only: bool = False,
) -> list[LinkedActivitySummary]:
    """Load linked activities for a group with effective Host sessions, ordered by activity_id ASC."""
    stmt = (
        select(Activity)
        .join(MessagingGroupActivity, MessagingGroupActivity.activity_id == Activity.id)
        .where(MessagingGroupActivity.group_id == group_id)
    )
    if public_only:
        stmt = stmt.where(Activity.status.in_(PUBLIC_ACTIVITY_STATUSES))
    rows = list((await session.exec(stmt.order_by(Activity.id.asc()))).all())
    act_ids = [int(act.id) for act in rows if act.id is not None]
    sessions_by_act = await get_eligible_sessions_batch(
        session, act_ids, include_cancelled=False
    )
    return [
        _to_linked_summary(act, sessions_by_act.get(int(act.id), []))
        for act in rows
        if act.id is not None
    ]


class AIAssistantService:
    """Handles group assistant enablement, linked activities, viewer statuses, and M2 proxy."""

    def __init__(
        self,
        *,
        engine_client: MessagingEngineClient,
        ai_client: Optional[AIEngineClient] = None,
        session_maker: Optional[Callable[[], AsyncSession]] = None,
    ) -> None:
        self._engine = engine_client
        self._ai = ai_client
        self._session_maker_override = session_maker

    def _open_session(self) -> AsyncSession:
        maker = self._session_maker_override or core_database.async_session_maker
        return maker()

    async def _db_now(self, session: AsyncSession) -> datetime:
        result = await session.execute(sa.select(sa.func.statement_timestamp()))
        return result.scalar_one()

    async def _require_active_group_member(
        self, *, caller: User, conversation_id: str
    ) -> tuple[uuid.UUID, uuid.UUID, Optional[int], bool, Optional[str], bool]:
        """Verify active group + live Messaging human membership (zero DB tx across HTTP).

        Returns `(group_id, conv_uuid, org_id, assistant_enabled, agent_sub, is_messaging_manager)`.
        """
        conv_uuid = _parse_uuid_or_not_found(conversation_id)
        async with self._open_session() as session:
            group = (
                await session.exec(
                    select(MessagingGroup).where(
                        MessagingGroup.conversation_id == conv_uuid,
                        MessagingGroup.status == "active",
                    )
                )
            ).first()
            if group is None:
                raise NotFoundError("Group not found")
            group_id = group.id
            org_id = group.org_id
            assistant_enabled = group.assistant_enabled
            agent_sub = group.agent_sub

        try:
            members = await self._engine.list_all_members_as_service(str(conv_uuid))
        except EngineHTTPStatusError as exc:
            if exc.status_code == 404:
                raise NotFoundError("Group not found") from None
            raise ServiceUnavailableError("Messaging service temporarily unavailable") from None
        except EngineError:
            raise ServiceUnavailableError("Messaging service temporarily unavailable") from None

        caller_member = _find_human_member(members, caller.id)
        if caller_member is None:
            raise NotFoundError("Group not found")
        is_messaging_manager = caller_member.role == "manager"
        return group_id, conv_uuid, org_id, assistant_enabled, agent_sub, is_messaging_manager

    # ------------------------------------------------------------------
    # Eligible Activities & Activity -> Groups Discovery
    # ------------------------------------------------------------------

    async def list_eligible_activities(self, *, caller: User) -> EligibleActivitiesResponse:
        """List non-cancelled/non-archived activities in active orgs where caller holds
        `group_assistant.manage` OR `Activity.created_by == caller.id`.
        """
        async with self._open_session() as session:
            authorized_orgs = await PermissionService.list_authorized_organizations(
                session, caller
            )
            assistant_org_ids = [
                o.org_id
                for o in authorized_orgs
                if POWER_GROUP_ASSISTANT_MANAGE in o.powers
            ]
            cond = Activity.created_by == caller.id
            if assistant_org_ids:
                cond = sa.or_(cond, Activity.org_id.in_(assistant_org_ids))

            rows = list(
                (
                    await session.exec(
                        select(Activity, Organization.name)
                        .join(Organization, Organization.id == Activity.org_id)
                        .where(
                            cond,
                            Organization.is_active == True,  # noqa: E712
                            Activity.status.notin_(_LINKABLE_EXCLUDED_STATUSES),
                        )
                        .order_by(Activity.id.desc())
                    )
                ).all()
            )
            act_ids = [int(act.id) for act, _ in rows if act.id is not None]
            sessions_by_act = await get_eligible_sessions_batch(
                session, act_ids, include_cancelled=False
            )

        return EligibleActivitiesResponse(
            activities=[
                EligibleActivityItem(
                    id=act.id,
                    org_id=act.org_id,
                    org_name=org_name,
                    title=act.title,
                    description=act.description,
                    status=act.status.value,
                    start_date=act.start_date,
                    end_date=act.end_date,
                    registration_close=act.registration_close,
                    venue=_first_session_venue(sessions_by_act.get(int(act.id), [])),
                    registration_mode=_registration_mode_label(act),
                )
                for act, org_name in rows
                if act.id is not None
            ]
        )

    async def list_activity_groups(
        self, *, caller: User, activity_id: int
    ) -> ActivityGroupsResponse:
        """List active groups linked to `activity_id` where the caller is a current member.

        Non-public activities (DRAFT, CANCELLED, ARCHIVED) return 404 unless the caller
        is the activity creator or holds `activity.read_internal` on the activity.
        """
        async with self._open_session() as session:
            act = await session.get(Activity, activity_id)
            if act is None:
                raise NotFoundError("Activity not found")
            activity_title = act.title
            if act.status not in PUBLIC_ACTIVITY_STATUSES:
                can_view = (
                    act.created_by == caller.id
                    or await PermissionService.can(
                        session,
                        caller,
                        POWER_ACTIVITY_READ_INTERNAL,
                        resource=act,
                    )
                )
                if not can_view:
                    raise NotFoundError("Activity not found")

            groups = list(
                (
                    await session.exec(
                        select(MessagingGroup)
                        .join(
                            MessagingGroupActivity,
                            MessagingGroupActivity.group_id == MessagingGroup.id,
                        )
                        .where(
                            MessagingGroupActivity.activity_id == activity_id,
                            MessagingGroup.status == "active",
                            MessagingGroup.conversation_id.is_not(None),
                        )
                        .order_by(MessagingGroup.created_at.desc())
                    )
                ).all()
            )

        if not groups:
            return ActivityGroupsResponse(
                activity_id=activity_id,
                activity_title=activity_title,
                groups=[],
            )

        sem = asyncio.Semaphore(_ACTIVITY_GROUPS_CONCURRENCY)

        async def _check(group: MessagingGroup) -> Optional[ActivityGroupItem]:
            assert group.conversation_id is not None
            async with sem:
                try:
                    members = await self._engine.list_all_members_as_service(
                        str(group.conversation_id)
                    )
                except EngineHTTPStatusError as exc:
                    if exc.status_code == 404:
                        return None
                    raise ServiceUnavailableError("Messaging service temporarily unavailable") from None
                except EngineError:
                    raise ServiceUnavailableError("Messaging service temporarily unavailable") from None
            if _find_human_member(members, caller.id) is None:
                return None
            human_count = sum(1 for m in members if m.kind == "human")
            return ActivityGroupItem(
                conversation_id=str(group.conversation_id),
                name=group.name,
                description=group.description,
                member_count=human_count,
                assistant_enabled=group.assistant_enabled,
            )

        checked = await asyncio.gather(*(_check(g) for g in groups))
        return ActivityGroupsResponse(
            activity_id=activity_id,
            activity_title=activity_title,
            groups=[item for item in checked if item is not None],
        )

    # ------------------------------------------------------------------
    # Assistant Enablement on an Existing Group
    # ------------------------------------------------------------------

    async def _rollback_enable_binding(
        self,
        *,
        group_id: uuid.UUID,
        prev_org_id: Optional[int],
        prev_agent_sub: Optional[str],
        prev_initial_mode: str,
        clear_enabled: bool = False,
    ) -> None:
        """Restore pre-enablement binding columns if enablement fails before completion."""
        async with self._open_session() as session:
            row = (
                await session.exec(
                    select(MessagingGroup)
                    .where(MessagingGroup.id == group_id)
                    .with_for_update()
                )
            ).first()
            if row is None or row.status != "active":
                return
            if not clear_enabled and row.assistant_enabled:
                return
            row.assistant_enabled = False
            row.agent_sub = prev_agent_sub
            row.assistant_joined_seq = 0
            row.assistant_initial_mode = prev_initial_mode
            if prev_org_id is None:
                has_linked = (
                    await session.exec(
                        select(MessagingGroupActivity.activity_id)
                        .where(MessagingGroupActivity.group_id == group_id)
                        .limit(1)
                    )
                ).first()
                if has_linked is None:
                    row.org_id = None
            row.updated_at = await self._db_now(session)
            session.add(row)
            await session.commit()

    async def enable_assistant(
        self,
        *,
        caller: User,
        conversation_id: str,
        org_id: Optional[int],
        activity_ids: Sequence[int],
        mode: str = "auto",
    ) -> EnableAssistantResponse:
        """Two-phase lock-first enablement: bind org before Messaging/AI calls to prevent rogue agents."""
        if self._ai is None:
            raise ServiceUnavailableError("AI Engine integration is disabled")

        (
            group_id,
            conv_uuid,
            existing_org_id,
            _,
            _,
            is_messaging_manager,
        ) = await self._require_active_group_member(
            caller=caller, conversation_id=conversation_id
        )

        # Tx 1 (lock messaging_groups FOR UPDATE BEFORE Messaging HTTP!):
        # Validate permissions and atomically bind org_id + agent_sub + assistant_initial_mode.
        effective_org_arg = org_id if org_id is not None else existing_org_id
        async with self._open_session() as session:
            row = (
                await session.exec(
                    select(MessagingGroup)
                    .where(MessagingGroup.id == group_id)
                    .with_for_update()
                )
            ).first()
            if row is None or row.status != "active":
                raise NotFoundError("Group not found")

            if not is_messaging_manager:
                if row.org_id is None or not await PermissionService.can(
                    session,
                    caller,
                    POWER_GROUP_ASSISTANT_MANAGE,
                    org_id=row.org_id,
                ):
                    raise AuthorizationError(
                        "Only group managers or authorized organization assistant managers can enable the assistant"
                    )

            target_org_arg = org_id if org_id is not None else row.org_id
            resolved_org_id, unique_aids = await resolve_and_authorize_org_activities(
                session,
                caller=caller,
                org_id=target_org_arg if target_org_arg is not None else effective_org_arg,
                activity_ids=activity_ids,
                require_org=True,
                existing_group_id=group_id,
                allow_creator_fallback=is_messaging_manager,
            )
            assert resolved_org_id is not None
            if row.org_id is not None and row.org_id != resolved_org_id:
                raise ConflictError("Group is already bound to a different organization")

            was_already_enabled = row.assistant_enabled
            prev_org_id = row.org_id
            prev_agent_sub = row.agent_sub
            prev_initial_mode = row.assistant_initial_mode
            agent_sub = format_org_agent_sub(resolved_org_id)
            now_ts = await self._db_now(session)
            row.org_id = resolved_org_id
            row.agent_sub = agent_sub
            if not was_already_enabled or row.assistant_synced_at is None:
                row.assistant_initial_mode = mode
            row.updated_at = now_ts
            session.add(row)
            await session.commit()

        # HTTP 1 (zero DB tx open): add org agent to Messaging Engine (idempotent 204),
        # then capture the room's current last_seq so pre-join history is never exposed to the LLM.
        joined_seq = 0
        try:
            await self._engine.add_agent_member(str(conv_uuid), agent_sub)
        except EngineHTTPStatusError as exc:
            if not was_already_enabled:
                await self._rollback_enable_binding(
                    group_id=group_id,
                    prev_org_id=prev_org_id,
                    prev_agent_sub=prev_agent_sub,
                    prev_initial_mode=prev_initial_mode,
                )
            if exc.status_code == 404:
                raise NotFoundError("Group not found") from None
            raise ServiceUnavailableError("Messaging service temporarily unavailable") from None
        except EngineError:
            if not was_already_enabled:
                await self._rollback_enable_binding(
                    group_id=group_id,
                    prev_org_id=prev_org_id,
                    prev_agent_sub=prev_agent_sub,
                    prev_initial_mode=prev_initial_mode,
                )
            raise ServiceUnavailableError("Messaging service temporarily unavailable") from None

        if not was_already_enabled:
            try:
                joined_seq = await self._engine.get_agent_last_seq(str(conv_uuid), agent_sub)
            except EngineHTTPStatusError as exc:
                try:
                    await self._engine.remove_agent_member(str(conv_uuid), agent_sub)
                except EngineError:
                    logger.warning(
                        "Failed to roll back agent member after history read failure: group_id=%s",
                        str(group_id),
                    )
                await self._rollback_enable_binding(
                    group_id=group_id,
                    prev_org_id=prev_org_id,
                    prev_agent_sub=prev_agent_sub,
                    prev_initial_mode=prev_initial_mode,
                )
                if exc.status_code == 404:
                    raise NotFoundError("Group not found") from None
                raise ServiceUnavailableError("Messaging service temporarily unavailable") from None
            except EngineError:
                try:
                    await self._engine.remove_agent_member(str(conv_uuid), agent_sub)
                except EngineError:
                    logger.warning(
                        "Failed to roll back agent member after history read error: group_id=%s",
                        str(group_id),
                    )
                await self._rollback_enable_binding(
                    group_id=group_id,
                    prev_org_id=prev_org_id,
                    prev_agent_sub=prev_agent_sub,
                    prev_initial_mode=prev_initial_mode,
                )
                raise ServiceUnavailableError("Messaging service temporarily unavailable") from None

        # Tx 2: flip assistant_enabled=True, persist assistant_joined_seq, and link activities.
        async with self._open_session() as session:
            row = (
                await session.exec(
                    select(MessagingGroup)
                    .where(MessagingGroup.id == group_id)
                    .with_for_update()
                )
            ).first()
            if row is None or row.status != "active":
                raise NotFoundError("Group not found")
            if row.org_id != resolved_org_id:
                raise ConflictError("Group is already bound to a different organization")

            now_ts = await self._db_now(session)
            row.assistant_enabled = True
            row.agent_sub = agent_sub
            if not was_already_enabled:
                row.assistant_joined_seq = joined_seq
            row.updated_at = now_ts
            session.add(row)
            await session.flush()

            for aid in unique_aids:
                stmt = (
                    pg_insert(MessagingGroupActivity)
                    .values(
                        group_id=group_id,
                        activity_id=aid,
                        linked_by_user_id=caller.id,
                        created_at=now_ts,
                    )
                    .on_conflict_do_nothing(index_elements=["group_id", "activity_id"])
                )
                await session.execute(stmt)

            linked = await load_linked_activities(session, group_id)
            already_synced = row.assistant_synced_at is not None
            effective_mode = row.assistant_last_mode or row.assistant_initial_mode
            effective_joined_seq = row.assistant_joined_seq
            await session.commit()

        # HTTP 2 (zero DB tx open): best-effort AI Engine registration with delete-race guard.
        assistant_synced = already_synced
        try:
            await self._ai.register_group(
                group_id=str(group_id),
                org_id=format_org_id(resolved_org_id),
                conversation_id=str(conv_uuid),
                agent_sub=agent_sub,
                agent_joined_seq=effective_joined_seq,
                mode=effective_mode,
                actor_id=caller.id,
            )
        except AIEngineConflictError:
            if not was_already_enabled:
                await self._rollback_enable_binding(
                    group_id=group_id,
                    prev_org_id=prev_org_id,
                    prev_agent_sub=prev_agent_sub,
                    prev_initial_mode=prev_initial_mode,
                    clear_enabled=True,
                )
                try:
                    await self._engine.remove_agent_member(str(conv_uuid), agent_sub)
                except EngineError:
                    logger.warning(
                        "Failed to roll back agent member after AI conflict: group_id=%s",
                        str(group_id),
                    )
            raise ConflictError("Group assistant registration conflict in AI Engine") from None
        except AIEngineError:
            logger.warning(
                "Deferred AI Engine registration on enable_assistant: group_id=%s",
                str(group_id),
            )
        else:
            concurrently_deleted = False
            async with self._open_session() as session:
                row = (
                    await session.exec(
                        select(MessagingGroup)
                        .where(MessagingGroup.id == group_id)
                        .with_for_update()
                    )
                ).first()
                if row is not None and row.status == "active":
                    row.assistant_synced_at = await self._db_now(session)
                    session.add(row)
                    await session.commit()
                    assistant_synced = True
                else:
                    concurrently_deleted = True
            if concurrently_deleted:
                try:
                    await self._ai.delete_group(group_id=str(group_id), actor_id=caller.id)
                except AIEngineError:
                    logger.warning(
                        "Compensating AI delete_group failed after concurrent deletion: group_id=%s",
                        str(group_id),
                    )
                raise NotFoundError("Group not found")

        return EnableAssistantResponse(
            conversation_id=str(conv_uuid),
            group_id=str(group_id),
            org_id=resolved_org_id,
            assistant_enabled=True,
            agent_sub=agent_sub,
            assistant_synced=assistant_synced,
            linked_activities=linked,
        )

    # ------------------------------------------------------------------
    # Linked Activities CRUD
    # ------------------------------------------------------------------

    async def link_activity(
        self, *, caller: User, conversation_id: str, activity_id: int
    ) -> LinkedActivitiesResponse:
        """Link an org activity to an active group (`group_assistant.manage` OR manager + creator)."""
        (
            group_id,
            conv_uuid,
            _,
            _,
            _,
            is_messaging_manager,
        ) = await self._require_active_group_member(
            caller=caller, conversation_id=conversation_id
        )

        async with self._open_session() as session:
            row = (
                await session.exec(
                    select(MessagingGroup)
                    .where(MessagingGroup.id == group_id)
                    .with_for_update()
                )
            ).first()
            if row is None or row.status != "active":
                raise NotFoundError("Group not found")

            if not is_messaging_manager:
                if row.org_id is None or not await PermissionService.can(
                    session,
                    caller,
                    POWER_GROUP_ASSISTANT_MANAGE,
                    org_id=row.org_id,
                ):
                    raise AuthorizationError(
                        "Only group managers or authorized organization assistant managers can link activities"
                    )

            resolved_org_id, unique_aids = await resolve_and_authorize_org_activities(
                session,
                caller=caller,
                org_id=row.org_id,
                activity_ids=[activity_id],
                require_org=True,
                allow_creator_fallback=is_messaging_manager,
            )
            assert resolved_org_id is not None and len(unique_aids) == 1
            if row.org_id is not None and row.org_id != resolved_org_id:
                raise ConflictError("Cannot link an activity from a different organization")

            now_ts = await self._db_now(session)
            if row.org_id is None:
                row.org_id = resolved_org_id
                row.updated_at = now_ts
                session.add(row)
                await session.flush()

            stmt = (
                pg_insert(MessagingGroupActivity)
                .values(
                    group_id=group_id,
                    activity_id=unique_aids[0],
                    linked_by_user_id=caller.id,
                    created_at=now_ts,
                )
                .on_conflict_do_nothing(index_elements=["group_id", "activity_id"])
            )
            await session.execute(stmt)
            linked = await load_linked_activities(session, group_id)
            await session.commit()

        return LinkedActivitiesResponse(
            conversation_id=str(conv_uuid),
            org_id=resolved_org_id,
            linked_activities=linked,
        )

    async def unlink_activity(
        self, *, caller: User, conversation_id: str, activity_id: int
    ) -> None:
        """Idempotently unlink an activity from an active group."""
        (
            group_id,
            _,
            existing_org_id,
            _,
            _,
            is_messaging_manager,
        ) = await self._require_active_group_member(
            caller=caller, conversation_id=conversation_id
        )

        async with self._open_session() as session:
            row = (
                await session.exec(
                    select(MessagingGroup)
                    .where(MessagingGroup.id == group_id)
                    .with_for_update(read=True)
                )
            ).first()
            if row is None or row.status != "active":
                raise NotFoundError("Group not found")

            target_org_id = row.org_id if row.org_id is not None else existing_org_id
            activity = await session.get(Activity, activity_id)
            allowed = False
            if target_org_id is not None and await PermissionService.can(
                session,
                caller,
                POWER_GROUP_ASSISTANT_MANAGE,
                org_id=target_org_id,
            ):
                allowed = True
            elif (
                is_messaging_manager
                and activity is not None
                and activity.created_by == caller.id
            ):
                allowed = True
            if not allowed:
                raise AuthorizationError(
                    "Only an authorized organization assistant manager or a group manager who created the activity can unlink activities"
                )

            await session.execute(
                sa.delete(MessagingGroupActivity).where(
                    MessagingGroupActivity.group_id == group_id,
                    MessagingGroupActivity.activity_id == activity_id,
                )
            )
            await session.commit()

    # ------------------------------------------------------------------
    # Private Viewer Top Activity Status Bar
    # ------------------------------------------------------------------

    async def get_viewer_statuses(
        self, *, caller: User, conversation_id: str
    ) -> ViewerStatusesResponse:
        """Return ONLY the authenticated caller's private status for linked visible activities."""
        conv_uuid = _parse_uuid_or_not_found(conversation_id)

        async with self._open_session() as session:
            group = (
                await session.exec(
                    select(MessagingGroup).where(
                        MessagingGroup.conversation_id == conv_uuid,
                        MessagingGroup.status == "active",
                    )
                )
            ).first()
            if group is None:
                raise NotFoundError("Group not found")
            group_id = group.id

        # Verify membership via Messaging Engine (ZERO DB tx open!).
        try:
            is_member = await self._engine.check_human_membership(str(conv_uuid), caller.id)
        except EngineError:
            raise ServiceUnavailableError("Messaging service temporarily unavailable") from None
        if not is_member:
            raise NotFoundError("Group not found")

        now_utc = datetime.now(timezone.utc)
        statuses: list[ViewerActivityStatusItem] = []

        async with self._open_session() as session:
            activities = list(
                (
                    await session.exec(
                        select(Activity)
                        .join(
                            MessagingGroupActivity,
                            MessagingGroupActivity.activity_id == Activity.id,
                        )
                        .where(
                            MessagingGroupActivity.group_id == group_id,
                            Activity.status.in_(PUBLIC_ACTIVITY_STATUSES),
                        )
                        .order_by(Activity.id.asc())
                    )
                ).all()
            )
            if not activities:
                return ViewerStatusesResponse(conversation_id=str(conv_uuid), statuses=[])

            student = (
                await session.exec(select(Student).where(Student.user_id == caller.id))
            ).first()
            student_id = student.id if student is not None else None

            if student_id is None:
                for act in activities:
                    assert act.id is not None
                    statuses.append(
                        ViewerActivityStatusItem(
                            activity_id=act.id,
                            title=act.title,
                            kind="not-registered",
                            label="Not registered",
                            detail="Organizer / non-student account",
                        )
                    )
                return ViewerStatusesResponse(conversation_id=str(conv_uuid), statuses=statuses)

            act_ids = [act.id for act in activities if act.id is not None]

            # Batch-load open windows (via eligible Host sessions), valid checks (via matched_activity_id),
            # registrations, teams, and waitlists.
            sessions_by_act = await get_eligible_sessions_batch(
                session, act_ids, include_cancelled=False, with_windows=True
            )
            open_windows_by_act: dict[int, set[int]] = {}
            for aid in act_ids:
                for sess in sessions_by_act.get(aid, []):
                    for win in sess.attendance_windows:
                        if win.id is None or not win.is_active:
                            continue
                        opens = ensure_timezone_aware(win.opens_at)
                        closes = ensure_timezone_aware(win.closes_at)
                        if opens is not None and closes is not None and opens <= now_utc <= closes:
                            open_windows_by_act.setdefault(int(aid), set()).add(int(win.id))

            check_rows = (
                await session.exec(
                    select(
                        AttendanceCheck.matched_activity_id,
                        AttendanceCheck.window_id,
                    ).where(
                        AttendanceCheck.matched_activity_id.in_(act_ids),
                        AttendanceCheck.student_id == student_id,
                        AttendanceCheck.is_valid == True,  # noqa: E712
                    )
                )
            ).all()
            checked_windows_by_act: dict[int, set[int]] = {}
            for aid, wid in check_rows:
                if aid is not None and wid is not None:
                    checked_windows_by_act.setdefault(int(aid), set()).add(int(wid))

            reg_rows = (
                await session.exec(
                    select(ActivityRegistration).where(
                        ActivityRegistration.activity_id.in_(act_ids),
                        ActivityRegistration.student_id == student_id,
                    )
                )
            ).all()
            reg_by_act: dict[int, ActivityRegistration] = {r.activity_id: r for r in reg_rows}

            team_rows = (
                await session.exec(
                    select(ActivityTeam)
                    .join(
                        ActivityTeamMembership,
                        sa.and_(
                            ActivityTeamMembership.team_id == ActivityTeam.id,
                            ActivityTeamMembership.activity_id == ActivityTeam.activity_id,
                        ),
                    )
                    .where(
                        ActivityTeamMembership.activity_id.in_(act_ids),
                        ActivityTeamMembership.student_id == student_id,
                        ActivityTeamMembership.left_at.is_(None),
                    )
                )
            ).all()
            team_by_act: dict[int, ActivityTeam] = {t.activity_id: t for t in team_rows}

            wl_rows = (
                await session.exec(
                    select(RegistrationWaitlist).where(
                        RegistrationWaitlist.activity_id.in_(act_ids),
                        RegistrationWaitlist.student_id == student_id,
                        RegistrationWaitlist.status == WaitlistStatus.WAITING,
                    )
                )
            ).all()
            wl_by_act: dict[int, RegistrationWaitlist] = {w.activity_id: w for w in wl_rows}

            for act in activities:
                assert act.id is not None
                open_win_ids = open_windows_by_act.get(act.id, set())
                checked_win_ids = checked_windows_by_act.get(act.id, set())
                has_unchecked_open_window = bool(open_win_ids - checked_win_ids)
                has_any_valid_check = bool(checked_win_ids)

                # 1. Walk-in activity
                if act.entry_mode == ActivityEntryMode.WALK_IN:
                    if has_unchecked_open_window:
                        statuses.append(
                            ViewerActivityStatusItem(
                                activity_id=act.id,
                                title=act.title,
                                kind="check-in-open",
                                label="Check-in open",
                                detail="Walk-in check-in is open now",
                            )
                        )
                    elif has_any_valid_check:
                        statuses.append(
                            ViewerActivityStatusItem(
                                activity_id=act.id,
                                title=act.title,
                                kind="checked-in",
                                label="Checked in",
                                detail="Your attendance is recorded",
                            )
                        )
                    else:
                        statuses.append(
                            ViewerActivityStatusItem(
                                activity_id=act.id,
                                title=act.title,
                                kind="not-registered",
                                label="Walk-in",
                                detail="No advance registration required",
                            )
                        )
                    continue

                # 2. Team activity
                if act.registration_mode == "TEAM":
                    team_pair = team_by_act.get(act.id)
                    if team_pair is not None and team_pair.status in CONFIRMED_TEAM_STATUSES:
                        if has_unchecked_open_window:
                            statuses.append(
                                ViewerActivityStatusItem(
                                    activity_id=act.id,
                                    title=act.title,
                                    kind="check-in-open",
                                    label="Check-in open",
                                    detail=f"Team {team_pair.name} — check-in is open now",
                                )
                            )
                        elif has_any_valid_check:
                            statuses.append(
                                ViewerActivityStatusItem(
                                    activity_id=act.id,
                                    title=act.title,
                                    kind="checked-in",
                                    label="Checked in",
                                    detail="Your attendance is recorded",
                                )
                            )
                        else:
                            suffix = " (grace period)" if team_pair.status == "GRACE" else ""
                            statuses.append(
                                ViewerActivityStatusItem(
                                    activity_id=act.id,
                                    title=act.title,
                                    kind="registered",
                                    label="Registered",
                                    detail=f"Registered with team {team_pair.name}{suffix}",
                                )
                            )
                    elif has_any_valid_check:
                        statuses.append(
                            ViewerActivityStatusItem(
                                activity_id=act.id,
                                title=act.title,
                                kind="checked-in",
                                label="Checked in",
                                detail="Your attendance is recorded",
                            )
                        )
                    elif team_pair is not None and team_pair.status == "WAITLISTED":
                        ahead = int(
                            (
                                await session.exec(
                                    select(sa.func.count(ActivityTeam.id)).where(
                                        ActivityTeam.activity_id == act.id,
                                        ActivityTeam.status == "WAITLISTED",
                                        ActivityTeam.waitlist_sequence < team_pair.waitlist_sequence,
                                    )
                                )
                            ).one()
                        )
                        rank = ahead + 1
                        statuses.append(
                            ViewerActivityStatusItem(
                                activity_id=act.id,
                                title=act.title,
                                kind="waitlist",
                                label=f"Waitlist #{rank}",
                                detail=f"Team {team_pair.name} is #{rank} on the waitlist",
                            )
                        )
                    else:
                        statuses.append(
                            ViewerActivityStatusItem(
                                activity_id=act.id,
                                title=act.title,
                                kind="not-registered",
                                label="Not registered",
                                detail="You are not in a registered team yet",
                            )
                        )
                    continue

                # 3. Individual activity
                reg = reg_by_act.get(act.id)
                if reg is not None and reg.status == RegistrationStatus.REGISTERED:
                    if has_unchecked_open_window:
                        statuses.append(
                            ViewerActivityStatusItem(
                                activity_id=act.id,
                                title=act.title,
                                kind="check-in-open",
                                label="Check-in open",
                                detail="Check-in window is open now",
                            )
                        )
                    elif has_any_valid_check:
                        statuses.append(
                            ViewerActivityStatusItem(
                                activity_id=act.id,
                                title=act.title,
                                kind="checked-in",
                                label="Checked in",
                                detail="Your attendance is recorded",
                            )
                        )
                    else:
                        statuses.append(
                            ViewerActivityStatusItem(
                                activity_id=act.id,
                                title=act.title,
                                kind="registered",
                                label="Registered",
                                detail="You are registered for this activity",
                            )
                        )
                    continue
                if has_any_valid_check:
                    statuses.append(
                        ViewerActivityStatusItem(
                            activity_id=act.id,
                            title=act.title,
                            kind="checked-in",
                            label="Checked in",
                            detail="Your attendance is recorded",
                        )
                    )
                    continue
                if reg is not None and reg.status == RegistrationStatus.PENDING_APPROVAL:
                    statuses.append(
                        ViewerActivityStatusItem(
                            activity_id=act.id,
                            title=act.title,
                            kind="registered",
                            label="Pending approval",
                            detail="Your application is under review",
                        )
                    )
                    continue
                if reg is not None and reg.status == RegistrationStatus.PENDING_PRIORITY:
                    statuses.append(
                        ViewerActivityStatusItem(
                            activity_id=act.id,
                            title=act.title,
                            kind="registered",
                            label="Pending allocation",
                            detail="Your priority registration is pending allocation",
                        )
                    )
                    continue

                if act.has_waitlist and act.id in wl_by_act:
                    pos = await RegistrationService._calculate_waitlist_position(
                        session, act.id, student_id
                    )
                    if pos is not None:
                        statuses.append(
                            ViewerActivityStatusItem(
                                activity_id=act.id,
                                title=act.title,
                                kind="waitlist",
                                label=f"Waitlist #{pos}",
                                detail=f"You are #{pos} on the waitlist",
                            )
                        )
                        continue

                statuses.append(
                    ViewerActivityStatusItem(
                        activity_id=act.id,
                        title=act.title,
                        kind="not-registered",
                        label="Not registered",
                        detail="You are not registered for this activity",
                    )
                )

        return ViewerStatusesResponse(conversation_id=str(conv_uuid), statuses=statuses)

    # ------------------------------------------------------------------
    # M2 Leader Panel & Settings Proxy (9 Frozen Routes)
    # ------------------------------------------------------------------

    async def _sync_ai_group_for_proxy(
        self,
        *,
        group_id: uuid.UUID,
        org_id: int,
        conversation_id: uuid.UUID,
        agent_sub: str,
        effective_mode: str,
        agent_joined_seq: int,
        actor_id: str,
    ) -> None:
        assert self._ai is not None
        try:
            await self._ai.register_group(
                group_id=str(group_id),
                org_id=format_org_id(org_id),
                conversation_id=str(conversation_id),
                agent_sub=agent_sub,
                agent_joined_seq=agent_joined_seq,
                mode=effective_mode,
                actor_id=actor_id,
            )
        except AIEngineConflictError:
            raise AssistantProxyHTTPError(409, "group_conflict") from None
        except AIEngineUnavailableError:
            raise AssistantProxyHTTPError(
                503, "assistant_unavailable", "Assistant is temporarily unavailable"
            ) from None

        concurrently_deleted = False
        mode_to_patch: Optional[str] = None
        async with self._open_session() as session:
            row = (
                await session.exec(
                    select(MessagingGroup)
                    .where(MessagingGroup.id == group_id)
                    .with_for_update()
                )
            ).first()
            if row is not None and row.status == "active":
                if row.assistant_synced_at is None:
                    mode_to_patch = row.assistant_last_mode or row.assistant_initial_mode
                    await session.rollback()
                else:
                    row.assistant_synced_at = await self._db_now(session)
                    session.add(row)
                    await session.commit()
            else:
                concurrently_deleted = True

        if concurrently_deleted:
            try:
                await self._ai.delete_group(group_id=str(group_id), actor_id=actor_id)
            except AIEngineError:
                logger.warning(
                    "Compensating AI delete_group failed after concurrent deletion during proxy sync: group_id=%s",
                    str(group_id),
                )
            raise AssistantProxyHTTPError(404, "group_not_found")

        if mode_to_patch is not None:
            # AI Engine PUT /v1/groups/{id} is idempotent and does not update mode on an
            # existing row; reconcile via PATCH /settings before marking synced.
            try:
                await self._ai.update_group_settings(
                    group_id=str(group_id),
                    mode=mode_to_patch,
                    actor_id=actor_id,
                )
            except AIEngineError:
                raise AssistantProxyHTTPError(
                    503, "assistant_unavailable", "Assistant is temporarily unavailable"
                ) from None

            concurrently_deleted_after_patch = False
            async with self._open_session() as session:
                row = (
                    await session.exec(
                        select(MessagingGroup)
                        .where(MessagingGroup.id == group_id)
                        .with_for_update()
                    )
                ).first()
                if row is not None and row.status == "active":
                    latest_mode = row.assistant_last_mode or row.assistant_initial_mode
                    if latest_mode == mode_to_patch:
                        if row.assistant_synced_at is None:
                            row.assistant_synced_at = await self._db_now(session)
                            session.add(row)
                            await session.commit()
                        else:
                            await session.rollback()
                    else:
                        row.assistant_synced_at = None
                        session.add(row)
                        await session.commit()
                else:
                    concurrently_deleted_after_patch = True

            if concurrently_deleted_after_patch:
                try:
                    await self._ai.delete_group(group_id=str(group_id), actor_id=actor_id)
                except AIEngineError:
                    logger.warning(
                        "Compensating AI delete_group failed after concurrent deletion during proxy sync: group_id=%s",
                        str(group_id),
                    )
                raise AssistantProxyHTTPError(404, "group_not_found")

    async def _resolve_proxy_group(
        self,
        *,
        caller: User,
        conversation_id: str,
        require_manager: bool,
    ) -> tuple[uuid.UUID, int, uuid.UUID, str, str, int]:
        """Verify AI enabled, group active+assistant_enabled, caller role, and lazy-sync AI Engine."""
        if self._ai is None:
            raise AssistantProxyHTTPError(
                503, "assistant_unavailable", "Assistant is disabled"
            )

        try:
            conv_uuid = uuid.UUID(conversation_id)
        except (ValueError, TypeError):
            raise AssistantProxyHTTPError(404, "group_not_found") from None

        async with self._open_session() as session:
            group = (
                await session.exec(
                    select(MessagingGroup).where(
                        MessagingGroup.conversation_id == conv_uuid,
                        MessagingGroup.status == "active",
                    )
                )
            ).first()
            if (
                group is None
                or not group.assistant_enabled
                or group.org_id is None
                or group.agent_sub is None
            ):
                raise AssistantProxyHTTPError(404, "group_not_found")
            group_id = group.id
            org_id = group.org_id
            agent_sub = group.agent_sub
            effective_mode = group.assistant_last_mode or group.assistant_initial_mode
            joined_seq = group.assistant_joined_seq
            needs_sync = group.assistant_synced_at is None
            has_org_assistant_power = (
                require_manager
                and await PermissionService.can(
                    session,
                    caller,
                    POWER_GROUP_ASSISTANT_MANAGE,
                    org_id=org_id,
                )
            )

        # Verify caller membership & manager/assistant-manage authorization via Messaging Engine (ZERO DB tx open!).
        try:
            if require_manager:
                members = await self._engine.list_all_members_as_service(str(conv_uuid))
                caller_member = _find_human_member(members, caller.id)
                if caller_member is None:
                    raise AssistantProxyHTTPError(404, "group_not_found")
                if caller_member.role != "manager" and not has_org_assistant_power:
                    raise AssistantProxyHTTPError(
                        403,
                        "forbidden",
                        "Only group leaders or authorized assistant managers can manage assistant settings",
                    )
            else:
                is_member = await self._engine.check_human_membership(str(conv_uuid), caller.id)
                if not is_member:
                    raise AssistantProxyHTTPError(404, "group_not_found")
        except AssistantProxyHTTPError:
            raise
        except EngineHTTPStatusError as exc:
            if exc.status_code == 404:
                raise AssistantProxyHTTPError(404, "group_not_found") from None
            raise AssistantProxyHTTPError(
                503, "assistant_unavailable", "Messaging service temporarily unavailable"
            ) from None
        except EngineError:
            raise AssistantProxyHTTPError(
                503, "assistant_unavailable", "Messaging service temporarily unavailable"
            ) from None

        # Lazy self-heal if AI Engine was down when the group was created or enabled.
        if needs_sync:
            await self._sync_ai_group_for_proxy(
                group_id=group_id,
                org_id=org_id,
                conversation_id=conv_uuid,
                agent_sub=agent_sub,
                effective_mode=effective_mode,
                agent_joined_seq=joined_seq,
                actor_id=caller.id,
            )

        return group_id, org_id, conv_uuid, agent_sub, effective_mode, joined_seq

    @staticmethod
    def _is_group_not_found_response(result: AIEngineProxyResult) -> bool:
        if result.status_code != 404:
            return False
        try:
            payload = json.loads(result.body.decode("utf-8"))
        except Exception:
            return False
        return isinstance(payload, dict) and payload.get("error") == "group_not_found"

    async def proxy_assistant_request(
        self,
        *,
        caller: User,
        conversation_id: str,
        method: str,
        subpath: str,
        scope: str,
        require_manager: bool,
        include_actor: bool = False,
        params: Optional[dict[str, Any]] = None,
        json_body: Optional[dict[str, Any]] = None,
        empty_body: bool = False,
    ) -> AIEngineProxyResult:
        """Authorize caller, ensure AI registration, forward to AI Engine, and self-heal 404 group_not_found."""
        group_id, org_id, conv_uuid, agent_sub, effective_mode, joined_seq = (
            await self._resolve_proxy_group(
                caller=caller,
                conversation_id=conversation_id,
                require_manager=require_manager,
            )
        )
        assert self._ai is not None

        # Validate explicit activity_id belongs to the group's organization on manual knowledge writes.
        if (
            method in ("POST", "PATCH")
            and (subpath == "/knowledge" or subpath.startswith("/knowledge/"))
            and isinstance(json_body, dict)
            and json_body.get("activity_id") is not None
        ):
            raw_aid = json_body["activity_id"]
            if isinstance(raw_aid, bool) or not isinstance(raw_aid, int) or raw_aid < 1:
                raise AssistantProxyHTTPError(
                    422, "invalid_activity_id", "activity_id must be a positive integer"
                )
            async with self._open_session() as session:
                act_ok = (
                    await session.exec(
                        select(Activity.id).where(
                            Activity.id == raw_aid,
                            Activity.org_id == org_id,
                            Activity.status.notin_(_LINKABLE_EXCLUDED_STATUSES),
                        )
                    )
                ).first()
                if act_ok is None:
                    raise AssistantProxyHTTPError(
                        422,
                        "invalid_activity_id",
                        "Activity does not belong to this group's organization",
                    )

        try:
            result = await self._ai.proxy(
                method,
                f"/v1/groups/{group_id}{subpath}",
                scope=scope,
                actor_id=caller.id if include_actor else None,
                params=params,
                json_body=json_body,
                empty_body=empty_body,
            )
            if self._is_group_not_found_response(result):
                # Self-heal if AI Engine DB lost this active group (zero side effects occurred on 404).
                await self._sync_ai_group_for_proxy(
                    group_id=group_id,
                    org_id=org_id,
                    conversation_id=conv_uuid,
                    agent_sub=agent_sub,
                    effective_mode=effective_mode,
                    agent_joined_seq=joined_seq,
                    actor_id=caller.id,
                )
                result = await self._ai.proxy(
                    method,
                    f"/v1/groups/{group_id}{subpath}",
                    scope=scope,
                    actor_id=caller.id if include_actor else None,
                    params=params,
                    json_body=json_body,
                    empty_body=empty_body,
                )
        except AIEngineUnavailableError:
            raise AssistantProxyHTTPError(
                503, "assistant_unavailable", "Assistant is temporarily unavailable"
            ) from None

        # Persist latest mode separately from assistant_initial_mode so 404 self-heal restores
        # the latest setting without breaking create_group client_key idempotency.
        if (
            method == "PATCH"
            and subpath == "/settings"
            and result.status_code == 200
            and isinstance(json_body, dict)
            and isinstance(json_body.get("mode"), str)
        ):
            new_mode = json_body["mode"]
            if new_mode in ("auto", "mention_only", "off"):
                async with self._open_session() as session:
                    row = (
                        await session.exec(
                            select(MessagingGroup)
                            .where(MessagingGroup.id == group_id)
                            .with_for_update()
                        )
                    ).first()
                    if row is not None and row.status == "active":
                        row.assistant_last_mode = new_mode
                        session.add(row)
                        await session.commit()

        return result

    # ------------------------------------------------------------------
    # M4 Live Led-Group Discovery & Leader DM Draft Reply
    # ------------------------------------------------------------------

    async def _load_led_groups(self, *, caller: User) -> list[_LedGroupRecord]:
        """Resolve active assistant-enabled groups where caller is a Messaging member AND
        (`role == 'manager'` OR holds Core `group_assistant.manage` on `group.org_id`).
        """
        try:
            convs = await self._engine.list_user_group_conversations(caller.id)
        except EngineError:
            raise ServiceUnavailableError("Messaging service temporarily unavailable") from None

        managed_conv_uuids: set[uuid.UUID] = set()
        member_conv_uuids: set[uuid.UUID] = set()
        for cid, role in convs:
            conv_uuid = uuid.UUID(cid)
            if role == "manager":
                managed_conv_uuids.add(conv_uuid)
                member_conv_uuids.discard(conv_uuid)
            elif conv_uuid not in managed_conv_uuids:
                member_conv_uuids.add(conv_uuid)

        if not managed_conv_uuids and not member_conv_uuids:
            return []

        async with self._open_session() as session:
            assistant_org_ids: set[int] = set()
            if member_conv_uuids:
                authorized_orgs = await PermissionService.list_authorized_organizations(
                    session, caller
                )
                assistant_org_ids = {
                    o.org_id
                    for o in authorized_orgs
                    if POWER_GROUP_ASSISTANT_MANAGE in o.powers
                }

            conv_clauses = []
            if managed_conv_uuids:
                conv_clauses.append(
                    MessagingGroup.conversation_id.in_(list(managed_conv_uuids))
                )
            if member_conv_uuids and assistant_org_ids:
                conv_clauses.append(
                    sa.and_(
                        MessagingGroup.conversation_id.in_(list(member_conv_uuids)),
                        MessagingGroup.org_id.in_(list(assistant_org_ids)),
                    )
                )
            if not conv_clauses:
                return []

            rows = (
                await session.exec(
                    select(MessagingGroup, Organization.name)
                    .join(Organization, Organization.id == MessagingGroup.org_id)
                    .where(
                        sa.or_(*conv_clauses),
                        MessagingGroup.status == "active",
                        MessagingGroup.assistant_enabled == True,  # noqa: E712
                        MessagingGroup.org_id.is_not(None),
                        MessagingGroup.agent_sub.is_not(None),
                    )
                    .order_by(MessagingGroup.created_at.desc(), MessagingGroup.id.asc())
                )
            ).all()

            if not rows:
                return []

            group_ids = [grp.id for grp, _ in rows]
            link_rows = (
                await session.exec(
                    select(MessagingGroupActivity.group_id, Activity.id)
                    .join(Activity, Activity.id == MessagingGroupActivity.activity_id)
                    .where(
                        MessagingGroupActivity.group_id.in_(group_ids),
                        Activity.status.in_(PUBLIC_ACTIVITY_STATUSES),
                    )
                    .order_by(Activity.id.asc())
                )
            ).all()

        activity_ids_by_group: dict[uuid.UUID, list[int]] = {}
        for gid, aid in link_rows:
            if aid is not None:
                activity_ids_by_group.setdefault(gid, []).append(int(aid))

        records: list[_LedGroupRecord] = []
        for grp, org_name in rows:
            assert grp.conversation_id is not None
            assert grp.org_id is not None
            assert grp.agent_sub is not None
            item = LedGroupItem(
                group_id=str(grp.id),
                conversation_id=str(grp.conversation_id),
                name=grp.name,
                org_id=grp.org_id,
                org_name=org_name,
                activity_ids=activity_ids_by_group.get(grp.id, []),
            )
            records.append(
                _LedGroupRecord(
                    item=item,
                    group_uuid=grp.id,
                    conv_uuid=grp.conversation_id,
                    org_id=grp.org_id,
                    agent_sub=grp.agent_sub,
                    effective_mode=grp.assistant_last_mode or grp.assistant_initial_mode,
                    assistant_joined_seq=grp.assistant_joined_seq,
                    needs_sync=grp.assistant_synced_at is None,
                )
            )
        return records

    async def list_led_groups(self, *, caller: User) -> list[LedGroupItem]:
        """Return active assistant-enabled groups the authenticated caller manages."""
        records = await self._load_led_groups(caller=caller)
        return [rec.item for rec in records]

    async def _sync_led_groups_for_draft(
        self,
        records: list[_LedGroupRecord],
        *,
        actor_id: str,
        force_all: bool = False,
    ) -> list[_LedGroupRecord]:
        """Lazy-sync unsynced (or all, on self-heal) led groups before calling AI draft_reply."""
        usable: list[_LedGroupRecord] = []
        conflict_count = 0
        for rec in records:
            if not force_all and not rec.needs_sync:
                usable.append(rec)
                continue
            try:
                await self._sync_ai_group_for_proxy(
                    group_id=rec.group_uuid,
                    org_id=rec.org_id,
                    conversation_id=rec.conv_uuid,
                    agent_sub=rec.agent_sub,
                    effective_mode=rec.effective_mode,
                    agent_joined_seq=rec.assistant_joined_seq,
                    actor_id=actor_id,
                )
            except AssistantProxyHTTPError as exc:
                if exc.status_code == 503:
                    raise AssistantProxyHTTPError(
                        503,
                        "draft_unavailable",
                        "Draft reply is temporarily unavailable",
                    ) from None
                if exc.status_code == 409:
                    conflict_count += 1
                    logger.warning(
                        "Skipping conflicted led group during draft_reply sync: group_id=%s",
                        str(rec.group_uuid),
                    )
                    continue
                if exc.status_code == 404:
                    logger.warning(
                        "Skipping concurrently deleted led group during draft_reply sync: group_id=%s",
                        str(rec.group_uuid),
                    )
                    continue
                raise
            usable.append(rec)

        if not usable:
            if conflict_count > 0:
                raise AssistantProxyHTTPError(409, "group_conflict")
            raise AssistantProxyHTTPError(
                403,
                "not_a_group_leader",
                "Only group leaders can draft replies",
            )
        return usable

    @staticmethod
    def _parse_ai_error(result: AIEngineProxyResult, default_code: str) -> str:
        try:
            parsed = json.loads(result.body.decode("utf-8"))
        except Exception:
            return default_code
        if not isinstance(parsed, dict):
            return default_code
        code = parsed.get("error")
        if isinstance(code, str) and _SAFE_AI_ERROR_CODE_RE.fullmatch(code):
            return code
        return default_code

    @staticmethod
    def _build_draft_payload(
        request: DraftReplyRequest,
        led_groups: list[LedGroupItem],
    ) -> dict[str, Any]:
        return {
            "message_text": request.message_text,
            "recent_messages": [m.model_dump(mode="json") for m in request.recent_messages],
            "led_groups": [
                {
                    "group_id": g.group_id,
                    "org_id": format_org_id(g.org_id),
                    "name": g.name,
                    "activity_ids": g.activity_ids,
                }
                for g in led_groups
            ],
            "activity_id": request.activity_id,
        }

    async def draft_reply(
        self,
        *,
        caller: User,
        request: DraftReplyRequest,
    ) -> DraftReplyResponse:
        """Draft a DM reply grounded exclusively in groups the authenticated caller manages.

        Never logs or persists DM message text.
        """
        if self._ai is None:
            raise AssistantProxyHTTPError(
                503, "assistant_unavailable", "Assistant is disabled"
            )

        try:
            records = await self._load_led_groups(caller=caller)
        except ServiceUnavailableError:
            raise AssistantProxyHTTPError(
                503,
                "draft_unavailable",
                "Messaging service temporarily unavailable",
            ) from None

        if not records:
            raise AssistantProxyHTTPError(
                403,
                "not_a_group_leader",
                "Only group leaders can draft replies",
            )

        if not _draft_reply_rate_limiter.check_and_record(
            caller.id,
            limit=settings.AI_DRAFT_REPLY_RATE_LIMIT_PER_MINUTE,
        ):
            raise AssistantProxyHTTPError(
                429,
                "rate_limited",
                "Too many draft reply requests; please try again shortly",
            )

        draft_records = records[:_MAX_DRAFT_LED_GROUPS]
        usable_records = await self._sync_led_groups_for_draft(
            draft_records,
            actor_id=caller.id,
            force_all=False,
        )
        led_groups = [rec.item for rec in usable_records]
        payload = self._build_draft_payload(request, led_groups)

        try:
            result = await self._ai.draft_reply(actor_id=caller.id, payload=payload)
            if result.status_code == 409:
                err_code = self._parse_ai_error(result, "draft_conflict")
                if err_code == "group_not_synced":
                    usable_records = await self._sync_led_groups_for_draft(
                        usable_records,
                        actor_id=caller.id,
                        force_all=True,
                    )
                    led_groups = [rec.item for rec in usable_records]
                    payload = self._build_draft_payload(request, led_groups)
                    result = await self._ai.draft_reply(actor_id=caller.id, payload=payload)
        except AIEngineUnavailableError:
            raise AssistantProxyHTTPError(
                503,
                "draft_unavailable",
                "Draft reply is temporarily unavailable",
            ) from None

        if result.status_code == 429:
            raise AssistantProxyHTTPError(
                429,
                "rate_limited",
                "Too many draft reply requests; please try again shortly",
            )
        if result.status_code == 409:
            err_code = self._parse_ai_error(result, "draft_conflict")
            if err_code == "group_not_synced":
                raise AssistantProxyHTTPError(
                    503,
                    "draft_unavailable",
                    "Draft reply is temporarily unavailable",
                )
            raise AssistantProxyHTTPError(
                409,
                err_code,
                "Draft reply could not be generated due to a group conflict",
            )
        if result.status_code == 422:
            err_code = self._parse_ai_error(result, "invalid_draft_request")
            raise AssistantProxyHTTPError(
                422,
                err_code,
                "Invalid draft reply request",
            )
        if result.status_code != 200:
            raise AssistantProxyHTTPError(
                503,
                "draft_unavailable",
                "Draft reply is temporarily unavailable",
            )

        try:
            raw_data = json.loads(result.body.decode("utf-8"))
            if not isinstance(raw_data, dict):
                raise ValueError("AI draft_reply payload must be a JSON object")
            merged = {**raw_data, "save_targets": led_groups}
            return DraftReplyResponse.model_validate(merged)
        except Exception as exc:
            logger.warning(
                "Invalid AI Engine draft_reply response schema: error=%s",
                type(exc).__name__,
            )
            raise AssistantProxyHTTPError(
                503,
                "draft_unavailable",
                "Draft reply is temporarily unavailable",
            ) from None


# ------------------------------------------------------------------
# M4 Non-blocking Activity-Edit Conflict Re-check & Outage Sync Sweep
# ------------------------------------------------------------------


async def notify_activity_updated(
    *,
    activity_id: int,
    reason: str,
    session_maker: Optional[Callable[[], AsyncSession]] = None,
    ai_client: Optional[AIEngineClient] = None,
) -> bool:
    """Notify AI Engine to re-check leader-vs-Core conflicts after a committed activity update.

    Best-effort and strictly non-blocking: swallows all DB/HTTP exceptions and returns False.
    """
    try:
        client = ai_client if ai_client is not None else get_optional_ai_client()
        if client is None:
            return False

        maker = session_maker or core_database.async_session_maker
        async with maker() as session:
            act_row = (
                await session.exec(
                    select(
                        Activity.id,
                        Activity.org_id,
                        Activity.status,
                    ).where(Activity.id == activity_id)
                )
            ).first()
            if act_row is None:
                return False
            _, act_org_id, act_status = act_row
            if act_status not in PUBLIC_ACTIVITY_STATUSES:
                return False

            has_any_group = (
                await session.exec(
                    select(MessagingGroup.id)
                    .where(
                        MessagingGroup.org_id == act_org_id,
                        MessagingGroup.status == "active",
                        MessagingGroup.assistant_enabled == True,  # noqa: E712
                    )
                    .limit(1)
                )
            ).first()
            if has_any_group is None:
                return False

            linked_group_ids = list(
                (
                    await session.exec(
                        select(MessagingGroup.id)
                        .join(
                            MessagingGroupActivity,
                            MessagingGroupActivity.group_id == MessagingGroup.id,
                        )
                        .where(
                            MessagingGroupActivity.activity_id == activity_id,
                            MessagingGroup.org_id == act_org_id,
                            MessagingGroup.status == "active",
                            MessagingGroup.assistant_enabled == True,  # noqa: E712
                        )
                        .order_by(MessagingGroup.id.asc())
                    )
                ).all()
            )

            pub_snapshot = await build_public_activity(session, activity_id)
            if pub_snapshot is None:
                return False

        canonical = json.dumps(pub_snapshot.model_dump(mode="json"), sort_keys=True)
        version_str = "pub-" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]

        return await client.recheck_activity_conflicts(
            activity_id=activity_id,
            org_id=format_org_id(act_org_id),
            group_ids=[str(gid) for gid in linked_group_ids],
            reason=reason,
            activity_version=version_str,
        )
    except Exception as exc:
        logger.warning(
            "Activity conflict recheck hook failed: activity_id=%s reason=%s error=%s",
            activity_id,
            reason,
            type(exc).__name__,
        )
        return False


async def sweep_unsynced_assistant_groups(
    *,
    ai_client: Optional[AIEngineClient] = None,
    session_maker: Optional[Callable[[], AsyncSession]] = None,
    batch_size: int = 20,
) -> dict[str, int]:
    """Periodically sync active assistant-enabled groups whose initial AI registration was deferred.

    Holds zero DB transactions across AI Engine HTTP calls, circuit-breaks on outage,
    reconciles concurrent mode changes, and compensates concurrent deletions.
    """
    counts = {
        "synced": 0,
        "skipped_conflict": 0,
        "compensated_deleted": 0,
        "aborted_unavailable": 0,
    }
    client = ai_client if ai_client is not None else get_optional_ai_client()
    if client is None:
        return counts

    maker = session_maker or core_database.async_session_maker

    # Phase 1: short DB read, closed before any HTTP call.
    snapshots: list[_UnsyncedGroupSnapshot] = []
    async with maker() as session:
        rows = (
            await session.exec(
                select(MessagingGroup)
                .where(
                    MessagingGroup.status == "active",
                    MessagingGroup.assistant_enabled == True,  # noqa: E712
                    MessagingGroup.assistant_synced_at.is_(None),
                    MessagingGroup.org_id.is_not(None),
                    MessagingGroup.agent_sub.is_not(None),
                    MessagingGroup.conversation_id.is_not(None),
                )
                .order_by(MessagingGroup.updated_at.asc(), MessagingGroup.id.asc())
                .limit(batch_size)
            )
        ).all()
        for row in rows:
            assert row.org_id is not None
            assert row.conversation_id is not None
            assert row.agent_sub is not None
            snapshots.append(
                _UnsyncedGroupSnapshot(
                    id=row.id,
                    org_id=row.org_id,
                    conversation_id=row.conversation_id,
                    agent_sub=row.agent_sub,
                    effective_mode=row.assistant_last_mode or row.assistant_initial_mode,
                    assistant_joined_seq=row.assistant_joined_seq,
                )
            )

    # Phase 2 & 3: register each snapshot outside DB tx, then lock row to commit or compensate.
    for snap in snapshots:
        try:
            await client.register_group(
                group_id=str(snap.id),
                org_id=format_org_id(snap.org_id),
                conversation_id=str(snap.conversation_id),
                agent_sub=snap.agent_sub,
                agent_joined_seq=snap.assistant_joined_seq,
                mode=snap.effective_mode,
                actor_id=None,
            )
        except AIEngineUnavailableError:
            counts["aborted_unavailable"] += 1
            logger.warning(
                "Aborting unsynced assistant group sweep (AI Engine unavailable): group_id=%s",
                str(snap.id),
            )
            break
        except AIEngineConflictError:
            counts["skipped_conflict"] += 1
            logger.warning(
                "Skipping conflicted assistant group in sync sweep: group_id=%s",
                str(snap.id),
            )
            continue

        mode_to_patch: Optional[str] = None
        should_compensate = False
        already_synced_concurrently = False
        async with maker() as session:
            row = (
                await session.exec(
                    select(MessagingGroup)
                    .where(MessagingGroup.id == snap.id)
                    .with_for_update()
                )
            ).first()
            if row is not None and row.status == "active" and row.assistant_enabled:
                if row.assistant_synced_at is not None:
                    already_synced_concurrently = True
                    await session.rollback()
                else:
                    mode_to_patch = row.assistant_last_mode or row.assistant_initial_mode
                    await session.rollback()
            else:
                should_compensate = True
                await session.rollback()

        if should_compensate:
            try:
                await client.delete_group(group_id=str(snap.id), actor_id=None)
            except AIEngineError:
                logger.warning(
                    "Compensating AI delete_group failed during sync sweep: group_id=%s",
                    str(snap.id),
                )
            counts["compensated_deleted"] += 1
            continue

        if already_synced_concurrently or mode_to_patch is None:
            continue

        # AI Engine PUT /v1/groups/{id} is strictly idempotent on existing rows (returns 204
        # without updating mode). Always reconcile mode via PATCH /settings before marking synced
        # so retries after partial syncs or 503 mode patches never leave AI Engine on a stale mode.
        try:
            await client.update_group_settings(
                group_id=str(snap.id),
                mode=mode_to_patch,
                actor_id=None,
            )
        except AIEngineUnavailableError:
            counts["aborted_unavailable"] += 1
            logger.warning(
                "Aborting unsynced assistant group sweep (AI Engine unavailable during mode patch): group_id=%s",
                str(snap.id),
            )
            break
        except AIEngineError:
            logger.warning(
                "AI mode patch failed during sync sweep; leaving unsynced for retry: group_id=%s",
                str(snap.id),
            )
            continue

        should_compensate_after_patch = False
        synced_after_patch = False
        async with maker() as session:
            row = (
                await session.exec(
                    select(MessagingGroup)
                    .where(MessagingGroup.id == snap.id)
                    .with_for_update()
                )
            ).first()
            if row is not None and row.status == "active" and row.assistant_enabled:
                latest_mode = row.assistant_last_mode or row.assistant_initial_mode
                if latest_mode == mode_to_patch:
                    if row.assistant_synced_at is None:
                        db_now = (
                            await session.execute(sa.select(sa.func.statement_timestamp()))
                        ).scalar_one()
                        row.assistant_synced_at = db_now
                        session.add(row)
                        await session.commit()
                        synced_after_patch = True
                    else:
                        await session.rollback()
                else:
                    # A concurrent mode change landed while our PATCH was in flight; ensure the
                    # row remains unsynced so the next sweep reconciles latest_mode.
                    row.assistant_synced_at = None
                    session.add(row)
                    await session.commit()
            else:
                should_compensate_after_patch = True
                await session.rollback()

        if should_compensate_after_patch:
            try:
                await client.delete_group(group_id=str(snap.id), actor_id=None)
            except AIEngineError:
                logger.warning(
                    "Compensating AI delete_group failed after mode patch during sync sweep: group_id=%s",
                    str(snap.id),
                )
            counts["compensated_deleted"] += 1
            continue

        if synced_after_patch:
            counts["synced"] += 1

    return counts
