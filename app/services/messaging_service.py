"""Core Messaging Service: stateless DMs, crash-safe groups, leased invites, deletion, principals.

Strict concurrency and transaction invariants:
    1. Zero database transactions are held open across any outbound Engine httpx call.
    2. Every DB mutation follows the global lock hierarchy:
       messaging_groups -> messaging_group_invites -> messaging_group_invite_redemptions.
    3. Post-lock timestamps use PostgreSQL statement_timestamp().
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
import logging
import re
import secrets
from typing import Any, Callable, Optional, Sequence
import uuid

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.ai.client import AIEngineClient, AIEngineError
from app.ai.tokens import (
    format_org_agent_sub,
    format_org_id,
    parse_personal_agent_sub,
)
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
    EngineTimeoutError,
    EngineTransportError,
    MessagingEngineClient,
)
from app.models.messaging import (
    AIPersonalDm,
    MessagingGroup,
    MessagingGroupActivity,
    MessagingGroupInvite,
    MessagingGroupInviteRedemption,
)
from app.models.organization import Organization
from app.models.user import User
from app.schemas.messaging import (
    CreateDmResponse,
    CreateGroupResponse,
    GroupDetailResponse,
    GroupInviteSummary,
    InvitePreviewResponse,
    PrincipalProfile,
    PrincipalsResponse,
    RedeemInviteResponse,
    ResolvedGroupItem,
    ResolveGroupsResponse,
)
from app.services.ai_assistant_service import (
    load_linked_activities,
    resolve_and_authorize_org_activities,
)
from app.services.ai_tools_service import PUBLIC_ACTIVITY_STATUSES
from app.services.permission_service import (
    POWER_ACTIVITY_READ_INTERNAL,
    POWER_GROUP_ASSISTANT_MANAGE,
    PermissionService,
)

_PUBLIC_ACTIVITY_STATUS_VALUES = frozenset(s.value for s in PUBLIC_ACTIVITY_STATUSES)

logger = logging.getLogger(__name__)

CLIENT_KEY_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
INVITE_ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"
INVITE_CODE_RE = re.compile(r"^[23456789ABCDEFGHJKMNPQRSTUVWXYZ]{12}$")
INVITE_CODE_LENGTH = 12
INVITE_COLLISION_RETRIES = 3
LEASE_DURATION_SECONDS = 30
RESOLVE_CONCURRENCY_LIMIT = 8
STALE_PROVISIONING_AGE_SECONDS = 5
MAX_SELF_HEAL_ROWS = 10

_PRINCIPAL_RESOLVE_SQL = sa.text(
    """
    SELECT
        u.id,
        u.name AS display_name,
        org_pick.org_name AS org
    FROM users u
    LEFT JOIN students s ON s.user_id = u.id
    LEFT JOIN LATERAL (
        SELECT o.name AS org_name
        FROM organization_roles r
        JOIN organizations o ON o.id = r.org_id
        WHERE r.student_id = s.id
          AND r.is_active = TRUE
          AND o.is_active = TRUE
        ORDER BY
            CASE r.role::text
                WHEN 'PRESIDENT' THEN 1
                WHEN 'MEMBER' THEN 2
                ELSE 3
            END ASC,
            o.id ASC
        LIMIT 1
    ) AS org_pick ON TRUE
    WHERE u.is_active = TRUE
      AND u.id = ANY(:ids)
    """
)

_PRINCIPAL_SEARCH_SQL = sa.text(
    """
    SELECT
        u.id,
        u.name AS display_name,
        org_pick.org_name AS org
    FROM users u
    LEFT JOIN students s ON s.user_id = u.id
    LEFT JOIN LATERAL (
        SELECT o.name AS org_name
        FROM organization_roles r
        JOIN organizations o ON o.id = r.org_id
        WHERE r.student_id = s.id
          AND r.is_active = TRUE
          AND o.is_active = TRUE
        ORDER BY
            CASE r.role::text
                WHEN 'PRESIDENT' THEN 1
                WHEN 'MEMBER' THEN 2
                ELSE 3
            END ASC,
            o.id ASC
        LIMIT 1
    ) AS org_pick ON TRUE
    WHERE u.is_active = TRUE
      AND (:exclude_self = FALSE OR u.id <> :caller_id)
      AND u.name ILIKE :contains_pattern ESCAPE '\\'
    ORDER BY
        CASE WHEN u.name ILIKE :prefix_pattern ESCAPE '\\' THEN 0 ELSE 1 END ASC,
        LOWER(u.name) ASC,
        u.id ASC
    LIMIT :limit
    """
)


def normalize_invite_code(raw: str) -> str:
    """Normalize user-supplied invite codes (trim, uppercase, strip hyphens/spaces)."""
    return raw.strip().upper().replace("-", "").replace(" ", "")


def generate_invite_code() -> str:
    """Generate a 12-character CSPRNG Crockford uppercase invite code."""
    return "".join(secrets.choice(INVITE_ALPHABET) for _ in range(INVITE_CODE_LENGTH))


def _parse_uuid_or_not_found(raw: str, resource: str = "Group") -> uuid.UUID:
    try:
        return uuid.UUID(raw)
    except (ValueError, TypeError):
        raise NotFoundError(f"{resource} not found") from None


def _invite_summary(invite: MessagingGroupInvite) -> GroupInviteSummary:
    return GroupInviteSummary(
        code=invite.code,
        max_uses=invite.max_uses,
        use_count=invite.consumed_count,
        created_at=invite.created_at,
    )


def _find_member(members: Sequence[EngineMember], user_id: str) -> Optional[EngineMember]:
    target = f"human:{user_id}"
    for m in members:
        if m.principal == target:
            return m
    return None


class MessagingService:
    """Orchestrates Core DB state and Messaging Engine HTTP calls with zero long transactions."""

    def __init__(
        self,
        engine_client: MessagingEngineClient,
        session_maker: Optional[Callable[[], AsyncSession]] = None,
        ai_client: Optional[AIEngineClient] = None,
    ) -> None:
        self._engine = engine_client
        self._session_maker_override = session_maker
        self._ai_client = ai_client

    def _open_session(self) -> AsyncSession:
        maker = self._session_maker_override or core_database.async_session_maker
        return maker()

    async def _db_now(self, session: AsyncSession) -> datetime:
        result = await session.execute(sa.select(sa.func.statement_timestamp()))
        return result.scalar_one()

    async def _insert_active_invite(
        self,
        session: AsyncSession,
        *,
        group_id: uuid.UUID,
        created_by_user_id: str,
        max_uses: Optional[int],
        on_active_conflict_ignore: bool = False,
    ) -> Optional[MessagingGroupInvite]:
        """Insert a new active invite with up to 3 CSPRNG code-collision retries."""
        for _ in range(INVITE_COLLISION_RETRIES):
            invite_id = uuid.uuid4()
            code = generate_invite_code()
            now_ts = await self._db_now(session)
            stmt = pg_insert(MessagingGroupInvite).values(
                id=invite_id,
                group_id=group_id,
                code=code,
                created_by_user_id=created_by_user_id,
                max_uses=max_uses,
                consumed_count=0,
                reserved_count=0,
                revoked_at=None,
                created_at=now_ts,
            )
            if on_active_conflict_ignore:
                stmt = stmt.on_conflict_do_nothing(
                    index_elements=["group_id"],
                    index_where=sa.text("revoked_at IS NULL"),
                )
            stmt = stmt.returning(MessagingGroupInvite.id)
            try:
                async with session.begin_nested():
                    res = await session.execute(stmt)
                    inserted_id = res.scalar_one_or_none()
            except IntegrityError:
                continue

            if inserted_id is None:
                return None
            return await session.get(MessagingGroupInvite, inserted_id)

        raise ConflictError("Failed to generate a unique invite code; please retry")

    async def _get_active_invite(
        self, session: AsyncSession, group_id: uuid.UUID
    ) -> Optional[MessagingGroupInvite]:
        result = await session.exec(
            select(MessagingGroupInvite).where(
                MessagingGroupInvite.group_id == group_id,
                MessagingGroupInvite.revoked_at.is_(None),
            )
        )
        return result.first()

    # ------------------------------------------------------------------
    # Principals directory
    # ------------------------------------------------------------------

    async def resolve_principals(self, ids: list[str]) -> PrincipalsResponse:
        if len(ids) > 100:
            raise ValidationError("At most 100 principal IDs may be resolved at once")

        seen: set[str] = set()
        ordered_ids: list[str] = []
        for raw_id in ids:
            if not isinstance(raw_id, str):
                continue
            val = raw_id.strip()
            if val and val not in seen:
                seen.add(val)
                ordered_ids.append(val)

        if not ordered_ids:
            return PrincipalsResponse(principals=[])

        agent_ids = [uid for uid in ordered_ids if parse_personal_agent_sub(uid) is not None]
        human_ids = [uid for uid in ordered_ids if parse_personal_agent_sub(uid) is None]

        by_id: dict[str, PrincipalProfile] = {}
        async with self._open_session() as session:
            if human_ids:
                result = await session.execute(_PRINCIPAL_RESOLVE_SQL, {"ids": human_ids})
                rows = result.mappings().all()
                for row in rows:
                    by_id[row["id"]] = PrincipalProfile(
                        id=row["id"],
                        display_name=row["display_name"],
                        avatar_url=None,
                        kind="human",
                        org=row["org"],
                    )
            if agent_ids:
                dm_subs = (
                    await session.exec(
                        select(AIPersonalDm.agent_sub).where(
                            AIPersonalDm.agent_sub.in_(agent_ids),
                            AIPersonalDm.status == "active",
                        )
                    )
                ).all()
                for sub in dm_subs:
                    by_id[sub] = PrincipalProfile(
                        id=sub,
                        display_name="Campusly Assistant",
                        avatar_url=None,
                        kind="agent",
                        org=None,
                    )

        return PrincipalsResponse(
            principals=[by_id[uid] for uid in ordered_ids if uid in by_id]
        )

    async def search_principals(
        self,
        *,
        caller_id: str,
        query: str,
        limit: int = 20,
        exclude_self: bool = True,
    ) -> PrincipalsResponse:
        trimmed = query.strip()
        if not (1 <= len(trimmed) <= 64):
            raise ValidationError("Search query must be between 1 and 64 characters")
        if not (1 <= limit <= 50):
            raise ValidationError("limit must be between 1 and 50")

        escaped = trimmed.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        prefix_pattern = f"{escaped}%"
        contains_pattern = f"%{escaped}%"

        async with self._open_session() as session:
            result = await session.execute(
                _PRINCIPAL_SEARCH_SQL,
                {
                    "exclude_self": exclude_self,
                    "caller_id": caller_id,
                    "contains_pattern": contains_pattern,
                    "prefix_pattern": prefix_pattern,
                    "limit": limit,
                },
            )
            rows = result.mappings().all()

        return PrincipalsResponse(
            principals=[
                PrincipalProfile(
                    id=row["id"],
                    display_name=row["display_name"],
                    avatar_url=None,
                    kind="human",
                    org=row["org"],
                )
                for row in rows
            ]
        )

    # ------------------------------------------------------------------
    # Stateless DMs
    # ------------------------------------------------------------------

    async def create_or_get_dm(self, *, caller: User, peer_user_id: str) -> CreateDmResponse:
        peer_id = peer_user_id.strip()
        if not peer_id:
            raise ValidationError("peer_user_id is required")
        if peer_id == caller.id:
            raise ValidationError("Cannot create a direct message with yourself")

        # Short read-only DB check, closed BEFORE Engine HTTP call.
        resolved = await self.resolve_principals([peer_id])
        if not resolved.principals or resolved.principals[0].kind != "human":
            raise NotFoundError("User not found")
        peer_profile = resolved.principals[0]

        body = {
            "kind": "direct",
            "visibility": "private",
            "admission": "managed",
            "members": [
                {"kind": "human", "sub": caller.id},
                {"kind": "human", "sub": peer_profile.id},
            ],
        }
        try:
            conversation_id = await self._engine.provision_conversation(body)
        except EngineHTTPStatusError as exc:
            if exc.status_code == 400:
                raise ValidationError("Invalid direct conversation parameters") from None
            raise ServiceUnavailableError("Messaging service temporarily unavailable") from None
        except EngineError:
            raise ServiceUnavailableError("Messaging service temporarily unavailable") from None

        return CreateDmResponse(
            conversation_id=conversation_id,
            kind="direct",
            peer=peer_profile,
        )

    # ------------------------------------------------------------------
    # Crash-safe two-phase group provisioning
    # ------------------------------------------------------------------

    async def _best_effort_delete_ai_group(
        self,
        *,
        group_id: uuid.UUID,
        actor_id: Optional[str] = None,
    ) -> None:
        """Best-effort Core -> AI group deletion; outages never block terminal deletion paths."""
        if self._ai_client is None:
            return
        try:
            await self._ai_client.delete_group(
                group_id=str(group_id),
                actor_id=actor_id,
            )
        except AIEngineError:
            logger.warning(
                "Best-effort AI Engine delete_group failed: group_id=%s",
                str(group_id),
            )

    async def _best_effort_sync_ai_group(
        self,
        *,
        group_id: uuid.UUID,
        org_id: int,
        conversation_id_str: str,
        agent_sub: str,
        initial_mode: str,
        agent_joined_seq: int = 0,
        actor_id: str,
    ) -> bool:
        """Best-effort Core -> AI group registration with concurrent-delete compensation."""
        if self._ai_client is None:
            return False
        try:
            await self._ai_client.register_group(
                group_id=str(group_id),
                org_id=format_org_id(org_id),
                conversation_id=conversation_id_str,
                agent_sub=agent_sub,
                agent_joined_seq=agent_joined_seq,
                mode=initial_mode,
                actor_id=actor_id,
            )
        except AIEngineError:
            logger.warning(
                "Deferred AI Engine registration during group creation: group_id=%s",
                str(group_id),
            )
            return False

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
            await self._best_effort_delete_ai_group(group_id=group_id, actor_id=actor_id)
            return False
        return True

    async def _finalize_group_active(
        self, *, group_id: uuid.UUID, conversation_id_str: str, creator_user_id: str
    ) -> tuple[CreateGroupResponse, bool]:
        """Tx 2: Lock group FOR UPDATE, transition provisioning -> active, create default invite.

        Returns (CreateGroupResponse, created_fresh: bool).
        """
        conv_uuid = uuid.UUID(conversation_id_str)
        needs_ai_sync = False
        sync_org_id: Optional[int] = None
        sync_agent_sub: Optional[str] = None
        sync_mode = "auto"
        created_fresh = False

        async with self._open_session() as session:
            row = (
                await session.exec(
                    select(MessagingGroup)
                    .where(MessagingGroup.id == group_id)
                    .with_for_update()
                )
            ).first()
            if row is None or row.status in ("deleting", "deleted"):
                raise NotFoundError("Group no longer exists")

            if row.status == "active":
                return (
                    CreateGroupResponse(
                        conversation_id=str(row.conversation_id),
                        name=row.name,
                        description=row.description,
                        created_at=row.created_at,
                        active_invite=None,
                        org_id=row.org_id,
                        assistant_enabled=row.assistant_enabled,
                        agent_sub=row.agent_sub,
                        assistant_synced=row.assistant_synced_at is not None,
                    ),
                    False,
                )

            now_ts = await self._db_now(session)
            row.conversation_id = conv_uuid
            row.status = "active"
            row.updated_at = now_ts
            session.add(row)
            await session.flush()

            await self._insert_active_invite(
                session,
                group_id=row.id,
                created_by_user_id=creator_user_id,
                max_uses=None,
                on_active_conflict_ignore=True,
            )
            invite = await self._get_active_invite(session, row.id)
            row_name = row.name
            row_desc = row.description
            row_created_at = row.created_at
            row_org_id = row.org_id
            row_assistant_enabled = row.assistant_enabled
            row_agent_sub = row.agent_sub
            if row.assistant_enabled and row.org_id is not None and row.agent_sub is not None:
                needs_ai_sync = True
                sync_org_id = row.org_id
                sync_agent_sub = row.agent_sub
                sync_mode = row.assistant_initial_mode
            await session.commit()
            created_fresh = True

        assistant_synced = False
        if needs_ai_sync and sync_org_id is not None and sync_agent_sub is not None:
            assistant_synced = await self._best_effort_sync_ai_group(
                group_id=group_id,
                org_id=sync_org_id,
                conversation_id_str=str(conv_uuid),
                agent_sub=sync_agent_sub,
                initial_mode=sync_mode,
                actor_id=creator_user_id,
            )

        return (
            CreateGroupResponse(
                conversation_id=str(conv_uuid),
                name=row_name,
                description=row_desc,
                created_at=row_created_at,
                active_invite=_invite_summary(invite) if invite else None,
                org_id=row_org_id,
                assistant_enabled=row_assistant_enabled,
                agent_sub=row_agent_sub,
                assistant_synced=assistant_synced,
            ),
            created_fresh,
        )

    async def _mark_provisioning_deleted(self, *, group_id: uuid.UUID) -> None:
        async with self._open_session() as session:
            row = (
                await session.exec(
                    select(MessagingGroup)
                    .where(MessagingGroup.id == group_id)
                    .with_for_update()
                )
            ).first()
            if row is not None and row.status == "provisioning":
                now_ts = await self._db_now(session)
                row.status = "deleted"
                row.deleted_at = now_ts
                row.updated_at = now_ts
                session.add(row)
                await session.commit()

    async def create_group(
        self,
        *,
        caller: User,
        name: str,
        description: Optional[str] = "",
        client_key: Optional[str] = None,
        org_id: Optional[int] = None,
        activity_ids: Sequence[int] = (),
        enable_assistant: bool = False,
        assistant_mode: str = "auto",
    ) -> tuple[CreateGroupResponse, bool]:
        """Two-phase crash-safe group creation with optional org/activity/assistant binding.

        Returns (CreateGroupResponse, is_created_201: bool).
        """
        clean_name = name.strip()
        if not (1 <= len(clean_name) <= 100):
            raise ValidationError("Group name must be between 1 and 100 non-whitespace characters")

        clean_desc = "" if description is None else description
        if len(clean_desc) > 500:
            raise ValidationError("Group description must be at most 500 characters")

        if client_key is None:
            effective_client_key = uuid.uuid4().hex
        else:
            if not CLIENT_KEY_RE.fullmatch(client_key):
                raise ValidationError("client_key must match ^[A-Za-z0-9._-]{1,64}$")
            effective_client_key = client_key

        # Fail closed when AI Engine integration is disabled in configuration.
        if enable_assistant and self._ai_client is None:
            raise ServiceUnavailableError("AI Engine integration is disabled")

        # Validate org/activity permissions before creating the provisioning row.
        resolved_org_id: Optional[int] = None
        unique_aids: list[int] = []
        if org_id is not None or activity_ids or enable_assistant:
            async with self._open_session() as session:
                resolved_org_id, unique_aids = await resolve_and_authorize_org_activities(
                    session,
                    caller=caller,
                    org_id=org_id,
                    activity_ids=activity_ids,
                    require_org=enable_assistant,
                )

        agent_sub = (
            format_org_agent_sub(resolved_org_id)
            if (enable_assistant and resolved_org_id is not None)
            else None
        )

        # Tx 1: insert status='provisioning' (+ linked activity rows) OR handle replay / conflict.
        group_id = uuid.uuid4()
        engine_client_key = f"grp-{group_id.hex}"
        members_seed: list[dict[str, str]] = [
            {"kind": "human", "sub": caller.id, "role": "manager"}
        ]
        if agent_sub is not None:
            members_seed.append({"kind": "agent", "sub": agent_sub, "role": "member"})

        provision_body: dict[str, Any] = {
            "kind": "group",
            "visibility": "private",
            "admission": "managed",
            "client_key": engine_client_key,
            "members": members_seed,
        }

        async with self._open_session() as session:
            now_ts = await self._db_now(session)
            insert_stmt = (
                pg_insert(MessagingGroup)
                .values(
                    id=group_id,
                    conversation_id=None,
                    creator_user_id=caller.id,
                    client_key=effective_client_key,
                    engine_client_key=engine_client_key,
                    name=clean_name,
                    description=clean_desc,
                    provision_body=provision_body,
                    status="provisioning",
                    deleting_by_user_id=None,
                    org_id=resolved_org_id,
                    assistant_enabled=enable_assistant,
                    agent_sub=agent_sub,
                    assistant_initial_mode=assistant_mode,
                    assistant_last_mode=None,
                    assistant_joined_seq=0,
                    assistant_synced_at=None,
                    created_at=now_ts,
                    updated_at=now_ts,
                    deleted_at=None,
                )
                .on_conflict_do_nothing(index_elements=["creator_user_id", "client_key"])
                .returning(MessagingGroup.id)
            )
            inserted_id = (await session.execute(insert_stmt)).scalar_one_or_none()

            if inserted_id is not None:
                for aid in unique_aids:
                    await session.execute(
                        pg_insert(MessagingGroupActivity)
                        .values(
                            group_id=group_id,
                            activity_id=aid,
                            linked_by_user_id=caller.id,
                            created_at=now_ts,
                        )
                        .on_conflict_do_nothing(index_elements=["group_id", "activity_id"])
                    )
                await session.commit()
            else:
                existing = (
                    await session.exec(
                        select(MessagingGroup).where(
                            MessagingGroup.creator_user_id == caller.id,
                            MessagingGroup.client_key == effective_client_key,
                        )
                    )
                ).first()
                if existing is None:
                    raise ConflictError("Concurrent group provisioning conflict; please retry")

                existing_aids = sorted(
                    int(aid)
                    for aid in (
                        await session.exec(
                            select(MessagingGroupActivity.activity_id).where(
                                MessagingGroupActivity.group_id == existing.id
                            )
                        )
                    ).all()
                )
                if (
                    existing.name != clean_name
                    or existing.description != clean_desc
                    or existing.org_id != resolved_org_id
                    or existing.assistant_enabled != enable_assistant
                    or existing.assistant_initial_mode != assistant_mode
                    or existing_aids != sorted(unique_aids)
                ):
                    raise ConflictError("client_key was already used with different group metadata")

                if existing.status == "active":
                    # Never return active_invite on replay without live Engine manager check;
                    # callers fetch current invite via GET /api/messaging/groups/{cid}.
                    replay_gid = existing.id
                    replay_cid = str(existing.conversation_id)
                    replay_name = existing.name
                    replay_desc = existing.description
                    replay_created_at = existing.created_at
                    replay_org_id = existing.org_id
                    replay_enabled = existing.assistant_enabled
                    replay_agent_sub = existing.agent_sub
                    replay_synced = existing.assistant_synced_at is not None
                    replay_mode = existing.assistant_last_mode or existing.assistant_initial_mode
                    replay_joined_seq = existing.assistant_joined_seq
                    needs_replay_sync = (
                        replay_enabled
                        and not replay_synced
                        and replay_org_id is not None
                        and replay_agent_sub is not None
                    )
                    # Close DB session before optional best-effort AI registration below.
                    replay_resp_data = (
                        replay_gid,
                        replay_cid,
                        replay_name,
                        replay_desc,
                        replay_created_at,
                        replay_org_id,
                        replay_enabled,
                        replay_agent_sub,
                        replay_synced,
                        replay_mode,
                        replay_joined_seq,
                        needs_replay_sync,
                    )
                else:
                    replay_resp_data = None

                if replay_resp_data is None:
                    if existing.status in ("deleting", "deleted"):
                        raise NotFoundError("Group no longer exists")

                    # existing.status == "provisioning": resume Phase 2 with persisted provision_body.
                    group_id = existing.id
                    provision_body = dict(existing.provision_body)

        if "replay_resp_data" in locals() and replay_resp_data is not None:
            (
                replay_gid,
                replay_cid,
                replay_name,
                replay_desc,
                replay_created_at,
                replay_org_id,
                replay_enabled,
                replay_agent_sub,
                replay_synced,
                replay_mode,
                replay_joined_seq,
                needs_replay_sync,
            ) = replay_resp_data
            if needs_replay_sync and replay_org_id is not None and replay_agent_sub is not None:
                replay_synced = await self._best_effort_sync_ai_group(
                    group_id=replay_gid,
                    org_id=replay_org_id,
                    conversation_id_str=replay_cid,
                    agent_sub=replay_agent_sub,
                    initial_mode=replay_mode,
                    agent_joined_seq=replay_joined_seq,
                    actor_id=caller.id,
                )
            return (
                CreateGroupResponse(
                    conversation_id=replay_cid,
                    name=replay_name,
                    description=replay_desc,
                    created_at=replay_created_at,
                    active_invite=None,
                    org_id=replay_org_id,
                    assistant_enabled=replay_enabled,
                    agent_sub=replay_agent_sub,
                    assistant_synced=replay_synced,
                ),
                False,
            )

        # Phase 2 (HTTP — zero DB transaction open).
        try:
            conversation_id_str = await self._engine.provision_conversation(provision_body)
        except EngineHTTPStatusError as exc:
            if exc.status_code == 404:
                await self._mark_provisioning_deleted(group_id=group_id)
                raise NotFoundError("Group no longer exists") from None
            if exc.status_code == 409:
                raise ConflictError("Group provisioning key conflict") from None
            if exc.status_code in (400, 422):
                raise ValidationError(
                    f"Messaging group creation rejected ({exc.error_code or exc.status_code})"
                ) from None
            raise ServiceUnavailableError("Messaging service temporarily unavailable") from None
        except EngineError:
            raise ServiceUnavailableError("Messaging service temporarily unavailable") from None

        # Tx 2: finalize provisioning -> active + default invite.
        return await self._finalize_group_active(
            group_id=group_id,
            conversation_id_str=conversation_id_str,
            creator_user_id=caller.id,
        )

    # ------------------------------------------------------------------
    # Group metadata reads (no PATCH)
    # ------------------------------------------------------------------

    async def resolve_groups(
        self, *, caller: User, conversation_ids: list[str]
    ) -> ResolveGroupsResponse:
        if len(conversation_ids) > 100:
            raise ValidationError("At most 100 conversation_ids may be resolved at once")

        seen: set[uuid.UUID] = set()
        ordered_uuids: list[uuid.UUID] = []
        for raw in conversation_ids:
            try:
                parsed = uuid.UUID(raw)
            except (ValueError, TypeError):
                continue
            if parsed not in seen:
                seen.add(parsed)
                ordered_uuids.append(parsed)

        if not ordered_uuids:
            return ResolveGroupsResponse(groups=[])

        # Short read-only DB query + check for caller's stale provisioning rows.
        stale_candidates: list[tuple[uuid.UUID, dict[str, Any]]] = []
        async with self._open_session() as session:
            rows = (
                await session.exec(
                    select(MessagingGroup).where(
                        MessagingGroup.conversation_id.in_(ordered_uuids),
                        MessagingGroup.status.in_(["active", "deleting"]),
                    )
                )
            ).all()
            found_cids = {r.conversation_id for r in rows if r.conversation_id is not None}
            missing_cids = [cid for cid in ordered_uuids if cid not in found_cids]

            if missing_cids:
                now_ts = await self._db_now(session)
                cutoff = now_ts - timedelta(seconds=STALE_PROVISIONING_AGE_SECONDS)
                stale_rows = (
                    await session.exec(
                        select(MessagingGroup)
                        .where(
                            MessagingGroup.creator_user_id == caller.id,
                            MessagingGroup.status == "provisioning",
                            MessagingGroup.created_at < cutoff,
                        )
                        .order_by(MessagingGroup.created_at.desc())
                        .limit(MAX_SELF_HEAL_ROWS)
                    )
                ).all()
                stale_candidates = [(r.id, dict(r.provision_body)) for r in stale_rows]

        # Best-effort self-heal for stale provisioning rows (NO DB tx open during HTTP).
        if stale_candidates:
            healed_any = False
            for gid, pbody in stale_candidates:
                try:
                    cid_str = await self._engine.provision_conversation(pbody)
                except EngineHTTPStatusError as exc:
                    if exc.status_code == 404:
                        await self._mark_provisioning_deleted(group_id=gid)
                    continue
                except EngineError:
                    continue
                try:
                    await self._finalize_group_active(
                        group_id=gid,
                        conversation_id_str=cid_str,
                        creator_user_id=caller.id,
                    )
                    healed_any = True
                except NotFoundError:
                    continue

            if healed_any:
                async with self._open_session() as session:
                    rows = (
                        await session.exec(
                            select(MessagingGroup).where(
                                MessagingGroup.conversation_id.in_(ordered_uuids),
                                MessagingGroup.status.in_(["active", "deleting"]),
                            )
                        )
                    ).all()

        by_cid = {r.conversation_id: r for r in rows if r.conversation_id is not None}
        matched_rows = [by_cid[cid] for cid in ordered_uuids if cid in by_cid]
        if not matched_rows:
            return ResolveGroupsResponse(groups=[])

        # Bounded concurrent O(1) membership check via internal human `members:read` limit=1.
        sem = asyncio.Semaphore(RESOLVE_CONCURRENCY_LIMIT)

        async def _verify_member(group: MessagingGroup) -> Optional[ResolvedGroupItem]:
            async with sem:
                try:
                    is_member = await self._engine.check_human_membership(
                        str(group.conversation_id), caller.id
                    )
                except EngineError:
                    raise ServiceUnavailableError("Messaging service temporarily unavailable") from None
            if not is_member:
                return None
            return ResolvedGroupItem(
                conversation_id=str(group.conversation_id),
                name=group.name,
                description=group.description,
                created_at=group.created_at,
            )

        checked = await asyncio.gather(*(_verify_member(g) for g in matched_rows))
        return ResolveGroupsResponse(groups=[item for item in checked if item is not None])

    async def get_group_detail(
        self, *, caller: User, conversation_id: str
    ) -> GroupDetailResponse:
        conv_uuid = _parse_uuid_or_not_found(conversation_id)

        async with self._open_session() as session:
            group = (
                await session.exec(
                    select(MessagingGroup).where(
                        MessagingGroup.conversation_id == conv_uuid,
                        MessagingGroup.status.in_(["active", "deleting"]),
                    )
                )
            ).first()
            if group is None:
                raise NotFoundError("Group not found")
            invite = await self._get_active_invite(session, group.id)
            invite_summary = _invite_summary(invite) if invite else None
            group_status = group.status
            group_name = group.name
            group_desc = group.description
            group_created_at = group.created_at
            group_org_id = group.org_id
            group_assistant_enabled = group.assistant_enabled
            group_agent_sub = group.agent_sub
            group_org_name: Optional[str] = None
            if group.org_id is not None:
                org_row = await session.get(Organization, group.org_id)
                group_org_name = org_row.name if org_row is not None else None
            has_org_assistant_power = (
                group.org_id is not None
                and await PermissionService.can(
                    session, caller, POWER_GROUP_ASSISTANT_MANAGE, org_id=group.org_id
                )
            )
            has_org_read_internal = has_org_assistant_power or (
                group.org_id is not None
                and await PermissionService.can(
                    session, caller, POWER_ACTIVITY_READ_INTERNAL, org_id=group.org_id
                )
            )
            linked_activities = await load_linked_activities(session, group.id)

        # Engine membership & role check (NO DB tx open).
        try:
            members = await self._engine.list_all_members_as_service(str(conv_uuid))
        except EngineHTTPStatusError as exc:
            if exc.status_code == 404:
                raise NotFoundError("Group not found") from None
            raise ServiceUnavailableError("Messaging service temporarily unavailable") from None
        except EngineError:
            raise ServiceUnavailableError("Messaging service temporarily unavailable") from None

        caller_member = _find_member(members, caller.id)
        if caller_member is None:
            raise NotFoundError("Group not found")

        human_member_count = sum(1 for m in members if m.kind == "human")
        caller_role = "manager" if caller_member.role == "manager" else "member"
        can_manage_assistant = (caller_role == "manager") or has_org_assistant_power
        visible_invite = (
            invite_summary if (caller_role == "manager" and group_status == "active") else None
        )
        # Never expose DRAFT/unpublished linked activities to non-manager members lacking internal read access.
        visible_activities = (
            linked_activities
            if (caller_role == "manager" or has_org_read_internal)
            else [a for a in linked_activities if a.status in _PUBLIC_ACTIVITY_STATUS_VALUES]
        )
        return GroupDetailResponse(
            conversation_id=str(conv_uuid),
            name=group_name,
            description=group_desc,
            created_at=group_created_at,
            caller_role=caller_role,
            can_manage_assistant=can_manage_assistant,
            member_count=human_member_count,
            active_invite=visible_invite,
            org_id=group_org_id,
            org_name=group_org_name,
            assistant_enabled=group_assistant_enabled,
            agent_sub=group_agent_sub,
            linked_activities=visible_activities,
        )

    # ------------------------------------------------------------------
    # Group deletion (Core-routed) and manager roles
    # ------------------------------------------------------------------

    async def _finalize_group_deleted(self, *, group_id: uuid.UUID) -> None:
        async with self._open_session() as session:
            row = (
                await session.exec(
                    select(MessagingGroup)
                    .where(MessagingGroup.id == group_id)
                    .with_for_update()
                )
            ).first()
            if row is None:
                return
            if row.status != "deleted":
                now_ts = await self._db_now(session)
                row.status = "deleted"
                row.deleted_at = now_ts
                row.updated_at = now_ts
                session.add(row)
            await session.execute(
                sa.delete(MessagingGroupInvite).where(MessagingGroupInvite.group_id == group_id)
            )
            await session.commit()

    async def delete_group(self, *, caller: User, conversation_id: str) -> None:
        conv_uuid = _parse_uuid_or_not_found(conversation_id)

        async with self._open_session() as session:
            group = (
                await session.exec(
                    select(MessagingGroup).where(MessagingGroup.conversation_id == conv_uuid)
                )
            ).first()
            if group is None or group.status in ("provisioning", "deleted"):
                raise NotFoundError("Group not found")
            group_id = group.id

        # Check caller role via Engine service `members:read` (NO DB tx open).
        try:
            members = await self._engine.list_all_members_as_service(str(conv_uuid))
        except EngineHTTPStatusError as exc:
            if exc.status_code == 404:
                # Reconcile out-of-band or prior-crash Engine deletion.
                should_return_204 = False
                should_clean_ai = False
                async with self._open_session() as session:
                    row = (
                        await session.exec(
                            select(MessagingGroup)
                            .where(MessagingGroup.id == group_id)
                            .with_for_update()
                        )
                    ).first()
                    if row is not None and row.status != "deleted":
                        if row.status == "deleting" and row.deleting_by_user_id == caller.id:
                            should_return_204 = True
                        should_clean_ai = row.assistant_enabled or row.assistant_synced_at is not None
                        now_ts = await self._db_now(session)
                        row.status = "deleted"
                        row.deleted_at = now_ts
                        row.updated_at = now_ts
                        session.add(row)
                        await session.execute(
                            sa.delete(MessagingGroupInvite).where(
                                MessagingGroupInvite.group_id == group_id
                            )
                        )
                        await session.commit()
                if should_clean_ai:
                    await self._best_effort_delete_ai_group(
                        group_id=group_id, actor_id=caller.id
                    )
                if should_return_204:
                    return
                raise NotFoundError("Group not found") from None
            raise ServiceUnavailableError("Messaging service temporarily unavailable") from None
        except EngineError:
            raise ServiceUnavailableError("Messaging service temporarily unavailable") from None

        caller_member = _find_member(members, caller.id)
        if caller_member is None:
            raise NotFoundError("Group not found")
        if caller_member.role != "manager":
            raise AuthorizationError("Only group managers can delete the group")

        # Tx 1: Lock group FOR UPDATE -> status='deleting', revoke all active invites.
        # Capture AI cleanup flag UNDER the row lock so a concurrent enable_assistant cannot slip past.
        should_clean_ai = False
        async with self._open_session() as session:
            row = (
                await session.exec(
                    select(MessagingGroup)
                    .where(MessagingGroup.id == group_id)
                    .with_for_update()
                )
            ).first()
            if row is None or row.status == "deleted":
                raise NotFoundError("Group not found")
            should_clean_ai = row.assistant_enabled or row.assistant_synced_at is not None
            now_ts = await self._db_now(session)
            row.status = "deleting"
            row.deleting_by_user_id = caller.id
            row.updated_at = now_ts
            session.add(row)
            await session.execute(
                sa.update(MessagingGroupInvite)
                .where(
                    MessagingGroupInvite.group_id == group_id,
                    MessagingGroupInvite.revoked_at.is_(None),
                )
                .values(revoked_at=now_ts)
            )
            await session.commit()

        # HTTP: Call Engine POST /v1/conversations/{cid}/delete with zero-byte body.
        try:
            await self._engine.delete_group(str(conv_uuid))
        except EngineError:
            # Leave status='deleting' retryable by any manager.
            raise ServiceUnavailableError("Messaging service temporarily unavailable") from None

        # Tx 2: Mark status='deleted', deleted_at, purge invites (tombstone row remains).
        await self._finalize_group_deleted(group_id=group_id)

        # Best-effort AI Engine cleanup (outages never block group deletion).
        if should_clean_ai:
            await self._best_effort_delete_ai_group(group_id=group_id, actor_id=caller.id)

    async def set_member_role(
        self,
        *,
        caller: User,
        conversation_id: str,
        target_user_id: str,
        role: str,
    ) -> None:
        conv_uuid = _parse_uuid_or_not_found(conversation_id)
        target_id = target_user_id.strip()
        if not target_id:
            raise ValidationError("user_id is required")
        if role not in ("member", "manager"):
            raise ValidationError("role must be 'member' or 'manager'")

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

        # Check caller & target via Engine `members:read` (NO DB tx open).
        try:
            members = await self._engine.list_all_members_as_service(str(conv_uuid))
        except EngineHTTPStatusError as exc:
            if exc.status_code == 404:
                raise NotFoundError("Group not found") from None
            raise ServiceUnavailableError("Messaging service temporarily unavailable") from None
        except EngineError:
            raise ServiceUnavailableError("Messaging service temporarily unavailable") from None

        caller_member = _find_member(members, caller.id)
        if caller_member is None:
            raise NotFoundError("Group not found")
        if caller_member.role != "manager":
            raise AuthorizationError("Only group managers can update member roles")

        target_member = _find_member(members, target_id)
        if target_member is None:
            raise NotFoundError("Member not found")

        if role == "manager":
            async with self._open_session() as session:
                target_user = await session.get(User, target_id)
                if target_user is None or not target_user.is_active:
                    raise ValidationError("Cannot promote an inactive user to manager")

        # Engine role update (NO DB tx open).
        try:
            await self._engine.set_member_role(str(conv_uuid), target_id, role)
        except EngineHTTPStatusError as exc:
            if exc.status_code == 409:
                raise ConflictError("Cannot demote the last manager of the group") from None
            if exc.status_code == 404:
                raise NotFoundError("Group or member not found") from None
            raise ServiceUnavailableError("Messaging service temporarily unavailable") from None
        except EngineError:
            raise ServiceUnavailableError("Messaging service temporarily unavailable") from None

    # ------------------------------------------------------------------
    # Manager invite management
    # ------------------------------------------------------------------

    async def _verify_active_group_manager(
        self, *, caller: User, conversation_id: str
    ) -> uuid.UUID:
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

        try:
            members = await self._engine.list_all_members_as_service(str(conv_uuid))
        except EngineHTTPStatusError as exc:
            if exc.status_code == 404:
                raise NotFoundError("Group not found") from None
            raise ServiceUnavailableError("Messaging service temporarily unavailable") from None
        except EngineError:
            raise ServiceUnavailableError("Messaging service temporarily unavailable") from None

        caller_member = _find_member(members, caller.id)
        if caller_member is None:
            raise NotFoundError("Group not found")
        if caller_member.role != "manager":
            raise AuthorizationError("Only group managers can manage group invites")
        return group_id

    async def create_or_rotate_invite(
        self,
        *,
        caller: User,
        conversation_id: str,
        max_uses: Optional[int] = None,
    ) -> GroupInviteSummary:
        if max_uses is not None and not (1 <= max_uses <= 1_000_000):
            raise ValidationError("max_uses must be between 1 and 1,000,000")

        group_id = await self._verify_active_group_manager(
            caller=caller, conversation_id=conversation_id
        )

        # Single tx: lock messaging_groups FOR UPDATE (serializing concurrent rotations)
        # -> revoke old active invite -> insert new.
        async with self._open_session() as session:
            group = (
                await session.exec(
                    select(MessagingGroup)
                    .where(MessagingGroup.id == group_id)
                    .with_for_update()
                )
            ).first()
            if group is None or group.status != "active":
                raise NotFoundError("Group not found")

            now_ts = await self._db_now(session)
            await session.execute(
                sa.update(MessagingGroupInvite)
                .where(
                    MessagingGroupInvite.group_id == group_id,
                    MessagingGroupInvite.revoked_at.is_(None),
                )
                .values(revoked_at=now_ts)
            )
            await session.flush()

            invite = await self._insert_active_invite(
                session,
                group_id=group_id,
                created_by_user_id=caller.id,
                max_uses=max_uses,
                on_active_conflict_ignore=False,
            )
            if invite is None:
                raise ConflictError("Failed to create group invite")
            await session.commit()
            return _invite_summary(invite)

    async def revoke_invite(self, *, caller: User, conversation_id: str) -> None:
        group_id = await self._verify_active_group_manager(
            caller=caller, conversation_id=conversation_id
        )

        async with self._open_session() as session:
            group = (
                await session.exec(
                    select(MessagingGroup)
                    .where(MessagingGroup.id == group_id)
                    .with_for_update(read=True)
                )
            ).first()
            if group is None or group.status != "active":
                raise NotFoundError("Group not found")

            now_ts = await self._db_now(session)
            await session.execute(
                sa.update(MessagingGroupInvite)
                .where(
                    MessagingGroupInvite.group_id == group_id,
                    MessagingGroupInvite.revoked_at.is_(None),
                )
                .values(revoked_at=now_ts)
            )
            await session.commit()

    # ------------------------------------------------------------------
    # Invite preview & leased-reservation redemption
    # ------------------------------------------------------------------

    async def _cleanup_orphaned_group(
        self, *, group_id: uuid.UUID, conversation_id: uuid.UUID, call_engine_delete: bool
    ) -> None:
        was_assistant_enabled = False
        if call_engine_delete:
            # Transition to deleting and revoke invites first so no new redemptions slip in;
            # only finalize deleted once Engine confirms 204 or 404.
            async with self._open_session() as session:
                row = (
                    await session.exec(
                        select(MessagingGroup)
                        .where(MessagingGroup.id == group_id)
                        .with_for_update()
                    )
                ).first()
                if row is not None and row.status != "deleted":
                    was_assistant_enabled = (
                        row.assistant_enabled or row.assistant_synced_at is not None
                    )
                    now_ts = await self._db_now(session)
                    row.status = "deleting"
                    row.updated_at = now_ts
                    session.add(row)
                    await session.execute(
                        sa.update(MessagingGroupInvite)
                        .where(
                            MessagingGroupInvite.group_id == group_id,
                            MessagingGroupInvite.revoked_at.is_(None),
                        )
                        .values(revoked_at=now_ts)
                    )
                    await session.commit()
            try:
                await self._engine.delete_group(str(conversation_id))
            except EngineHTTPStatusError as exc:
                if exc.status_code != 404:
                    return
            except EngineError:
                return
        else:
            async with self._open_session() as session:
                row = await session.get(MessagingGroup, group_id)
                was_assistant_enabled = bool(
                    row and (row.assistant_enabled or row.assistant_synced_at is not None)
                )
        await self._finalize_group_deleted(group_id=group_id)
        if was_assistant_enabled:
            await self._best_effort_delete_ai_group(group_id=group_id)

    async def _reconcile_expired_leases(
        self,
        *,
        group_id: uuid.UUID,
        invite_id: uuid.UUID,
        member_principals: set[str],
        snapshot_at: datetime,
    ) -> Optional[tuple[Optional[int], int, int]]:
        """Reconcile leases that expired before `snapshot_at` against the Engine member snapshot.

        Strictly follows lock order: messaging_groups FOR SHARE ->
        messaging_group_invites FOR UPDATE -> messaging_group_invite_redemptions FOR UPDATE.
        Returns (max_uses, consumed_count, reserved_count) if invite still exists, else None.
        """
        async with self._open_session() as session:
            group = (
                await session.exec(
                    select(MessagingGroup)
                    .where(MessagingGroup.id == group_id)
                    .with_for_update(read=True)
                )
            ).first()
            if group is None:
                return None

            invite = (
                await session.exec(
                    select(MessagingGroupInvite)
                    .where(MessagingGroupInvite.id == invite_id)
                    .with_for_update()
                )
            ).first()
            if invite is None:
                return None

            now_ts = await self._db_now(session)
            expired_rows = (
                await session.exec(
                    select(MessagingGroupInviteRedemption)
                    .where(
                        MessagingGroupInviteRedemption.invite_id == invite_id,
                        MessagingGroupInviteRedemption.state == "reserved",
                        MessagingGroupInviteRedemption.lease_expires_at <= snapshot_at,
                    )
                    .with_for_update()
                )
            ).all()

            for row in expired_rows:
                if f"human:{row.user_id}" in member_principals:
                    row.state = "redeemed"
                    row.lease_token = None
                    row.lease_expires_at = None
                    row.redemption_count += 1
                    row.redeemed_at = now_ts
                    invite.reserved_count = max(0, invite.reserved_count - 1)
                    invite.consumed_count += 1
                    session.add(row)
                else:
                    invite.reserved_count = max(0, invite.reserved_count - 1)
                    if row.redemption_count == 0:
                        await session.delete(row)
                    else:
                        row.state = "redeemed"
                        row.lease_token = None
                        row.lease_expires_at = None
                        session.add(row)

            session.add(invite)
            await session.commit()
            return invite.max_uses, invite.consumed_count, invite.reserved_count

    async def preview_invite(self, *, caller: User, raw_code: str) -> InvitePreviewResponse:
        norm_code = normalize_invite_code(raw_code)
        if not INVITE_CODE_RE.fullmatch(norm_code):
            raise NotFoundError("Invite not found")

        async with self._open_session() as session:
            stmt = (
                select(MessagingGroupInvite, MessagingGroup)
                .join(MessagingGroup, MessagingGroup.id == MessagingGroupInvite.group_id)
                .where(
                    MessagingGroupInvite.code == norm_code,
                    MessagingGroupInvite.revoked_at.is_(None),
                    MessagingGroup.status == "active",
                )
            )
            pair = (await session.exec(stmt)).first()
            if pair is None:
                raise NotFoundError("Invite not found")
            invite, group = pair
            invite_id = invite.id
            group_id = group.id
            conv_uuid = group.conversation_id
            group_name = group.name
            group_desc = group.description
            max_uses = invite.max_uses
            consumed_count = invite.consumed_count
            reserved_count = invite.reserved_count
            snapshot_at = await self._db_now(session)

        if conv_uuid is None:
            raise NotFoundError("Invite not found")

        # Engine membership read (NO DB tx open).
        try:
            members = await self._engine.list_all_members_as_service(str(conv_uuid))
        except EngineHTTPStatusError as exc:
            if exc.status_code == 404:
                await self._cleanup_orphaned_group(
                    group_id=group_id, conversation_id=conv_uuid, call_engine_delete=False
                )
                raise NotFoundError("Invite not found") from None
            raise ServiceUnavailableError("Messaging service temporarily unavailable") from None
        except EngineError:
            raise ServiceUnavailableError("Messaging service temporarily unavailable") from None

        human_members = [m for m in members if m.kind == "human"]
        if len(human_members) == 0:
            await self._cleanup_orphaned_group(
                group_id=group_id, conversation_id=conv_uuid, call_engine_delete=True
            )
            raise NotFoundError("Invite not found")

        member_principals = {m.principal for m in members}
        if reserved_count > 0:
            reconciled = await self._reconcile_expired_leases(
                group_id=group_id,
                invite_id=invite_id,
                member_principals=member_principals,
                snapshot_at=snapshot_at,
            )
            if reconciled is None:
                raise NotFoundError("Invite not found")
            max_uses, consumed_count, reserved_count = reconciled

        already_member = f"human:{caller.id}" in member_principals
        if not already_member and max_uses is not None and (consumed_count + reserved_count) >= max_uses:
            raise NotFoundError("Invite not found")

        manager_ids = [m.sub for m in human_members if m.role == "manager"]
        manager_names: list[str] = []
        if manager_ids:
            async with self._open_session() as session:
                res = await session.exec(
                    select(User.name)
                    .where(User.id.in_(manager_ids), User.is_active == True)  # noqa: E712
                    .order_by(User.name.asc(), User.id.asc())
                )
                manager_names = list(res.all())

        return InvitePreviewResponse(
            code=norm_code,
            conversation_id=str(conv_uuid) if already_member else None,
            group_name=group_name,
            description=group_desc,
            member_count=len(human_members),
            manager_names=manager_names,
            already_member=already_member,
        )

    async def redeem_invite(self, *, caller: User, raw_code: str) -> RedeemInviteResponse:
        norm_code = normalize_invite_code(raw_code)
        if not INVITE_CODE_RE.fullmatch(norm_code):
            raise NotFoundError("Invite not found")

        # Step 0a: Read-only lookup of (invite, group).
        async with self._open_session() as session:
            stmt = (
                select(MessagingGroupInvite, MessagingGroup)
                .join(MessagingGroup, MessagingGroup.id == MessagingGroupInvite.group_id)
                .where(
                    MessagingGroupInvite.code == norm_code,
                    MessagingGroupInvite.revoked_at.is_(None),
                    MessagingGroup.status == "active",
                )
            )
            pair = (await session.exec(stmt)).first()
            if pair is None:
                raise NotFoundError("Invite not found")
            invite, group = pair
            invite_id = invite.id
            group_id = group.id
            conv_uuid = group.conversation_id
            group_name = group.name
            group_desc = group.description
            snapshot_at = await self._db_now(session)

        if conv_uuid is None:
            raise NotFoundError("Invite not found")

        # Step 0b: Paginate Engine service `members:read` (NO DB tx open).
        try:
            members = await self._engine.list_all_members_as_service(str(conv_uuid))
        except EngineHTTPStatusError as exc:
            if exc.status_code == 404:
                await self._cleanup_orphaned_group(
                    group_id=group_id, conversation_id=conv_uuid, call_engine_delete=False
                )
                raise NotFoundError("Invite not found") from None
            raise ServiceUnavailableError("Messaging service temporarily unavailable") from None
        except EngineError:
            raise ServiceUnavailableError("Messaging service temporarily unavailable") from None

        # Step 0c: R3 empty-group GC (sole human manager left; ignore agent-only rooms).
        if not any(m.kind == "human" for m in members):
            await self._cleanup_orphaned_group(
                group_id=group_id, conversation_id=conv_uuid, call_engine_delete=True
            )
            raise NotFoundError("Invite not found")

        member_principals = {m.principal for m in members}

        # Step 0d: Reconcile leases expired before snapshot_at against fetched Engine member set.
        reconciled = await self._reconcile_expired_leases(
            group_id=group_id,
            invite_id=invite_id,
            member_principals=member_principals,
            snapshot_at=snapshot_at,
        )
        if reconciled is None:
            raise NotFoundError("Invite not found")

        # Step 0e: Already-member check (zero-burn OR finalize crashed in-flight retry).
        if f"human:{caller.id}" in member_principals:
            finalized_pending = False
            async with self._open_session() as session:
                group_lock = (
                    await session.exec(
                        select(MessagingGroup)
                        .where(MessagingGroup.id == group_id)
                        .with_for_update(read=True)
                    )
                ).first()
                if group_lock is not None:
                    inv_lock = (
                        await session.exec(
                            select(MessagingGroupInvite)
                            .where(MessagingGroupInvite.id == invite_id)
                            .with_for_update()
                        )
                    ).first()
                    if inv_lock is not None:
                        redemption = (
                            await session.exec(
                                select(MessagingGroupInviteRedemption)
                                .where(
                                    MessagingGroupInviteRedemption.invite_id == invite_id,
                                    MessagingGroupInviteRedemption.user_id == caller.id,
                                )
                                .with_for_update()
                            )
                        ).first()
                        if redemption is not None and redemption.state == "reserved":
                            now_ts = await self._db_now(session)
                            redemption.state = "redeemed"
                            redemption.lease_token = None
                            redemption.lease_expires_at = None
                            redemption.redemption_count += 1
                            redemption.redeemed_at = now_ts
                            inv_lock.reserved_count = max(0, inv_lock.reserved_count - 1)
                            inv_lock.consumed_count += 1
                            session.add(redemption)
                            session.add(inv_lock)
                            await session.commit()
                            finalized_pending = True

            return RedeemInviteResponse(
                conversation_id=str(conv_uuid),
                name=group_name,
                description=group_desc,
                already_member=not finalized_pending,
            )

        # Step 1 (Tx 1 — atomic slot reservation under global lock hierarchy).
        lease_token = uuid.uuid4()
        async with self._open_session() as session:
            group_lock = (
                await session.exec(
                    select(MessagingGroup)
                    .where(MessagingGroup.id == group_id)
                    .with_for_update(read=True)
                )
            ).first()
            if group_lock is None or group_lock.status != "active":
                raise NotFoundError("Invite not found")

            inv_lock = (
                await session.exec(
                    select(MessagingGroupInvite)
                    .where(MessagingGroupInvite.id == invite_id)
                    .with_for_update()
                )
            ).first()
            if inv_lock is None or inv_lock.revoked_at is not None:
                raise NotFoundError("Invite not found")

            existing_redemption = (
                await session.exec(
                    select(MessagingGroupInviteRedemption)
                    .where(
                        MessagingGroupInviteRedemption.invite_id == invite_id,
                        MessagingGroupInviteRedemption.user_id == caller.id,
                    )
                    .with_for_update()
                )
            ).first()

            if existing_redemption is not None and existing_redemption.state == "reserved":
                raise ConflictError("Invite redemption already in progress")

            if (
                existing_redemption is not None
                and existing_redemption.state == "redeemed"
                and existing_redemption.redeemed_at is not None
                and existing_redemption.redeemed_at >= snapshot_at
            ):
                # A concurrent redemption for this user completed after our Step 0 snapshot;
                # treat idempotently as already_member without consuming another use.
                return RedeemInviteResponse(
                    conversation_id=str(conv_uuid),
                    name=group_name,
                    description=group_desc,
                    already_member=True,
                )

            if (
                inv_lock.max_uses is not None
                and (inv_lock.consumed_count + inv_lock.reserved_count) >= inv_lock.max_uses
            ):
                raise ConflictError("Invite usage limit reached")

            now_ts = await self._db_now(session)
            lease_expires = now_ts + timedelta(seconds=LEASE_DURATION_SECONDS)
            inv_lock.reserved_count += 1
            session.add(inv_lock)

            if existing_redemption is not None:
                existing_redemption.state = "reserved"
                existing_redemption.lease_token = lease_token
                existing_redemption.lease_expires_at = lease_expires
                session.add(existing_redemption)
            else:
                session.add(
                    MessagingGroupInviteRedemption(
                        invite_id=invite_id,
                        user_id=caller.id,
                        state="reserved",
                        redemption_count=0,
                        lease_token=lease_token,
                        lease_expires_at=lease_expires,
                        created_at=now_ts,
                        redeemed_at=None,
                    )
                )
            await session.commit()

        # Step 2 (HTTP — NO DB tx open): Engine members/add omitting `role`.
        try:
            await self._engine.add_member(str(conv_uuid), caller.id)
        except EngineHTTPStatusError as exc:
            if exc.status_code in (502, 504):
                # Proxy/gateway errors are ambiguous (Engine may have committed): keep lease intact.
                raise ServiceUnavailableError(
                    "Messaging service timed out; please retry to confirm membership"
                ) from None
            # Concrete Engine HTTP error: release reservation fenced by lease_token.
            await self._release_reservation_fenced(
                group_id=group_id,
                invite_id=invite_id,
                user_id=caller.id,
                lease_token=lease_token,
            )
            if exc.status_code == 404:
                raise NotFoundError("Group not found") from None
            raise ServiceUnavailableError("Messaging service temporarily unavailable") from None
        except (EngineTimeoutError, EngineTransportError):
            # Ambiguous transport error/timeout: leave 30s lease intact for Step 0 reconciliation!
            raise ServiceUnavailableError(
                "Messaging service timed out; please retry to confirm membership"
            ) from None

        # Step 3 (Tx 2 — fenced by lease_token): finalize reservation even if invite was revoked in flight.
        await self._finalize_reservation_fenced(
            group_id=group_id,
            invite_id=invite_id,
            user_id=caller.id,
            lease_token=lease_token,
        )
        return RedeemInviteResponse(
            conversation_id=str(conv_uuid),
            name=group_name,
            description=group_desc,
            already_member=False,
        )

    async def _finalize_reservation_fenced(
        self,
        *,
        group_id: uuid.UUID,
        invite_id: uuid.UUID,
        user_id: str,
        lease_token: uuid.UUID,
    ) -> None:
        async with self._open_session() as session:
            group_lock = (
                await session.exec(
                    select(MessagingGroup)
                    .where(MessagingGroup.id == group_id)
                    .with_for_update(read=True)
                )
            ).first()
            if group_lock is None:
                return

            inv_lock = (
                await session.exec(
                    select(MessagingGroupInvite)
                    .where(MessagingGroupInvite.id == invite_id)
                    .with_for_update()
                )
            ).first()
            if inv_lock is None:
                return

            redemption = (
                await session.exec(
                    select(MessagingGroupInviteRedemption)
                    .where(
                        MessagingGroupInviteRedemption.invite_id == invite_id,
                        MessagingGroupInviteRedemption.user_id == user_id,
                    )
                    .with_for_update()
                )
            ).first()
            if (
                redemption is not None
                and redemption.state == "reserved"
                and redemption.lease_token == lease_token
            ):
                now_ts = await self._db_now(session)
                redemption.state = "redeemed"
                redemption.lease_token = None
                redemption.lease_expires_at = None
                redemption.redemption_count += 1
                redemption.redeemed_at = now_ts
                inv_lock.reserved_count = max(0, inv_lock.reserved_count - 1)
                inv_lock.consumed_count += 1
                session.add(redemption)
                session.add(inv_lock)
                await session.commit()

    async def _release_reservation_fenced(
        self,
        *,
        group_id: uuid.UUID,
        invite_id: uuid.UUID,
        user_id: str,
        lease_token: uuid.UUID,
    ) -> None:
        async with self._open_session() as session:
            group_lock = (
                await session.exec(
                    select(MessagingGroup)
                    .where(MessagingGroup.id == group_id)
                    .with_for_update(read=True)
                )
            ).first()
            if group_lock is None:
                return

            inv_lock = (
                await session.exec(
                    select(MessagingGroupInvite)
                    .where(MessagingGroupInvite.id == invite_id)
                    .with_for_update()
                )
            ).first()
            if inv_lock is None:
                return

            redemption = (
                await session.exec(
                    select(MessagingGroupInviteRedemption)
                    .where(
                        MessagingGroupInviteRedemption.invite_id == invite_id,
                        MessagingGroupInviteRedemption.user_id == user_id,
                    )
                    .with_for_update()
                )
            ).first()
            if (
                redemption is not None
                and redemption.state == "reserved"
                and redemption.lease_token == lease_token
            ):
                inv_lock.reserved_count = max(0, inv_lock.reserved_count - 1)
                session.add(inv_lock)
                if redemption.redemption_count == 0:
                    await session.delete(redemption)
                else:
                    redemption.state = "redeemed"
                    redemption.lease_token = None
                    redemption.lease_expires_at = None
                    session.add(redemption)
                await session.commit()
