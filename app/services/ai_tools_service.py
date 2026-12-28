"""Service implementing Core's allowlisted `/ai-tools/v1/*` contract for AI Engine.

Invariants:
    - Zero database transactions held open across outbound Messaging Engine HTTP calls.
    - Strict C5 privacy allowlist: only PUBLISHED/ACTIVE/COMPLETED activities, never drafts,
      reviewer emails, questionnaires, or personal student registration/attendance status.
    - Leader push notification delivery is deferred; `notify_leaders` persists idempotency
      keys in `ai_leader_notifications` without calling `webpushr_service`.
"""
from __future__ import annotations

import logging
from typing import Callable, Optional, Sequence
import uuid

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import selectinload
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.ai.tokens import (
    format_org_id,
    parse_org_agent_sub,
    parse_personal_agent_sub,
)
from app.core import database as core_database
from app.exceptions import AuthorizationError, ServiceUnavailableError
from app.messaging.engine_client import (
    EngineError,
    EngineHTTPStatusError,
    MessagingEngineClient,
)
from app.messaging.tokens import MessagingTokenMinter
from app.models.activity import Activity
from app.models.activity_registration import ActivityRegistration
from app.models.enums import (
    ActivityEntryMode,
    ActivityStatus,
    RegistrationStatus,
    SessionStatus,
    StampRuleType,
    WaitlistStatus,
)
from app.models.messaging import (
    AILeaderNotification,
    AIPersonalDm,
    MessagingGroup,
    MessagingGroupActivity,
)
from app.services.permission_service import (
    POWER_PERSONAL_ASSISTANT_USE,
    PermissionService,
)
from app.models.organization import Organization
from app.models.registration_waitlist import RegistrationWaitlist
from app.models.stamp_rule import StampRule
from app.models.team_registration import ActivityTeam, CONFIRMED_TEAM_STATUSES
from app.models.user import User
from app.schemas.ai_tools import (
    ActivityRefOut,
    ActivitySearchOut,
    ActivitySessionOut,
    AgentCredentialOut,
    GroupContextOut,
    LeaderOut,
    PublicActivityOut,
    PublicRelatedRoleOut,
    UserNamesOut,
)
from app.services.activity_cluster_service import (
    build_related_roles_map,
    get_eligible_sessions,
    resolve_host_id,
)

logger = logging.getLogger(__name__)

PUBLIC_ACTIVITY_STATUSES: tuple[ActivityStatus, ...] = (
    ActivityStatus.PUBLISHED,
    ActivityStatus.ACTIVE,
    ActivityStatus.COMPLETED,
)


def _format_stamp_rule(rule: StampRule) -> str:
    """Render a StampRule row into a concise public-facing string for AI Engine."""
    name = rule.name.strip()
    desc = (rule.description or "").strip()
    if desc:
        return f"{name}: {desc}" if name else desc

    if rule.rule_type == StampRuleType.ALL_SESSIONS:
        detail = "Attend all sessions"
    elif rule.rule_type == StampRuleType.PER_SESSION:
        detail = "1 stamp per session attended"
    elif rule.rule_type == StampRuleType.SESSION_RANGE:
        req = rule.required_sessions or 1
        start = rule.from_session_number
        end = rule.to_session_number
        if start is not None and end is not None:
            detail = f"Attend {req} of sessions {start}-{end}"
        else:
            detail = f"Attend {req} session(s)"
    else:
        detail = "Issued manually by organizers"
    return f"{name} ({detail})" if name else detail


