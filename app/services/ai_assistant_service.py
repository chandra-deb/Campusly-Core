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
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import logging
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
from app.ai.tokens import format_org_agent_sub, format_org_id
from app.core import database as core_database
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
from app.models.attendance_check import AttendanceCheck
from app.models.attendance_window import AttendanceWindow
from app.models.enums import (
    ActivityEntryMode,
    ActivityStatus,
    OrgRole,
    RegistrationStatus,
    SessionStatus,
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
    EligibleActivitiesResponse,
    EligibleActivityItem,
    EnableAssistantResponse,
    LinkedActivitiesResponse,
    LinkedActivitySummary,
    ViewerActivityStatusItem,
    ViewerStatusesResponse,
)
from app.services.ai_tools_service import PUBLIC_ACTIVITY_STATUSES
from app.services.registration_service import RegistrationService

logger = logging.getLogger(__name__)

_LINKABLE_EXCLUDED_STATUSES = (ActivityStatus.CANCELLED, ActivityStatus.ARCHIVED)
_ACTIVITY_GROUPS_CONCURRENCY = 8


class AssistantProxyHTTPError(Exception):
    """Structured error envelope for Leader Panel proxy endpoints (`{"error": "<code>"}`)."""

    def __init__(self, status_code: int, code: str, message: Optional[str] = None) -> None:
        super().__init__(message or code)
        self.status_code = status_code
        self.code = code
        self.message = message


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


def _first_session_venue(activity: Activity) -> Optional[str]:
    sessions = [s for s in activity.sessions if s.status != SessionStatus.CANCELLED]
    if not sessions:
        return None
    sessions.sort(key=lambda s: (s.session_number, s.start_time))
    return sessions[0].location


def _registration_mode_label(activity: Activity) -> str:
    if activity.entry_mode == ActivityEntryMode.WALK_IN:
        return "walk_in"
    return "team" if activity.registration_mode == "TEAM" else "individual"


def _to_linked_summary(activity: Activity) -> LinkedActivitySummary:
    assert activity.id is not None
    return LinkedActivitySummary(
        id=activity.id,
        org_id=activity.org_id,
        title=activity.title,
        status=activity.status.value,
        start_date=activity.start_date,
        end_date=activity.end_date,
        registration_close=activity.registration_close,
        venue=_first_session_venue(activity),
        registration_mode=_registration_mode_label(activity),
    )