async def build_public_activity(
    session: AsyncSession, activity_id: int
) -> Optional[PublicActivityOut]:
    """Build strictly allowlisted public activity snapshot using an existing session."""
    activity = (
        await session.exec(
            select(Activity)
            .options(
                selectinload(Activity.stamp_rules),
            )
            .where(
                Activity.id == activity_id,
                Activity.status.in_(PUBLIC_ACTIVITY_STATUSES),
            )
        )
    ).first()
    if activity is None or activity.id is None:
        return None

    visible_sessions = await get_eligible_sessions(
        session, activity.id, include_cancelled=False
    )
    sessions_out = [
        ActivitySessionOut(
            starts_at=s.start_time,
            ends_at=s.end_time,
            venue=s.location,
        )
        for s in visible_sessions
    ]

    host_id = resolve_host_id(activity)
    roles_map = await build_related_roles_map(
        session, [host_id], include_internal=False
    )
    public_roles = roles_map.get(host_id, [])
    if activity.parent_activity_id is None and len(public_roles) <= 1:
        public_roles = []
    related_roles_out = [
        PublicRelatedRoleOut(
            id=r.id,
            role_label=r.role_label,
            status=r.status.value if hasattr(r.status, "value") else str(r.status),
            entry_mode=r.entry_mode.value if hasattr(r.entry_mode, "value") else str(r.entry_mode),
            registration_mode=(
                r.registration_mode.value
                if hasattr(r.registration_mode, "value")
                else str(r.registration_mode)
            ),
            max_participants=r.max_participants,
            max_teams=r.max_teams,
            current_participants=r.current_participants,
            confirmed_team_count=r.confirmed_team_count,
            has_waitlist=r.has_waitlist,
            requires_approval=r.requires_approval,
            registration_open=r.registration_open,
            registration_close=r.registration_close,
            start_date=r.start_date,
            end_date=r.end_date,
            eligible_session_ids=list(r.eligible_session_ids),
        )
        for r in public_roles
    ]

    ordered_rules = sorted(
        activity.stamp_rules,
        key=lambda r: (r.display_order, r.id or 0),
    )
    stamp_rules_out = [_format_stamp_rule(r) for r in ordered_rules]

    if activity.entry_mode == ActivityEntryMode.WALK_IN:
        registration_mode = "walk_in"
        max_participants = None
        remaining_spots = None
        has_waitlist = False
        waitlist_length: Optional[int] = 0
        team_size_min = None
        team_size_max = None
    elif activity.registration_mode == "TEAM":
        registration_mode = "team"
        confirmed_teams = int(
            (
                await session.exec(
                    select(sa.func.count(ActivityTeam.id)).where(
                        ActivityTeam.activity_id == activity.id,
                        ActivityTeam.status.in_(CONFIRMED_TEAM_STATUSES),
                    )
                )
            ).one()
        )
        waitlisted_teams = 0
        if activity.has_waitlist:
            waitlisted_teams = int(
                (
                    await session.exec(
                        select(sa.func.count(ActivityTeam.id)).where(
                            ActivityTeam.activity_id == activity.id,
                            ActivityTeam.status == "WAITLISTED",
                        )
                    )
                ).one()
            )
        max_participants = activity.max_teams
        remaining_spots = (
            max(0, activity.max_teams - confirmed_teams)
            if activity.max_teams is not None
            else None
        )
        has_waitlist = activity.has_waitlist
        waitlist_length = waitlisted_teams
        team_size_min = activity.team_size_min
        team_size_max = activity.team_size_max
    else:
        registration_mode = "individual"
        registered_count = int(
            (
                await session.exec(
                    select(sa.func.count(ActivityRegistration.id)).where(
                        ActivityRegistration.activity_id == activity.id,
                        ActivityRegistration.status == RegistrationStatus.REGISTERED,
                    )
                )
            ).one()
        )
        waitlist_count = 0
        if activity.has_waitlist:
            waitlist_count = int(
                (
                    await session.exec(
                        select(sa.func.count(RegistrationWaitlist.id)).where(
                            RegistrationWaitlist.activity_id == activity.id,
                            RegistrationWaitlist.status == WaitlistStatus.WAITING,
                        )
                    )
                ).one()
            )
        max_participants = activity.max_participants
        remaining_spots = (
            max(0, activity.max_participants - registered_count)
            if activity.max_participants is not None
            else None
        )
        has_waitlist = activity.has_waitlist
        waitlist_length = waitlist_count
        team_size_min = None
        team_size_max = None

    return PublicActivityOut(
        id=activity.id,
        org_id=format_org_id(activity.org_id),
        title=activity.title,
        description=activity.description,
        category=activity.category,
        status=activity.status.value,
        parent_activity_id=activity.parent_activity_id,
        role_label=activity.role_label,
        related_roles=related_roles_out,
        sessions=sessions_out,
        registration_open=activity.registration_open,
        registration_close=activity.registration_close,
        max_participants=max_participants,
        remaining_spots=remaining_spots,
        has_waitlist=has_waitlist,
        waitlist_length=waitlist_length,
        registration_mode=registration_mode,
        team_size_min=team_size_min,
        team_size_max=team_size_max,
        stamp_rules=stamp_rules_out,
    )