async def is_active_org_president(
    session: AsyncSession, *, user_id: str, org_id: int
) -> bool:
    """Return True if `user_id` holds an active PRESIDENT role (real or acting) for `org_id`."""
    stmt = (
        select(OrganizationRole.id)
        .join(Student, Student.id == OrganizationRole.student_id)
        .where(
            Student.user_id == user_id,
            OrganizationRole.org_id == org_id,
            OrganizationRole.role == OrgRole.PRESIDENT,
            OrganizationRole.is_active == True,  # noqa: E712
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
) -> tuple[Optional[int], list[int]]:
    """Validate optional org_id / activity_ids and enforce president-or-activity-creator rule.

    Authorization runs BEFORE revealing activity existence/status/org-mismatch to
    unauthorized callers so activity IDs cannot be probed.
    Non-president activity creators may link or enable assistants only for groups covering
    activities they created (never org-wide `activity_ids=[]` without linked activities).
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

    pres_org_ids = set(
        (
            await session.exec(
                select(OrganizationRole.org_id)
                .join(Student, Student.id == OrganizationRole.student_id)
                .where(
                    Student.user_id == caller.id,
                    OrganizationRole.role == OrgRole.PRESIDENT,
                    OrganizationRole.is_active == True,  # noqa: E712
                )
            )
        ).all()
    )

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
                if org_id is not None and org_id in pres_org_ids:
                    raise NotFoundError(f"Activity {aid} not found")
                raise AuthorizationError(
                    "Only the organization president or the activity creator can enable the assistant or link activities"
                )
            if act.org_id not in pres_org_ids and act.created_by != caller.id:
                raise AuthorizationError(
                    "Only the organization president or the activity creator can enable the assistant or link activities"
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
        if resolved_org_id not in pres_org_ids:
            has_linked_created_act = None
            if existing_group_id is not None:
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
                    "Only the organization president can enable an org-wide assistant without linked activities"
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
    """Load linked activities for a group with sessions eager-loaded, ordered by activity_id ASC."""
    stmt = (
        select(Activity)
        .join(MessagingGroupActivity, MessagingGroupActivity.activity_id == Activity.id)
        .options(selectinload(Activity.sessions))
        .where(MessagingGroupActivity.group_id == group_id)
    )
    if public_only:
        stmt = stmt.where(Activity.status.in_(PUBLIC_ACTIVITY_STATUSES))
    rows = (await session.exec(stmt.order_by(Activity.id.asc()))).all()
    return [_to_linked_summary(act) for act in rows if act.id is not None]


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

    async def _require_active_group_manager(
        self, *, caller: User, conversation_id: str
    ) -> tuple[uuid.UUID, uuid.UUID, Optional[int], bool, Optional[str]]:
        """Verify active group + live Messaging manager role (zero DB tx across HTTP)."""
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
        if caller_member.role != "manager":
            raise AuthorizationError("Only group managers can perform this action")
        return group_id, conv_uuid, org_id, assistant_enabled, agent_sub

    # ------------------------------------------------------------------
    # Eligible Activities & Activity -> Groups Discovery
    # ------------------------------------------------------------------

    async def list_eligible_activities(self, *, caller: User) -> EligibleActivitiesResponse:
        """List non-cancelled/non-archived activities caller can link or enable assistant for."""
        async with self._open_session() as session:
            pres_org_ids = list(
                (
                    await session.exec(
                        select(OrganizationRole.org_id)
                        .join(Student, Student.id == OrganizationRole.student_id)
                        .where(
                            Student.user_id == caller.id,
                            OrganizationRole.role == OrgRole.PRESIDENT,
                            OrganizationRole.is_active == True,  # noqa: E712
                        )
                    )
                ).all()
            )
            cond = Activity.created_by == caller.id
            if pres_org_ids:
                cond = sa.or_(cond, Activity.org_id.in_(pres_org_ids))

            rows = (
                await session.exec(
                    select(Activity, Organization.name)
                    .join(Organization, Organization.id == Activity.org_id)
                    .options(selectinload(Activity.sessions))
                    .where(
                        cond,
                        Organization.is_active == True,  # noqa: E712
                        Activity.status.notin_(_LINKABLE_EXCLUDED_STATUSES),
                    )
                    .order_by(Activity.id.desc())
                )
            ).all()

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
                    venue=_first_session_venue(act),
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
        is the activity creator or an active president of the activity's organization.
        """
        async with self._open_session() as session:
            act = (
                await session.exec(
                    select(
                        Activity.id,
                        Activity.title,
                        Activity.status,
                        Activity.org_id,
                        Activity.created_by,
                    ).where(Activity.id == activity_id)
                )
            ).first()
            if act is None:
                raise NotFoundError("Activity not found")
            _, activity_title, act_status, act_org_id, act_created_by = act
            if act_status not in PUBLIC_ACTIVITY_STATUSES:
                can_view = act_created_by == caller.id or await is_active_org_president(
                    session, user_id=caller.id, org_id=act_org_id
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

        group_id, conv_uuid, existing_org_id, _, _ = await self._require_active_group_manager(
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

            target_org_arg = org_id if org_id is not None else row.org_id
            resolved_org_id, unique_aids = await resolve_and_authorize_org_activities(
                session,
                caller=caller,
                org_id=target_org_arg if target_org_arg is not None else effective_org_arg,
                activity_ids=activity_ids,
                require_org=True,
                existing_group_id=group_id,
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
        """Link an org activity to an active group (manager + president or activity creator)."""
        group_id, conv_uuid, existing_org_id, _, _ = await self._require_active_group_manager(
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

            resolved_org_id, unique_aids = await resolve_and_authorize_org_activities(
                session,
                caller=caller,
                org_id=row.org_id,
                activity_ids=[activity_id],
                require_org=True,
            )
            assert resolved_org_id is not None and len(unique_aids) == 1
            if existing_org_id is not None and existing_org_id != resolved_org_id:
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
        group_id, _, existing_org_id, _, _ = await self._require_active_group_manager(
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
            if target_org_id is not None and await is_active_org_president(
                session, user_id=caller.id, org_id=target_org_id
            ):
                allowed = True
            elif activity is not None and activity.created_by == caller.id:
                allowed = True
            if not allowed:
                raise AuthorizationError(
                    "Only the organization president or the activity creator can unlink activities"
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

            # Batch-load open windows, valid checks, registrations, teams, and waitlists
            # (eliminating N+1 queries and preserving multi-session/multi-window check-in priority).
            open_win_rows = (
                await session.exec(
                    select(ActivitySession.activity_id, AttendanceWindow.id)
                    .join(ActivitySession, ActivitySession.id == AttendanceWindow.session_id)
                    .where(
                        ActivitySession.activity_id.in_(act_ids),
                        ActivitySession.status != SessionStatus.CANCELLED,
                        AttendanceWindow.is_active == True,  # noqa: E712
                        AttendanceWindow.opens_at <= now_utc,
                        AttendanceWindow.closes_at >= now_utc,
                    )
                )
            ).all()
            open_windows_by_act: dict[int, set[int]] = {}
            for aid, wid in open_win_rows:
                if wid is not None:
                    open_windows_by_act.setdefault(int(aid), set()).add(int(wid))

            check_rows = (
                await session.exec(
                    select(ActivitySession.activity_id, AttendanceCheck.window_id)
                    .join(AttendanceWindow, AttendanceWindow.id == AttendanceCheck.window_id)
                    .join(ActivitySession, ActivitySession.id == AttendanceWindow.session_id)
                    .where(
                        ActivitySession.activity_id.in_(act_ids),
                        AttendanceCheck.student_id == student_id,
                        AttendanceCheck.is_valid == True,  # noqa: E712
                    )
                )
            ).all()
            checked_windows_by_act: dict[int, set[int]] = {}
            for aid, wid in check_rows:
                if wid is not None:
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

        # Verify caller membership / manager role via Messaging Engine (ZERO DB tx open!).
        try:
            if require_manager:
                members = await self._engine.list_all_members_as_service(str(conv_uuid))
                caller_member = _find_human_member(members, caller.id)
                if caller_member is None:
                    raise AssistantProxyHTTPError(404, "group_not_found")
                if caller_member.role != "manager":
                    raise AssistantProxyHTTPError(
                        403, "forbidden", "Only group leaders can manage assistant settings"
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