class AIToolsService:
    """Authoritative business-data read & agent credential service for AI Engine."""

    def __init__(
        self,
        *,
        engine_client: MessagingEngineClient,
        messaging_minter: MessagingTokenMinter,
        session_maker: Optional[Callable[[], AsyncSession]] = None,
    ) -> None:
        self._engine = engine_client
        self._messaging_minter = messaging_minter
        self._session_maker_override = session_maker

    def _open_session(self) -> AsyncSession:
        maker = self._session_maker_override or core_database.async_session_maker
        return maker()

    async def get_group_context(self, group_id: str) -> Optional[GroupContextOut]:
        """Resolve group org, conversation, active linked published activities, and live leaders."""
        try:
            group_uuid = uuid.UUID(group_id)
        except (ValueError, TypeError):
            return None

        # Short DB read (closed BEFORE Messaging Engine HTTP call).
        async with self._open_session() as session:
            group = (
                await session.exec(
                    select(MessagingGroup).where(
                        MessagingGroup.id == group_uuid,
                        MessagingGroup.status == "active",
                        MessagingGroup.assistant_enabled == True,  # noqa: E712
                    )
                )
            ).first()
            if group is None or group.org_id is None or group.conversation_id is None:
                return None

            org_id = group.org_id
            conv_uuid = group.conversation_id
            act_rows = (
                await session.exec(
                    select(MessagingGroupActivity.activity_id)
                    .join(Activity, Activity.id == MessagingGroupActivity.activity_id)
                    .where(
                        MessagingGroupActivity.group_id == group_uuid,
                        Activity.status.in_(PUBLIC_ACTIVITY_STATUSES),
                    )
                    .order_by(MessagingGroupActivity.activity_id.asc())
                )
            ).all()
            activity_ids = [int(aid) for aid in act_rows]

        # Messaging Engine call (ZERO DB transaction open).
        try:
            members = await self._engine.list_all_members_as_service(str(conv_uuid))
        except EngineHTTPStatusError as exc:
            if exc.status_code == 404:
                return None
            raise ServiceUnavailableError("Messaging service temporarily unavailable") from None
        except EngineError:
            raise ServiceUnavailableError("Messaging service temporarily unavailable") from None

        manager_subs = list(
            dict.fromkeys(
                m.sub for m in members if m.kind == "human" and m.role == "manager"
            )
        )

        leaders: list[LeaderOut] = []
        if manager_subs:
            async with self._open_session() as session:
                user_rows = (
                    await session.exec(
                        select(User.id, User.name)
                        .where(User.id.in_(manager_subs), User.is_active == True)  # noqa: E712
                        .order_by(User.name.asc(), User.id.asc())
                    )
                ).all()
                leaders = [LeaderOut(sub=uid, name=name) for uid, name in user_rows]

        return GroupContextOut(
            group_id=str(group_uuid),
            org_id=format_org_id(org_id),
            conversation_id=conv_uuid,
            leaders=leaders,
            activity_ids=activity_ids,
        )

    async def mint_agent_credential(self, agent_sub: str) -> Optional[AgentCredentialOut]:
        """Mint a short-lived Messaging Schema v6 agent credential for a registered org or personal agent.

        Supports:
            - V1 org agent `org-<org_id>-assistant` (requires active Organization; 404 otherwise)
            - V2 personal agent `pa-<user_id>` (requires active `ai_personal_dms` row AND current
              `PermissionService.can(user, 'personal_assistant.use')`; raises `AuthorizationError`
              on revoked role so the router returns `403 permission_denied`, or None for 404).
        """
        org_id = parse_org_agent_sub(agent_sub)
        if org_id is not None:
            async with self._open_session() as session:
                org = (
                    await session.exec(
                        select(Organization.id).where(
                            Organization.id == org_id,
                            Organization.is_active == True,  # noqa: E712
                        )
                    )
                ).first()
                if org is None:
                    return None

            minted = self._messaging_minter.mint_agent_token(agent_sub)
            return AgentCredentialOut(token=minted.token, expires_at=minted.expires_at)

        pa_user_id = parse_personal_agent_sub(agent_sub)
        if pa_user_id is None:
            return None

        async with self._open_session() as session:
            dm = (
                await session.exec(
                    select(AIPersonalDm).where(
                        AIPersonalDm.agent_sub == agent_sub,
                        AIPersonalDm.status == "active",
                    )
                )
            ).first()
            if dm is None:
                return None

            user = await session.get(User, dm.user_id)
            allowed = await PermissionService.can(
                session,
                user,
                POWER_PERSONAL_ASSISTANT_USE,
            )
            if not allowed:
                raise AuthorizationError("Personal assistant permission revoked")

        minted = self._messaging_minter.mint_agent_token(agent_sub)
        return AgentCredentialOut(token=minted.token, expires_at=minted.expires_at)

    async def get_public_activity(self, activity_id: int) -> Optional[PublicActivityOut]:
        """Return strictly allowlisted public activity fields, or None for drafts/missing."""
        async with self._open_session() as session:
            return await build_public_activity(session, activity_id)

    async def search_public_activities(self, *, query: str, limit: int = 5) -> ActivitySearchOut:
        """Search publicly visible activities by title/description (never drafts)."""
        trimmed = query.strip()
        if not trimmed:
            return ActivitySearchOut(activities=[])
        clamped_limit = max(1, min(10, limit))
        escaped = trimmed.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        prefix_pat = f"{escaped}%"
        contains_pat = f"%{escaped}%"

        rank_expr = sa.case(
            (Activity.title.ilike(prefix_pat, escape="\\"), 0),
            (Activity.title.ilike(contains_pat, escape="\\"), 1),
            else_=2,
        )
        async with self._open_session() as session:
            rows = (
                await session.exec(
                    select(Activity.id, Activity.org_id, Activity.title)
                    .where(
                        Activity.status.in_(PUBLIC_ACTIVITY_STATUSES),
                        sa.or_(
                            Activity.title.ilike(contains_pat, escape="\\"),
                            Activity.description.ilike(contains_pat, escape="\\"),
                        ),
                    )
                    .order_by(rank_expr.asc(), Activity.id.desc())
                    .limit(clamped_limit)
                )
            ).all()

        return ActivitySearchOut(
            activities=[
                ActivityRefOut(id=int(aid), org_id=format_org_id(int(org_id)), title=title)
                for aid, org_id, title in rows
                if aid is not None
            ]
        )

    async def resolve_user_names(self, subs: Sequence[str]) -> UserNamesOut:
        """Return `{sub: users.name}` for active users only (never emails/IDs/roles)."""
        unique_subs = list(dict.fromkeys(s.strip() for s in subs if isinstance(s, str) and s.strip()))
        if not unique_subs:
            return UserNamesOut(names={})

        async with self._open_session() as session:
            rows = (
                await session.exec(
                    select(User.id, User.name).where(
                        User.id.in_(unique_subs),
                        User.is_active == True,  # noqa: E712
                    )
                )
            ).all()

        return UserNamesOut(names={uid: name for uid, name in rows})

    async def notify_leaders(
        self,
        group_id: str,
        *,
        kind: str,
        message_id: uuid.UUID,
        summary: str,
        idempotency_key: str,
    ) -> bool:
        """Record an idempotent leader notification (push provider deferred).

        Returns True if the group exists and the notification was accepted/deduplicated,
        or False if the group does not exist / is not assistant-enabled.
        """
        try:
            group_uuid = uuid.UUID(group_id)
        except (ValueError, TypeError):
            return False

        async with self._open_session() as session:
            group = (
                await session.exec(
                    select(MessagingGroup.id).where(
                        MessagingGroup.id == group_uuid,
                        MessagingGroup.status == "active",
                        MessagingGroup.assistant_enabled == True,  # noqa: E712
                    )
                )
            ).first()
            if group is None:
                return False

            stmt = (
                pg_insert(AILeaderNotification)
                .values(
                    group_id=group_uuid,
                    idempotency_key=idempotency_key,
                    kind=kind,
                    message_id=message_id,
                    summary=summary,
                )
                .on_conflict_do_nothing(index_elements=["group_id", "idempotency_key"])
                .returning(AILeaderNotification.idempotency_key)
            )
            inserted = (await session.execute(stmt)).scalar_one_or_none()
            await session.commit()

        logger.info(
            "AI leader notification recorded (push delivery deferred): group_id=%s kind=%s deduplicated=%s",
            str(group_uuid),
            kind,
            inserted is None,
        )
        return True
