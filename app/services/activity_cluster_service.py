"""Canonical cluster resolution, root-first locking, Redis sync, and role lifecycle service.

All `ActivitySession` / `.sessions` readers and all participation/cluster writers
go through this module so child role activities (which own zero `ActivitySession`
rows) inherit Host sessions cleanly with zero deadlocks or TOCTOU races.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Optional, Sequence

import redis.asyncio as redis
import sqlalchemy as sa
from sqlalchemy import delete, func, or_, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import selectinload
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.config import settings
from app.core.constants import REGISTRATION_LOCKDOWN_DAYS
from app.exceptions import AuthorizationError, ConflictError, NotFoundError, ValidationError
from app.models.activity import Activity
from app.models.activity_registration import ActivityRegistration
from app.models.activity_session import ActivitySession
from app.models.activity_session_role import ActivitySessionRole
from app.models.attendance_check import AttendanceCheck
from app.models.attendance_window import AttendanceWindow
from app.models.enums import (
    ActivityEntryMode,
    ActivityStatus,
    RegistrationMode,
    RegistrationStatus,
    SessionStatus,
    UserRegistrationState,
    WaitlistStatus,
)
from app.models.registration_waitlist import RegistrationWaitlist
from app.models.session_volunteer import SessionVolunteer
from app.models.stamp_rule import StampRule
from app.models.team_registration import (
    ACTIVE_TEAM_STATUSES,
    CONFIRMED_TEAM_STATUSES,
    ActivityTeam,
    ActivityTeamMembership,
)
from app.models.volunteer_scan_log import VolunteerScanLog
from app.schemas.activity import (
    ActivityDetailResponse,
    ActivityRoleCreateRequest,
    ActivityRoleLinkRequest,
    ActivityRolesListResponse,
    ActivityRoleUnlinkResponse,
    ActivitySessionResponse,
    OtherActiveRoleInfo,
    ParentActivitySummary,
    RelatedRoleSummary,
    SessionRolesUpdateRequest,
    StampRuleResponse,
)
from app.services.registration_policy import withdrawal_deadline
from app.utils.datetime_utils import ensure_timezone_aware

logger = logging.getLogger(__name__)

PUBLIC_CLUSTER_STATUSES: tuple[ActivityStatus, ...] = (
    ActivityStatus.PUBLISHED,
    ActivityStatus.ACTIVE,
    ActivityStatus.COMPLETED,
)

LIVE_CLUSTER_STATUSES: tuple[ActivityStatus, ...] = (
    ActivityStatus.PUBLISHED,
    ActivityStatus.ACTIVE,
)

ACTIVE_REGISTRATION_STATUSES: tuple[RegistrationStatus, ...] = (
    RegistrationStatus.REGISTERED,
    RegistrationStatus.PENDING_APPROVAL,
    RegistrationStatus.PENDING_PRIORITY,
)

REDIS_ACTIVE_RECEIPT_STATUSES: frozenset[str] = frozenset(
    {"REGISTERED", "WAITLIST", "PENDING_PRIORITY"}
)


def resolve_host_id(activity: Activity) -> int:
    """Return the Host activity ID for any standalone, Host, or child activity."""
    host_id = activity.parent_activity_id or activity.id
    if host_id is None:
        raise ValueError("Activity must have an ID or parent_activity_id")
    return int(host_id)


async def is_clustered_activity(session: AsyncSession, activity: Activity) -> bool:
    """Return True iff `activity` is a child role OR a Host with at least one linked child."""
    if activity.parent_activity_id is not None:
        return True
    if activity.id is None:
        return False
    child_id = (
        await session.exec(
            select(Activity.id)
            .where(Activity.parent_activity_id == activity.id)
            .limit(1)
        )
    ).first()
    return child_id is not None


async def is_clustered_activity_id(session: AsyncSession, activity_id: int) -> bool:
    """Return True iff `activity_id` is part of a multi-role cluster."""
    row = (
        await session.exec(
            select(Activity.id, Activity.parent_activity_id).where(Activity.id == activity_id)
        )
    ).first()
    if row is None:
        return False
    if row[1] is not None:
        return True
    child_id = (
        await session.exec(
            select(Activity.id).where(Activity.parent_activity_id == activity_id).limit(1)
        )
    ).first()
    return child_id is not None


async def get_cluster_activity_ids(
    session: AsyncSession,
    activity_id: int,
    *,
    statuses: Optional[Sequence[ActivityStatus]] = None,
) -> tuple[int, list[int]]:
    """Return `(host_id, [host_id, *child_ids])` ordered Host first then children by ID ASC."""
    row = (
        await session.exec(
            select(Activity.id, Activity.parent_activity_id).where(Activity.id == activity_id)
        )
    ).first()
    if row is None:
        raise NotFoundError(f"Activity with id {activity_id} not found")
    host_id = int(row[1] or row[0])

    stmt = select(Activity.id, Activity.parent_activity_id).where(
        or_(Activity.id == host_id, Activity.parent_activity_id == host_id)
    )
    if statuses is not None:
        stmt = stmt.where(Activity.status.in_(list(statuses)))
    rows = list((await session.exec(stmt.order_by(Activity.id.asc()))).all())

    host_present = [int(r[0]) for r in rows if r[1] is None]
    child_ids = [int(r[0]) for r in rows if r[1] is not None]
    return host_id, [*host_present, *child_ids]


async def get_cluster_members(
    session: AsyncSession,
    activity_id: int,
    *,
    statuses: Optional[Sequence[ActivityStatus]] = None,
    with_org: bool = False,
) -> tuple[int, list[Activity]]:
    """Return `(host_id, [host, *children])` ordered Host first then children by ID ASC."""
    row = (
        await session.exec(
            select(Activity.id, Activity.parent_activity_id).where(Activity.id == activity_id)
        )
    ).first()
    if row is None:
        raise NotFoundError(f"Activity with id {activity_id} not found")
    host_id = int(row[1] or row[0])

    stmt = select(Activity).where(
        or_(Activity.id == host_id, Activity.parent_activity_id == host_id)
    )
    if with_org:
        stmt = stmt.options(selectinload(Activity.organization))  # type: ignore[arg-type]
    if statuses is not None:
        stmt = stmt.where(Activity.status.in_(list(statuses)))
    members = list((await session.exec(stmt.order_by(Activity.id.asc()))).all())

    hosts = [m for m in members if m.parent_activity_id is None]
    children = [m for m in members if m.parent_activity_id is not None]
    return host_id, [*hosts, *children]


async def get_eligible_sessions(
    session: AsyncSession,
    activity_id: int,
    *,
    include_cancelled: bool = False,
    with_windows: bool = False,
    with_role_links: bool = False,
) -> list[ActivitySession]:
    """Return Host sessions eligible for `activity_id`, ordered by `session_number ASC, id ASC`."""
    row = (
        await session.exec(
            select(Activity.id, Activity.parent_activity_id).where(Activity.id == activity_id)
        )
    ).first()
    if row is None:
        return []
    host_id = int(row[1] or row[0])

    role_exists = (
        select(ActivitySessionRole.session_id)
        .where(
            ActivitySessionRole.session_id == ActivitySession.id,
            ActivitySessionRole.activity_id == activity_id,
        )
        .exists()
    )
    stmt = select(ActivitySession).where(
        ActivitySession.activity_id == host_id,
        or_(ActivitySession.applies_to_all_roles == True, role_exists),  # noqa: E712
    )
    if not include_cancelled:
        stmt = stmt.where(ActivitySession.status != SessionStatus.CANCELLED)
    if with_windows:
        stmt = stmt.options(selectinload(ActivitySession.attendance_windows))  # type: ignore[arg-type]
    if with_role_links:
        stmt = stmt.options(selectinload(ActivitySession.role_links))  # type: ignore[arg-type]
    stmt = stmt.order_by(ActivitySession.session_number.asc(), ActivitySession.id.asc())  # type: ignore[union-attr]
    return list((await session.exec(stmt)).all())


async def get_eligible_sessions_batch(
    session: AsyncSession,
    activity_ids: Sequence[int],
    *,
    include_cancelled: bool = False,
    with_windows: bool = False,
) -> dict[int, list[ActivitySession]]:
    """Batch-load eligible Host sessions for multiple activities with zero N+1 queries."""
    unique_ids = list(dict.fromkeys(int(aid) for aid in activity_ids))
    result_map: dict[int, list[ActivitySession]] = {aid: [] for aid in unique_ids}
    if not unique_ids:
        return result_map

    act_rows = (
        await session.exec(
            select(Activity.id, Activity.parent_activity_id).where(Activity.id.in_(unique_ids))
        )
    ).all()
    host_by_aid: dict[int, int] = {int(aid): int(pid or aid) for aid, pid in act_rows}
    unique_hosts = list(dict.fromkeys(host_by_aid.values()))
    if not unique_hosts:
        return result_map

    sess_stmt = (
        select(ActivitySession)
        .options(selectinload(ActivitySession.role_links))  # type: ignore[arg-type]
        .where(ActivitySession.activity_id.in_(unique_hosts))
    )
    if not include_cancelled:
        sess_stmt = sess_stmt.where(ActivitySession.status != SessionStatus.CANCELLED)
    if with_windows:
        sess_stmt = sess_stmt.options(selectinload(ActivitySession.attendance_windows))  # type: ignore[arg-type]
    sess_stmt = sess_stmt.order_by(ActivitySession.session_number.asc(), ActivitySession.id.asc())  # type: ignore[union-attr]

    all_sessions = list((await session.exec(sess_stmt)).all())
    sessions_by_host: dict[int, list[ActivitySession]] = {}
    role_ids_by_session: dict[int, set[int]] = {}
    for s in all_sessions:
        sessions_by_host.setdefault(s.activity_id, []).append(s)
        if s.id is not None:
            role_ids_by_session[s.id] = {rl.activity_id for rl in s.role_links}

    for aid in unique_ids:
        hid = host_by_aid.get(aid)
        if hid is None:
            continue
        eligible: list[ActivitySession] = []
        for s in sessions_by_host.get(hid, []):
            if s.applies_to_all_roles or (s.id is not None and aid in role_ids_by_session.get(s.id, set())):
                eligible.append(s)
        result_map[aid] = eligible

    return result_map


async def get_session_eligible_activity_ids(
    session: AsyncSession,
    activity_session: ActivitySession,
    *,
    statuses: Optional[Sequence[ActivityStatus]] = None,
) -> list[int]:
    """Return cluster activity IDs eligible for a Host session (Host first, children ASC)."""
    _, member_ids = await get_cluster_activity_ids(
        session, activity_session.activity_id, statuses=statuses
    )
    if activity_session.applies_to_all_roles:
        return member_ids
    if activity_session.id is None:
        return []
    allowed_rows = (
        await session.exec(
            select(ActivitySessionRole.activity_id).where(
                ActivitySessionRole.session_id == activity_session.id
            )
        )
    ).all()
    allowed_set = {int(aid) for aid in allowed_rows}
    return [aid for aid in member_ids if aid in allowed_set]


async def get_session_eligible_activity_ids_batch(
    session: AsyncSession,
    sessions: Sequence[ActivitySession],
    *,
    statuses: Optional[Sequence[ActivityStatus]] = None,
) -> dict[int, list[int]]:
    """Batch-compute `eligible_activity_ids` for each Host session in `sessions`."""
    out: dict[int, list[int]] = {}
    if not sessions:
        return out

    host_ids = list(dict.fromkeys(s.activity_id for s in sessions))
    mem_stmt = select(Activity.id, Activity.parent_activity_id).where(
        or_(Activity.id.in_(host_ids), Activity.parent_activity_id.in_(host_ids))
    )
    if statuses is not None:
        mem_stmt = mem_stmt.where(Activity.status.in_(list(statuses)))
    mem_rows = list((await session.exec(mem_stmt.order_by(Activity.id.asc()))).all())

    members_by_host: dict[int, list[int]] = {hid: [] for hid in host_ids}
    # Host first
    for aid, pid in mem_rows:
        if pid is None and aid in members_by_host:
            members_by_host[int(aid)].append(int(aid))
    # Then children ASC
    for aid, pid in mem_rows:
        if pid is not None and pid in members_by_host:
            members_by_host[int(pid)].append(int(aid))

    restricted_sids = [
        int(s.id) for s in sessions if s.id is not None and not s.applies_to_all_roles
    ]
    explicit_by_sid: dict[int, set[int]] = {}
    if restricted_sids:
        asr_rows = (
            await session.exec(
                select(ActivitySessionRole.session_id, ActivitySessionRole.activity_id).where(
                    ActivitySessionRole.session_id.in_(restricted_sids)
                )
            )
        ).all()
        for sid, aid in asr_rows:
            explicit_by_sid.setdefault(int(sid), set()).add(int(aid))

    for s in sessions:
        if s.id is None:
            continue
        cluster_members = members_by_host.get(s.activity_id, [])
        if s.applies_to_all_roles:
            out[s.id] = list(cluster_members)
        else:
            allowed = explicit_by_sid.get(s.id, set())
            out[s.id] = [aid for aid in cluster_members if aid in allowed]
    return out


# =============================================================================
# Deadlock-Free & TOCTOU-Free Locking Helpers (§6.2)
# =============================================================================


async def ensure_cluster_teams_current(
    session: AsyncSession,
    activity_id: int,
    *,
    clock=None,
) -> None:
    """Reconcile any TEAM-mode members in the cluster BEFORE taking write locks.

    Never call after acquiring `FOR UPDATE` on the Host activity, because
    `ensure_team_registration_current` opens an independent session.
    """
    from app.services.team_registration_service import ensure_team_registration_current

    with session.no_autoflush:
        row = (
            await session.exec(
                select(Activity.id, Activity.parent_activity_id).where(Activity.id == activity_id)
            )
        ).first()
        if row is None:
            return
        host_id = int(row[1] or row[0])
        team_ids = list(
            (
                await session.exec(
                    select(Activity.id)
                    .where(
                        or_(Activity.id == host_id, Activity.parent_activity_id == host_id),
                        Activity.registration_mode == RegistrationMode.TEAM,
                    )
                    .order_by(Activity.id.asc())
                )
            ).all()
        )
    for tid in team_ids:
        await ensure_team_registration_current(session, int(tid), clock=clock)


async def lock_cluster_activity(
    session: AsyncSession,
    target_activity_id: int,
    *,
    lock_all_children: bool = False,
) -> tuple[Activity, Activity, list[Activity]]:
    """Lock the Host root row first with TOCTOU re-verification, then target/children.

    Returns `(host, target, children)` where `children` is populated (ordered by id ASC)
    when `lock_all_children=True`, else `[]`.
    """
    for _ in range(5):
        row = (
            await session.exec(
                select(Activity.id, Activity.parent_activity_id).where(
                    Activity.id == target_activity_id
                )
            )
        ).first()
        if row is None:
            raise NotFoundError(f"Activity with id {target_activity_id} not found")
        candidate_host_id = int(row[1] or row[0])

        host = (
            await session.exec(
                select(Activity)
                .where(Activity.id == candidate_host_id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        ).first()
        if host is None:
            raise NotFoundError(f"Activity with id {target_activity_id} not found")

        if host.parent_activity_id is not None:
            # Rare race: candidate_host_id was retroactively linked into another Host.
            if not session.in_nested_transaction() and not (
                session.new or session.dirty or session.deleted
            ):
                await session.rollback()
            continue

        if target_activity_id == candidate_host_id:
            target = host
        else:
            target = (
                await session.exec(
                    select(Activity)
                    .where(Activity.id == target_activity_id)
                    .with_for_update()
                    .execution_options(populate_existing=True)
                )
            ).first()
            if target is None:
                raise NotFoundError(f"Activity with id {target_activity_id} not found")

        actual_host_id = int(target.parent_activity_id or target.id)  # type: ignore[arg-type]
        if actual_host_id != candidate_host_id:
            if not session.in_nested_transaction() and not (
                session.new or session.dirty or session.deleted
            ):
                await session.rollback()
            continue

        children: list[Activity] = []
        if lock_all_children:
            children = list(
                (
                    await session.exec(
                        select(Activity)
                        .where(Activity.parent_activity_id == host.id)
                        .order_by(Activity.id.asc())
                        .with_for_update()
                        .execution_options(populate_existing=True)
                    )
                ).all()
            )
        return host, target, children

    raise ConflictError(
        "Activity cluster state changed concurrently. Please retry.",
        details={"error_code": "CLUSTER_CONCURRENT_MODIFICATION", "code": "CLUSTER_CONCURRENT_MODIFICATION"},
    )


async def lock_cluster_activities_root_first(
    session: AsyncSession,
    activity_ids: Sequence[int],
    *,
    org_id: Optional[int] = None,
    allow_rollback: bool = False,
) -> dict[int, Activity]:
    """Lock multiple activities in canonical deadlock-free order: Host roots ASC, then targets ASC.

    Matches `lock_cluster_activity` (Host before child) and `lock_for_retroactive_link`
    (roots in ascending ID order) even when a retroactively linked child has an ID smaller
    than its Host. Returns a dict mapping each found (and org-matching, if `org_id` given)
    requested `activity_id` to its locked `Activity` row.

    When `allow_rollback=False` (default, safe after prior Core SQL writes like receipt claims),
    a concurrent parent-change race raises `ConflictError` instead of rolling back the caller's TX.
    """
    requested = sorted({int(aid) for aid in activity_ids if aid is not None})
    if not requested:
        return {}

    max_attempts = 5 if allow_rollback else 1
    for _ in range(max_attempts):
        peek_rows = list(
            (
                await session.exec(
                    select(Activity.id, Activity.parent_activity_id).where(
                        Activity.id.in_(requested)
                    )
                )
            ).all()
        )
        if not peek_rows:
            return {}

        candidate_root_by_req = {
            int(row[0]): int(row[1] or row[0]) for row in peek_rows
        }
        root_ids = sorted(set(candidate_root_by_req.values()))
        non_root_targets = sorted(
            aid for aid in candidate_root_by_req if aid not in root_ids
        )

        locked_by_id: dict[int, Activity] = {}
        needs_retry = False

        # 1. Lock all candidate Host roots in ascending ID order.
        for rid in root_ids:
            root_act = (
                await session.exec(
                    select(Activity)
                    .where(Activity.id == rid)
                    .with_for_update()
                    .execution_options(populate_existing=True)
                )
            ).first()
            if root_act is None:
                continue
            if root_act.parent_activity_id is not None:
                needs_retry = True
                break
            locked_by_id[rid] = root_act

        if not needs_retry:
            # 2. Lock all requested non-root child targets in ascending ID order.
            for tid in non_root_targets:
                target_act = (
                    await session.exec(
                        select(Activity)
                        .where(Activity.id == tid)
                        .with_for_update()
                        .execution_options(populate_existing=True)
                    )
                ).first()
                if target_act is None:
                    continue
                actual_root = int(target_act.parent_activity_id or target_act.id)  # type: ignore[arg-type]
                if actual_root != candidate_root_by_req[tid]:
                    needs_retry = True
                    break
                locked_by_id[tid] = target_act

        if needs_retry:
            if (
                allow_rollback
                and not session.in_nested_transaction()
                and not (session.new or session.dirty or session.deleted)
            ):
                await session.rollback()
                continue
            raise ConflictError(
                "Activity cluster state changed concurrently. Please retry.",
                details={
                    "error_code": "CLUSTER_CONCURRENT_MODIFICATION",
                    "code": "CLUSTER_CONCURRENT_MODIFICATION",
                },
            )

        result: dict[int, Activity] = {}
        for aid in requested:
            act = locked_by_id.get(aid)
            if act is None:
                continue
            if org_id is not None and act.org_id != org_id:
                continue
            result[aid] = act
        return result

    raise ConflictError(
        "Activity cluster state changed concurrently. Please retry.",
        details={"error_code": "CLUSTER_CONCURRENT_MODIFICATION", "code": "CLUSTER_CONCURRENT_MODIFICATION"},
    )


async def lock_for_retroactive_link(
    session: AsyncSession,
    host_id: int,
    child_id: int,
) -> tuple[Activity, Activity, list[Activity]]:
    """Lock candidate activities in canonical root-first order (Host roots ASC -> targets ASC), then Host's children."""
    if host_id == child_id:
        raise ValidationError("Cannot link an activity to itself.")

    locked = await lock_cluster_activities_root_first(
        session, [host_id, child_id], allow_rollback=True
    )
    host = locked.get(host_id)
    if host is None:
        raise NotFoundError(f"Activity with id {host_id} not found")
    child = locked.get(child_id)
    if child is None:
        raise NotFoundError(f"Activity with id {child_id} not found")

    if host.parent_activity_id is not None:
        raise ValidationError("Cannot link roles under a child role activity; link under the Host.")
    if child.parent_activity_id is not None:
        raise ValidationError("Target activity is already linked as a child role.")

    child_has_children = (
        await session.exec(
            select(Activity.id).where(Activity.parent_activity_id == child.id).limit(1)
        )
    ).first()
    if child_has_children is not None:
        raise ValidationError(
            "An activity that already has linked child roles cannot be linked as a child."
        )

    existing_children = list(
        (
            await session.exec(
                select(Activity)
                .where(Activity.parent_activity_id == host.id)
                .order_by(Activity.id.asc())
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        ).all()
    )
    return host, child, existing_children


# =============================================================================
# Single-Role Exclusivity & Cancellation Checks (§6.1)
# =============================================================================


async def find_other_active_role(
    session: AsyncSession,
    target_activity_id: int,
    student_id: int,
    *,
    redis_client: Optional[redis.Redis] = None,
) -> Optional[OtherActiveRoleInfo]:
    """Return the sibling role where `student_id` holds an active participation, or None."""
    _, members = await get_cluster_members(session, target_activity_id)
    siblings = [m for m in members if m.id != target_activity_id]
    if not siblings:
        return None

    sibling_ids = [int(s.id) for s in siblings if s.id is not None]
    sibling_by_id = {int(s.id): s for s in siblings if s.id is not None}

    # 1. Active registrations (REGISTERED, PENDING_APPROVAL, PENDING_PRIORITY)
    reg = (
        await session.exec(
            select(ActivityRegistration)
            .where(
                ActivityRegistration.activity_id.in_(sibling_ids),
                ActivityRegistration.student_id == student_id,
                ActivityRegistration.status.in_(ACTIVE_REGISTRATION_STATUSES),
            )
            .order_by(ActivityRegistration.activity_id.asc())
            .limit(1)
        )
    ).first()
    if reg is not None:
        sib = sibling_by_id[reg.activity_id]
        state_map = {
            RegistrationStatus.REGISTERED: UserRegistrationState.REGISTERED,
            RegistrationStatus.PENDING_APPROVAL: UserRegistrationState.PENDING_APPROVAL,
            RegistrationStatus.PENDING_PRIORITY: UserRegistrationState.PENDING_PRIORITY,
        }
        return OtherActiveRoleInfo(
            activity_id=reg.activity_id,
            role_label=sib.role_label or "Participant",
            user_state=state_map[reg.status],
        )

    # 2. Active waitlist entries (WAITING)
    wl = (
        await session.exec(
            select(RegistrationWaitlist)
            .where(
                RegistrationWaitlist.activity_id.in_(sibling_ids),
                RegistrationWaitlist.student_id == student_id,
                RegistrationWaitlist.status == WaitlistStatus.WAITING,
            )
            .order_by(RegistrationWaitlist.activity_id.asc())
            .limit(1)
        )
    ).first()
    if wl is not None:
        sib = sibling_by_id[wl.activity_id]
        return OtherActiveRoleInfo(
            activity_id=wl.activity_id,
            role_label=sib.role_label or "Participant",
            user_state=UserRegistrationState.WAITLISTED,
        )

    # 3. Active team memberships (left_at IS NULL and team in CONFIRMED/GRACE/WAITLISTED)
    team_row = (
        await session.exec(
            select(ActivityTeamMembership.activity_id, ActivityTeam.status)
            .join(ActivityTeam, ActivityTeam.id == ActivityTeamMembership.team_id)
            .where(
                ActivityTeamMembership.activity_id.in_(sibling_ids),
                ActivityTeamMembership.student_id == student_id,
                ActivityTeamMembership.left_at.is_(None),
                ActivityTeam.status.in_(ACTIVE_TEAM_STATUSES),
            )
            .order_by(ActivityTeamMembership.activity_id.asc())
            .limit(1)
        )
    ).first()
    if team_row is not None:
        aid, t_status = int(team_row[0]), team_row[1]
        sib = sibling_by_id[aid]
        return OtherActiveRoleInfo(
            activity_id=aid,
            role_label=sib.role_label or "Participant",
            user_state=(
                UserRegistrationState.WAITLISTED
                if t_status == "WAITLISTED"
                else UserRegistrationState.REGISTERED
            ),
        )

    # 4. Optional in-flight Redis receipts (e.g. burst registration not yet persisted by worker)
    if redis_client is not None:
        for sid in sibling_ids:
            raw = await redis_client.hget(f"activity:{sid}:participants", str(student_id))
            if not raw:
                continue
            try:
                receipt = json.loads(raw)
            except (ValueError, TypeError):
                continue
            r_status = receipt.get("status")
            if r_status in REDIS_ACTIVE_RECEIPT_STATUSES:
                sib = sibling_by_id[sid]
                u_state = (
                    UserRegistrationState.WAITLISTED
                    if r_status == "WAITLIST"
                    else UserRegistrationState.PENDING_PRIORITY
                    if r_status == "PENDING_PRIORITY"
                    else UserRegistrationState.REGISTERED
                )
                return OtherActiveRoleInfo(
                    activity_id=sid,
                    role_label=sib.role_label or "Participant",
                    user_state=u_state,
                )

    return None


async def has_manual_organizer_cancellation_in_siblings(
    session: AsyncSession,
    target_activity_id: int,
    student_id: int,
) -> bool:
    """Return True if an organizer manually cancelled `student_id` in this clustered event.

    Returns False for standalone activities (preserving legacy standalone behavior) and checks
    all cluster roles (this role and its siblings) for multi-role events.
    """
    _, member_ids = await get_cluster_activity_ids(session, target_activity_id)
    if len(member_ids) <= 1:
        return False

    cancelled_id = (
        await session.exec(
            select(ActivityRegistration.id)
            .where(
                ActivityRegistration.activity_id.in_(member_ids),
                ActivityRegistration.student_id == student_id,
                ActivityRegistration.status == RegistrationStatus.CANCELLED,
                ActivityRegistration.cancelled_by.is_not(None),
                or_(
                    ActivityRegistration.cancellation_reason.is_(None),
                    ActivityRegistration.cancellation_reason != "LEADER_REMOVAL",
                ),
            )
            .limit(1)
        )
    ).first()
    return cancelled_id is not None


async def assert_student_can_join_role(
    session: AsyncSession,
    target_activity_id: int,
    student_id: int,
    *,
    redis_client: Optional[redis.Redis] = None,
) -> None:
    """Enforce single-role exclusivity and manual-cancellation block for `student_id`."""
    other = await find_other_active_role(
        session, target_activity_id, student_id, redis_client=redis_client
    )
    if other is not None:
        raise ConflictError(
            f"You are already registered as '{other.role_label}' for this event.",
            details={
                "error_code": "ALREADY_IN_OTHER_ROLE",
                "code": "ALREADY_IN_OTHER_ROLE",
                "active_activity_id": other.activity_id,
                "active_role_label": other.role_label,
            },
        )
    if await has_manual_organizer_cancellation_in_siblings(
        session, target_activity_id, student_id
    ):
        raise AuthorizationError(
            "Your registration for this event was cancelled by an organizer.",
            details={
                "error_code": "CANCELLED_FROM_EVENT",
                "code": "CANCELLED_FROM_EVENT",
            },
        )


# =============================================================================
# Redis Cluster Cache Synchronization (§6.3)
# =============================================================================


async def compute_member_redis_cluster_fields(
    session: AsyncSession,
    activity: Activity,
) -> tuple[Optional[int], list[int], dict[str, str]]:
    """Compute `(host_id, live_member_ids, config_fields)` for Redis sync/warming."""
    assert activity.id is not None
    host_id, members = await get_cluster_members(session, activity.id)
    live_members = [m for m in members if m.status in LIVE_CLUSTER_STATUSES]
    live_ids = [int(m.id) for m in live_members if m.id is not None]

    is_multi_live = len(live_members) >= 2 and any(m.id == activity.id for m in live_members)
    has_db_siblings = False
    if is_multi_live:
        for other in live_members:
            if other.id == activity.id:
                continue
            if (
                other.registration_mode == RegistrationMode.TEAM
                or other.entry_mode == ActivityEntryMode.WALK_IN
                or other.requires_approval
            ):
                has_db_siblings = True
                break

    fields = {
        "cluster_host_id": str(host_id) if is_multi_live else "",
        "has_db_siblings": "1" if has_db_siblings else "0",
        "role_label": activity.role_label or "",
    }
    return host_id, live_ids, fields


async def clear_cancelled_activity_redis(
    redis_client: Optional[redis.Redis],
    activity_ids: Sequence[int],
) -> None:
    """Remove stale Redis registration receipts, counts, ticket sequences, and caches for cancelled activities."""
    if redis_client is None:
        return
    for aid in activity_ids:
        await redis_client.delete(
            f"activity:{aid}:participants",
            f"activity:{aid}:count",
            f"activity:{aid}:ticket_seq",
            f"activity:{aid}:details",
            f"activity:{aid}:warmed",
            f"activity:{aid}:config",
        )


async def sync_cluster_redis_caches(
    session: AsyncSession,
    redis_client: Optional[redis.Redis],
    host_id: int,
    *,
    extra_invalidated_ids: Sequence[int] = (),
) -> None:
    """Refresh `cluster:{host_id}:members`, member configs, and invalidate details/warmed keys."""
    if redis_client is None:
        return

    try:
        resolved_host_id, members = await get_cluster_members(session, host_id)
    except NotFoundError:
        return

    live_members = [m for m in members if m.status in LIVE_CLUSTER_STATUSES]
    cluster_key = f"cluster:{resolved_host_id}:members"
    await redis_client.delete(cluster_key)
    if len(live_members) >= 2:
        await redis_client.sadd(cluster_key, *[str(m.id) for m in live_members if m.id is not None])

    live_id_set = {m.id for m in live_members}
    for member in members:
        if member.id is None:
            continue
        await redis_client.delete(
            f"activity:{member.id}:details",
            f"activity:{member.id}:warmed",
        )
        config_key = f"activity:{member.id}:config"
        if member.status not in LIVE_CLUSTER_STATUSES:
            await redis_client.delete(config_key)
            if member.status == ActivityStatus.CANCELLED:
                await redis_client.delete(
                    f"activity:{member.id}:participants",
                    f"activity:{member.id}:count",
                    f"activity:{member.id}:ticket_seq",
                )
            continue

        if await redis_client.exists(config_key):
            is_multi_live = len(live_members) >= 2 and member.id in live_id_set
            has_db_siblings = is_multi_live and any(
                other.id != member.id
                and (
                    other.registration_mode == RegistrationMode.TEAM
                    or other.entry_mode == ActivityEntryMode.WALK_IN
                    or other.requires_approval
                )
                for other in live_members
            )
            entry_val = (
                member.entry_mode.value
                if hasattr(member.entry_mode, "value")
                else str(member.entry_mode)
            )
            await redis_client.hset(
                config_key,
                mapping={
                    "cluster_host_id": str(resolved_host_id) if is_multi_live else "",
                    "has_db_siblings": "1" if has_db_siblings else "0",
                    "role_label": member.role_label or "",
                    "entry_mode": entry_val,
                    "registration_mode": str(member.registration_mode),
                },
            )

    for extra_id in extra_invalidated_ids:
        await redis_client.delete(
            f"activity:{extra_id}:details",
            f"activity:{extra_id}:warmed",
        )
        extra_config = f"activity:{extra_id}:config"
        if await redis_client.exists(extra_config):
            await redis_client.hset(
                extra_config,
                mapping={
                    "cluster_host_id": "",
                    "has_db_siblings": "0",
                },
            )


# =============================================================================
# Scheduler & Team Job Sync Helpers (§5.4)
# =============================================================================


def cancel_activity_jobs(activity_id: int) -> None:
    """Cancel all APScheduler jobs associated with `activity_id`."""
    from app.core.scheduler import scheduler
    from app.services.scheduler_service import (
        cancel_attendance_reminder,
        cancel_priority_finalization,
        cancel_waitlist_expiration,
        get_block_consumption_job_id,
    )

    cancel_attendance_reminder(activity_id)
    cancel_waitlist_expiration(activity_id)
    cancel_priority_finalization(activity_id)

    for job_id in (
        get_block_consumption_job_id(activity_id),
        f"team_boundary_{activity_id}",
        f"team_retry_{activity_id}",
    ):
        if scheduler.get_job(job_id):
            scheduler.remove_job(job_id)


async def reschedule_activity_jobs(activity: Activity) -> None:
    """Reschedule all time-dependent APScheduler & team jobs for a live activity."""
    assert activity.id is not None
    if activity.status not in LIVE_CLUSTER_STATUSES:
        cancel_activity_jobs(activity.id)
        return

    from app.services import activity_service as _activity_service
    from app.services.scheduler_service import (
        cancel_attendance_reminder,
        cancel_priority_finalization,
        cancel_waitlist_expiration,
    )

    if activity.entry_mode == ActivityEntryMode.WALK_IN:
        cancel_attendance_reminder(activity.id)
        cancel_waitlist_expiration(activity.id)
        cancel_priority_finalization(activity.id)
        return

    if activity.start_date:
        _activity_service.schedule_attendance_reminder(activity.id, activity.start_date)
    else:
        cancel_attendance_reminder(activity.id)

    if activity.registration_close:
        _activity_service.schedule_block_consumption(activity.id, activity.registration_close)

    if activity.registration_mode == RegistrationMode.TEAM:
        from app.services.team_scheduler import schedule_team_activity

        try:
            await schedule_team_activity(activity.id)
        except Exception:
            logger.exception(
                "Team scheduling failed for activity=%s; sweep will recover", activity.id
            )
        return

    if activity.start_date:
        _activity_service.schedule_waitlist_expiration(activity.id, activity.start_date)
    else:
        cancel_waitlist_expiration(activity.id)

    if (
        activity.is_priority_activity
        and activity.registration_close is not None
        and activity.priority_finalized_at is None
    ):
        _activity_service.schedule_priority_finalization(activity.id, activity.registration_close)
    else:
        cancel_priority_finalization(activity.id)


async def reschedule_cluster_member_jobs(
    session: AsyncSession,
    host_id: int,
    *,
    member_ids: Optional[Sequence[int]] = None,
) -> None:
    """Reschedule jobs for every live member in the cluster (or specified subset)."""
    _, members = await get_cluster_members(session, host_id)
    target_set = set(member_ids) if member_ids is not None else None
    for member in members:
        if member.id is None:
            continue
        if target_set is not None and member.id not in target_set:
            continue
        await reschedule_activity_jobs(member)


# =============================================================================
# Date Sync & Team Deadline Propagation (§5.4)
# =============================================================================


async def sync_activity_dates_from_eligible_sessions(
    session: AsyncSession,
    activity: Activity,
    *,
    allow_team_boundary_shift: bool = False,
    now_override: Optional[datetime] = None,
) -> bool:
    """Recompute `(start_date, end_date)` for `activity` from its eligible Host sessions.

    Returns True iff `start_date` or `end_date` changed.
    """
    from app.services.activity_service import ActivityService

    assert activity.id is not None
    eligible = await get_eligible_sessions(session, activity.id, include_cancelled=False)
    min_start = min((s.start_time for s in eligible), default=None)
    max_end = max((s.end_time for s in eligible), default=None)

    old_start = ensure_timezone_aware(activity.start_date)
    old_end = ensure_timezone_aware(activity.end_date)
    new_start = ensure_timezone_aware(min_start)
    new_end = ensure_timezone_aware(max_end)

    if activity.registration_mode == RegistrationMode.TEAM and activity.status in LIVE_CLUSTER_STATUSES:
        decision = now_override or ensure_timezone_aware(
            (await session.exec(select(func.clock_timestamp()))).one()
        )
        assert decision is not None
        if new_start is None:
            raise ValidationError("A published team activity must retain at least one eligible session.")
        if not allow_team_boundary_shift:
            if new_start != old_start and (
                activity.team_boundary_resolved_at
                or (old_start is not None and decision >= withdrawal_deadline(old_start))
            ):
                raise ValidationError(
                    "The team cutoff is effective; use an audited schedule correction.",
                    details={"code": "MEMBERSHIP_LOCKED"},
                )
            if new_start != old_start and withdrawal_deadline(new_start) <= decision:
                raise ValidationError(
                    "A schedule change cannot move the membership deadline into the past."
                )
        ActivityService.validate_team_settings(
            activity, first_session_start=new_start, publishing=True
        )
        new_deadline = withdrawal_deadline(new_start)
        assert new_deadline is not None
        grace_teams = list(
            (
                await session.exec(
                    select(ActivityTeam).where(
                        ActivityTeam.activity_id == activity.id,
                        ActivityTeam.status == "GRACE",
                    )
                )
            ).all()
        )
        for team in grace_teams:
            if team.grace_started_at is not None and new_deadline > ensure_timezone_aware(
                team.grace_started_at
            ):
                team.grace_expires_at = min(
                    ensure_timezone_aware(team.grace_expires_at), new_deadline  # type: ignore[arg-type]
                )
                session.add(team)

    changed = (old_start != new_start) or (old_end != new_end)
    activity.start_date = min_start
    activity.end_date = max_end
    session.add(activity)
    return changed


async def sync_cluster_dates_in_tx(
    session: AsyncSession,
    host_id: int,
    *,
    allow_team_boundary_shift: bool = False,
    now_override: Optional[datetime] = None,
) -> list[Activity]:
    """Recompute derived dates for Host and all children in the cluster.

    Returns the list of members whose dates changed or are live.
    """
    _, members = await get_cluster_members(session, host_id)
    affected: list[Activity] = []
    for member in members:
        changed = await sync_activity_dates_from_eligible_sessions(
            session,
            member,
            allow_team_boundary_shift=allow_team_boundary_shift,
            now_override=now_override,
        )
        if changed or member.status in LIVE_CLUSTER_STATUSES:
            affected.append(member)
    return affected


async def validate_host_session_change_for_cluster(
    session: AsyncSession,
    host: Activity,
    children: Sequence[Activity],
    *,
    deleting_session_id: Optional[int] = None,
) -> None:
    """Ensure deleting a Host session neither removes attendance history nor strands a live child."""
    if deleting_session_id is None:
        return

    # Check if any AttendanceCheck (valid or invalid) exists on this session
    has_check = (
        await session.exec(
            select(AttendanceCheck.id)
            .join(AttendanceWindow, AttendanceWindow.id == AttendanceCheck.window_id)
            .where(AttendanceWindow.session_id == deleting_session_id)
            .limit(1)
        )
    ).first()
    if has_check is not None:
        raise ValidationError(
            "Cannot delete a session that already has attendance check records."
        )

    for child in children:
        if child.id is None or child.status not in LIVE_CLUSTER_STATUSES:
            continue
        eligible = await get_eligible_sessions(session, child.id, include_cancelled=False)
        remaining = [s for s in eligible if s.id != deleting_session_id]
        if not remaining:
            raise ValidationError(
                f"Cannot delete session {deleting_session_id}: it is the sole eligible session "
                f"for published/active role '{child.role_label}'."
            )


# =============================================================================
# Host Status Cascades (§5.4)
# =============================================================================


async def cascade_host_status_in_tx(
    session: AsyncSession,
    host: Activity,
    children: Sequence[Activity],
    new_status: ActivityStatus,
    *,
    now: Optional[datetime] = None,
    actor=None,
    reason: Optional[str] = None,
) -> list[int]:
    """Cascade Host status transitions to non-terminal children inside caller's transaction.

    Returns IDs of children whose status changed.
    """
    now_utc = now or datetime.now(timezone.utc)
    changed_child_ids: list[int] = []

    if new_status == ActivityStatus.CANCELLED:
        for child in children:
            if child.id is None or child.status in (
                ActivityStatus.CANCELLED,
                ActivityStatus.COMPLETED,
                ActivityStatus.ARCHIVED,
            ):
                continue
            if child.registration_mode == RegistrationMode.TEAM:
                from app.services.team_registration_service import TeamRegistrationService

                teams = list(
                    (
                        await session.exec(
                            select(ActivityTeam)
                            .where(ActivityTeam.activity_id == child.id)
                            .order_by(ActivityTeam.id.asc())
                            .with_for_update()
                            .execution_options(populate_existing=True)
                        )
                    ).all()
                )
                svc = TeamRegistrationService(session, actor)
                svc.activity = child
                svc.now = now_utc
                svc.teams = teams
                for team in teams:
                    if team.status in ACTIVE_TEAM_STATUSES:
                        before = await svc._snapshot(team)
                        await svc._end(team, "CANCELLED", "ACTIVITY_CANCELLED", now_utc)
                        await svc._event(
                            team,
                            "ADMIN_ACTIVITY_CANCELLED" if actor and reason else "ACTIVITY_CANCELLED",
                            before,
                            reason=reason if (actor and reason) else None,
                            administrative=bool(actor and reason),
                            system=not (actor and reason),
                        )
            else:
                # Cancel active individual registrations (system cancel: cancelled_by=None)
                active_regs = list(
                    (
                        await session.exec(
                            select(ActivityRegistration).where(
                                ActivityRegistration.activity_id == child.id,
                                ActivityRegistration.status.in_(ACTIVE_REGISTRATION_STATUSES),
                            )
                        )
                    ).all()
                )
                for reg in active_regs:
                    reg.status = RegistrationStatus.CANCELLED
                    reg.cancelled_at = now_utc
                    reg.cancelled_by = None
                    reg.cancellation_reason = reason or "Host activity cancelled"
                    session.add(reg)

                active_wls = list(
                    (
                        await session.exec(
                            select(RegistrationWaitlist).where(
                                RegistrationWaitlist.activity_id == child.id,
                                RegistrationWaitlist.status == WaitlistStatus.WAITING,
                            )
                        )
                    ).all()
                )
                for wl in active_wls:
                    wl.status = WaitlistStatus.CANCELLED
                    session.add(wl)

            child.status = ActivityStatus.CANCELLED
            child.updated_at = now_utc
            session.add(child)
            changed_child_ids.append(child.id)
    elif new_status == ActivityStatus.ACTIVE:
        for child in children:
            if child.id is not None and child.status == ActivityStatus.PUBLISHED:
                child.status = ActivityStatus.ACTIVE
                child.updated_at = now_utc
                session.add(child)
                changed_child_ids.append(child.id)
    elif new_status == ActivityStatus.COMPLETED:
        for child in children:
            if child.id is not None and child.status in (
                ActivityStatus.PUBLISHED,
                ActivityStatus.ACTIVE,
            ):
                child.status = ActivityStatus.COMPLETED
                child.updated_at = now_utc
                session.add(child)
                changed_child_ids.append(child.id)
    elif new_status == ActivityStatus.ARCHIVED:
        for child in children:
            if child.id is not None and child.status not in (
                ActivityStatus.CANCELLED,
                ActivityStatus.ARCHIVED,
            ):
                child.status = ActivityStatus.ARCHIVED
                child.updated_at = now_utc
                session.add(child)
                changed_child_ids.append(child.id)

    await session.flush()
    return changed_child_ids


# =============================================================================
# Enrichment Helpers for Frozen Wire Contract (§10.1 & §10.3)
# =============================================================================


def build_parent_summary(host: Activity) -> ParentActivitySummary:
    assert host.id is not None
    return ParentActivitySummary(
        id=host.id,
        title=host.title,
        description=host.description,
        category=host.category,
        org_id=host.org_id,
        org_name=host.org_name,
        status=host.status,
    )


async def build_related_roles_map(
    session: AsyncSession,
    host_ids: Sequence[int],
    *,
    include_internal: bool = False,
) -> dict[int, list[RelatedRoleSummary]]:
    """Batch-build `RelatedRoleSummary[]` keyed by `host_id` (Host first, children ASC)."""
    unique_hosts = list(dict.fromkeys(int(hid) for hid in host_ids))
    result_map: dict[int, list[RelatedRoleSummary]] = {hid: [] for hid in unique_hosts}
    if not unique_hosts:
        return result_map

    mem_stmt = select(Activity).where(
        or_(Activity.id.in_(unique_hosts), Activity.parent_activity_id.in_(unique_hosts))
    )
    if not include_internal:
        mem_stmt = mem_stmt.where(Activity.status.in_(PUBLIC_CLUSTER_STATUSES))
    members = list((await session.exec(mem_stmt.order_by(Activity.id.asc()))).all())
    if not members:
        return result_map

    member_ids = [int(m.id) for m in members if m.id is not None]

    # Batch registered counts
    reg_rows = (
        await session.exec(
            select(ActivityRegistration.activity_id, func.count(ActivityRegistration.id))
            .where(
                ActivityRegistration.activity_id.in_(member_ids),
                ActivityRegistration.status == RegistrationStatus.REGISTERED,
            )
            .group_by(ActivityRegistration.activity_id)
        )
    ).all()
    reg_counts = {int(aid): int(cnt) for aid, cnt in reg_rows}

    # Batch confirmed team counts (CONFIRMED + GRACE)
    team_member_ids = [
        int(m.id) for m in members if m.id is not None and m.registration_mode == RegistrationMode.TEAM
    ]
    team_counts: dict[int, int] = {}
    if team_member_ids:
        team_rows = (
            await session.exec(
                select(ActivityTeam.activity_id, func.count(ActivityTeam.id))
                .where(
                    ActivityTeam.activity_id.in_(team_member_ids),
                    ActivityTeam.status.in_(CONFIRMED_TEAM_STATUSES),
                )
                .group_by(ActivityTeam.activity_id)
            )
        ).all()
        team_counts = {int(aid): int(cnt) for aid, cnt in team_rows}

    # Batch eligible sessions per member
    sessions_by_member = await get_eligible_sessions_batch(
        session, member_ids, include_cancelled=False, with_windows=False
    )

    by_host: dict[int, list[Activity]] = {hid: [] for hid in unique_hosts}
    # Host first
    for m in members:
        if m.parent_activity_id is None and m.id in by_host:
            by_host[int(m.id)].append(m)
    # Then children ASC
    for m in members:
        if m.parent_activity_id is not None and m.parent_activity_id in by_host:
            by_host[int(m.parent_activity_id)].append(m)

    for hid, cluster_members in by_host.items():
        summaries: list[RelatedRoleSummary] = []
        for m in cluster_members:
            assert m.id is not None
            elig_sids = [int(s.id) for s in sessions_by_member.get(m.id, []) if s.id is not None]
            summaries.append(
                RelatedRoleSummary(
                    id=m.id,
                    role_label=m.role_label or "Participant",
                    status=m.status,
                    entry_mode=m.entry_mode,
                    registration_mode=RegistrationMode(m.registration_mode),
                    max_participants=m.max_participants,
                    max_teams=m.max_teams,
                    current_participants=reg_counts.get(m.id, 0),
                    confirmed_team_count=team_counts.get(m.id, 0),
                    has_waitlist=m.has_waitlist,
                    requires_approval=m.requires_approval,
                    registration_open=m.registration_open,
                    registration_close=m.registration_close,
                    start_date=m.start_date,
                    end_date=m.end_date,
                    eligible_session_ids=elig_sids,
                )
            )
        result_map[hid] = summaries

    return result_map


async def enrich_activity_list_metadata(
    session: AsyncSession,
    activities: Sequence[Activity],
    *,
    internal_org_ids: Optional[set[int]] = None,
    all_internal: bool = False,
) -> dict[int, tuple[Optional[ParentActivitySummary], list[RelatedRoleSummary]]]:
    """Batch-build `(parent_summary, related_roles)` for a list of activities."""
    out: dict[int, tuple[Optional[ParentActivitySummary], list[RelatedRoleSummary]]] = {}
    if not activities:
        return out

    parent_ids_needed = list(
        dict.fromkeys(
            int(a.parent_activity_id)
            for a in activities
            if a.parent_activity_id is not None
        )
    )
    parent_by_id: dict[int, Activity] = {}
    if parent_ids_needed:
        parent_rows = (
            await session.exec(
                select(Activity)
                .options(selectinload(Activity.organization))  # type: ignore[arg-type]
                .where(Activity.id.in_(parent_ids_needed))
            )
        ).all()
        parent_by_id = {int(p.id): p for p in parent_rows if p.id is not None}

    public_host_ids: list[int] = []
    internal_host_ids: list[int] = []
    for a in activities:
        if a.id is None:
            continue
        hid = resolve_host_id(a)
        can_internal = all_internal or (
            internal_org_ids is not None and a.org_id in internal_org_ids
        )
        if can_internal:
            internal_host_ids.append(hid)
        else:
            public_host_ids.append(hid)

    public_roles_map = (
        await build_related_roles_map(session, public_host_ids, include_internal=False)
        if public_host_ids
        else {}
    )
    internal_roles_map = (
        await build_related_roles_map(session, internal_host_ids, include_internal=True)
        if internal_host_ids
        else {}
    )

    for a in activities:
        if a.id is None:
            continue
        hid = resolve_host_id(a)
        can_internal = all_internal or (
            internal_org_ids is not None and a.org_id in internal_org_ids
        )
        roles = (
            internal_roles_map.get(hid, [])
            if can_internal
            else public_roles_map.get(hid, [])
        )
        # Only expose related_roles[] when the activity actually belongs to a visible cluster
        if a.parent_activity_id is None and len(roles) <= 1:
            roles = []
        parent_summary = (
            build_parent_summary(parent_by_id[a.parent_activity_id])
            if a.parent_activity_id is not None and a.parent_activity_id in parent_by_id
            else None
        )
        out[a.id] = (parent_summary, roles)

    return out


async def build_activity_detail_response(
    session: AsyncSession,
    activity: Activity,
    *,
    include_internal: bool = False,
) -> ActivityDetailResponse:
    """Build a full `ActivityDetailResponse` with eligible Host sessions & cluster metadata."""
    assert activity.id is not None
    host_id = resolve_host_id(activity)
    eligible_sessions = await get_eligible_sessions(
        session, activity.id, include_cancelled=True, with_windows=False
    )
    statuses = None if include_internal else PUBLIC_CLUSTER_STATUSES
    elig_map = await get_session_eligible_activity_ids_batch(
        session, eligible_sessions, statuses=statuses
    )

    session_responses = [
        ActivitySessionResponse(
            id=int(s.id),
            activity_id=s.activity_id,
            session_number=s.session_number,
            session_date=s.session_date,
            location=s.location,
            start_time=s.start_time,
            end_time=s.end_time,
            status=s.status.value if hasattr(s.status, "value") else str(s.status),
            applies_to_all_roles=s.applies_to_all_roles,
            eligible_activity_ids=elig_map.get(int(s.id), []),
            created_at=s.created_at,
        )
        for s in eligible_sessions
        if s.id is not None
    ]

    parent_summary: Optional[ParentActivitySummary] = None
    if activity.parent_activity_id is not None:
        host = (
            await session.exec(
                select(Activity)
                .options(selectinload(Activity.organization))  # type: ignore[arg-type]
                .where(Activity.id == host_id)
            )
        ).first()
        if host is not None:
            parent_summary = build_parent_summary(host)

    roles_map = await build_related_roles_map(
        session, [host_id], include_internal=include_internal
    )
    roles = roles_map.get(host_id, [])
    if activity.parent_activity_id is None and len(roles) <= 1:
        roles = []

    cluster_session_responses: list[ActivitySessionResponse] = []
    if activity.parent_activity_id is not None or len(roles) > 1:
        all_host_sessions = list(
            (
                await session.exec(
                    select(ActivitySession)
                    .where(ActivitySession.activity_id == host_id)
                    .order_by(ActivitySession.session_number.asc(), ActivitySession.id.asc())
                )
            ).all()
        )
        all_elig_map = await get_session_eligible_activity_ids_batch(
            session, all_host_sessions, statuses=statuses
        )
        cluster_session_responses = [
            ActivitySessionResponse(
                id=int(s.id),
                activity_id=s.activity_id,
                session_number=s.session_number,
                session_date=s.session_date,
                location=s.location,
                start_time=s.start_time,
                end_time=s.end_time,
                status=s.status.value if hasattr(s.status, "value") else str(s.status),
                applies_to_all_roles=s.applies_to_all_roles,
                eligible_activity_ids=all_elig_map.get(int(s.id), []),
                created_at=s.created_at,
            )
            for s in all_host_sessions
            if s.id is not None
        ]

    from app.schemas.activity import ActivityResponse

    stamp_rules = sorted(
        list(activity.stamp_rules) if "stamp_rules" not in sa.inspect(activity).unloaded else [],
        key=lambda r: r.display_order,
    )
    base_data = ActivityResponse.model_validate(activity).model_dump(
        exclude={
            "priority_mode",
            "allocation_finalized",
            "is_priority_activity",
            "parent_summary",
            "related_roles",
        }
    )
    return ActivityDetailResponse(
        **base_data,
        parent_summary=parent_summary,
        related_roles=roles,
        sessions=session_responses,
        cluster_sessions=cluster_session_responses,
        stamp_rules=[StampRuleResponse.model_validate(r) for r in stamp_rules],
    )


# =============================================================================
# Role Lifecycle Operations (§5.1, §5.2, §5.3, §8.1)
# =============================================================================


async def _apply_eligible_session_ids(
    session: AsyncSession,
    *,
    host_id: int,
    child_id: int,
    prior_member_ids: Sequence[int],
    eligible_session_ids: Optional[Sequence[int]],
) -> None:
    """Configure `applies_to_all_roles` and `activity_session_roles` for a newly added child."""
    if eligible_session_ids is None:
        # Omitted `eligible_session_ids` means "all Host sessions": enroll the new child
        # in any Host sessions that were previously narrowed (`applies_to_all_roles=False`).
        restricted_sessions = list(
            (
                await session.exec(
                    select(ActivitySession)
                    .where(
                        ActivitySession.activity_id == host_id,
                        ActivitySession.applies_to_all_roles == False,  # noqa: E712
                    )
                    .order_by(ActivitySession.session_number.asc(), ActivitySession.id.asc())
                )
            ).all()
        )
        if restricted_sessions:
            await session.exec(
                pg_insert(ActivitySessionRole)
                .values(
                    [
                        {"session_id": int(s.id), "activity_id": child_id}
                        for s in restricted_sessions
                        if s.id is not None
                    ]
                )
                .on_conflict_do_nothing(index_elements=["session_id", "activity_id"])
            )
            await session.flush()
        return

    dedup_selected = list(dict.fromkeys(int(sid) for sid in eligible_session_ids))
    if not dedup_selected:
        raise ValidationError("eligible_session_ids must be non-empty when specified.")

    host_sessions = list(
        (
            await session.exec(
                select(ActivitySession)
                .where(ActivitySession.activity_id == host_id)
                .order_by(ActivitySession.session_number.asc(), ActivitySession.id.asc())
            )
        ).all()
    )
    host_session_ids = {int(s.id) for s in host_sessions if s.id is not None}
    invalid = [sid for sid in dedup_selected if sid not in host_session_ids]
    if invalid:
        raise ValidationError(
            f"Session ID(s) {invalid} do not belong to Host activity {host_id}."
        )

    selected_set = set(dedup_selected)
    for host_sess in host_sessions:
        assert host_sess.id is not None
        if host_sess.id in selected_set:
            if not host_sess.applies_to_all_roles:
                await session.exec(
                    pg_insert(ActivitySessionRole)
                    .values(session_id=host_sess.id, activity_id=child_id)
                    .on_conflict_do_nothing(index_elements=["session_id", "activity_id"])
                )
        else:
            if host_sess.applies_to_all_roles:
                # Materialize prior cluster members so they stay eligible when narrowing
                host_sess.applies_to_all_roles = False
                session.add(host_sess)
                await session.flush()
                if prior_member_ids:
                    await session.exec(
                        pg_insert(ActivitySessionRole)
                        .values(
                            [
                                {"session_id": host_sess.id, "activity_id": int(mid)}
                                for mid in prior_member_ids
                            ]
                        )
                        .on_conflict_do_nothing(index_elements=["session_id", "activity_id"])
                    )
    await session.flush()


async def create_role_in_tx(
    session: AsyncSession,
    *,
    host: Activity,
    existing_children: Sequence[Activity],
    created_by_user_id: str,
    role_label: str,
    title: Optional[str] = None,
    description: Optional[str] = None,
    entry_mode: ActivityEntryMode = ActivityEntryMode.REGISTERED,
    registration_mode: RegistrationMode | str = RegistrationMode.INDIVIDUAL,
    team_size_min: Optional[int] = None,
    team_size_max: Optional[int] = None,
    max_teams: Optional[int] = None,
    max_waitlisted_teams: Optional[int] = None,
    team_grace_seconds: Optional[int] = None,
    max_participants: Optional[int] = None,
    has_waitlist: bool = False,
    waitlist_max: Optional[int] = None,
    requires_approval: bool = False,
    questionnaire_schema: Optional[dict[str, Any]] = None,
    reviewer_emails: Optional[Sequence[str]] = None,
    registration_open: Optional[datetime] = None,
    registration_close: Optional[datetime] = None,
    priority_departments: Optional[Sequence[str]] = None,
    priority_academic_levels: Optional[Sequence[Any]] = None,
    required_platform_for_competition: Optional[Any] = None,
    eligible_session_ids: Optional[Sequence[int]] = None,
    host_role_label: Optional[str] = None,
    now_utc: Optional[datetime] = None,
) -> Activity:
    """Flush-only helper creating a DRAFT linked child role under `host` inside caller's TX."""
    from app.services.activity_service import ActivityService

    if host.parent_activity_id is not None or host.id is None:
        raise ValidationError(
            "Cannot create a role under a child activity. Create roles under the Host activity.",
            details={
                "error_code": "CHILD_SESSIONS_MANAGED_ON_HOST",
                "code": "CHILD_SESSIONS_MANAGED_ON_HOST",
            },
        )
    if host.status not in (
        ActivityStatus.DRAFT,
        ActivityStatus.PUBLISHED,
        ActivityStatus.ACTIVE,
    ):
        raise ValidationError(
            f"Cannot add roles to an activity with status '{host.status.value}'."
        )

    effective_host_label = (host.role_label or host_role_label or "Participant").strip()
    new_label = role_label.strip()
    if not new_label or len(new_label) > 60:
        raise ValidationError("role_label must be between 1 and 60 characters.")
    if not effective_host_label or len(effective_host_label) > 60:
        raise ValidationError("host_role_label must be between 1 and 60 characters.")
    existing_labels = {effective_host_label.lower()} | {
        (c.role_label or "").strip().lower() for c in existing_children if c.role_label
    }
    if new_label.lower() in existing_labels:
        raise ConflictError(
            f"Role label '{new_label}' is already used in this event.",
            details={
                "error_code": "DUPLICATE_ROLE_LABEL",
                "code": "DUPLICATE_ROLE_LABEL",
            },
        )

    if entry_mode == ActivityEntryMode.WALK_IN:
        if any(
            m.entry_mode == ActivityEntryMode.WALK_IN for m in (host, *existing_children)
        ):
            raise ConflictError(
                "This event already has a walk-in role.",
                details={
                    "error_code": "WALK_IN_ROLE_ALREADY_EXISTS",
                    "code": "WALK_IN_ROLE_ALREADY_EXISTS",
                },
            )

    reg_mode = (
        registration_mode
        if isinstance(registration_mode, RegistrationMode)
        else RegistrationMode(registration_mode)
    )
    ts_now = now_utc or datetime.now(timezone.utc)
    if host.role_label is None:
        host.role_label = effective_host_label
        host.updated_at = ts_now
        session.add(host)

    effective_grace: Optional[int]
    if reg_mode == RegistrationMode.TEAM:
        effective_grace = (
            team_grace_seconds
            if team_grace_seconds is not None
            else (
                settings.TEAM_MEMBERSHIP_GRACE_MINUTES * 60
                if settings.TEAM_MEMBERSHIP_GRACE_MINUTES
                else None
            )
        )
    else:
        effective_grace = team_grace_seconds

    child = Activity(
        org_id=host.org_id,
        created_by=created_by_user_id,
        parent_activity_id=host.id,
        role_label=new_label,
        title=(title.strip() if title else host.title),
        description=description,
        category=host.category,
        type=host.type,
        entry_mode=entry_mode,
        registration_mode=reg_mode,
        team_size_min=team_size_min,
        team_size_max=team_size_max,
        max_teams=max_teams,
        max_waitlisted_teams=max_waitlisted_teams,
        team_grace_seconds=effective_grace,
        max_participants=max_participants,
        has_waitlist=has_waitlist,
        waitlist_max=waitlist_max,
        requires_approval=requires_approval,
        questionnaire_schema=dict(questionnaire_schema or {}),
        reviewer_emails=list(reviewer_emails or []),
        registration_open=registration_open,
        registration_close=registration_close,
        priority_departments=list(priority_departments or []),
        priority_academic_levels=[
            lv.value if hasattr(lv, "value") else lv
            for lv in (priority_academic_levels or [])
        ],
        required_platform_for_competition=required_platform_for_competition,
        status=ActivityStatus.DRAFT,
        created_at=ts_now,
        updated_at=ts_now,
    )

    if child.registration_mode == RegistrationMode.TEAM:
        ActivityService.validate_walk_in_settings(child)
        ActivityService.validate_team_settings(child, enabling=True)
    else:
        ActivityService.validate_v2_activity_invariants(child)

    session.add(child)
    await session.flush()
    assert child.id is not None and host.id is not None

    prior_member_ids = [host.id, *[int(c.id) for c in existing_children if c.id is not None]]
    await _apply_eligible_session_ids(
        session,
        host_id=host.id,
        child_id=child.id,
        prior_member_ids=prior_member_ids,
        eligible_session_ids=eligible_session_ids,
    )

    await sync_activity_dates_from_eligible_sessions(session, child)
    if child.registration_mode != RegistrationMode.TEAM:
        ActivityService.validate_v2_activity_invariants(
            child,
            earliest_session_start=child.start_date,
            validate_questionnaire=False,
        )

    await session.flush()
    return child


async def create_role(
    session: AsyncSession,
    redis_client: Optional[redis.Redis],
    *,
    host_id: int,
    request: ActivityRoleCreateRequest,
    created_by_user_id: str,
) -> ActivityDetailResponse:
    """Path A: Create a new linked child role activity in DRAFT under `host_id`."""
    host, target, existing_children = await lock_cluster_activity(
        session, host_id, lock_all_children=True
    )
    if target.parent_activity_id is not None or target.id != host.id:
        raise ValidationError(
            "Cannot create a role under a child activity. Create roles under the Host activity.",
            details={
                "error_code": "CHILD_SESSIONS_MANAGED_ON_HOST",
                "code": "CHILD_SESSIONS_MANAGED_ON_HOST",
            },
        )

    child = await create_role_in_tx(
        session,
        host=host,
        existing_children=existing_children,
        created_by_user_id=created_by_user_id,
        role_label=request.role_label,
        title=request.title,
        description=request.description,
        entry_mode=request.entry_mode,
        registration_mode=request.registration_mode,
        team_size_min=request.team_size_min,
        team_size_max=request.team_size_max,
        max_teams=request.max_teams,
        max_waitlisted_teams=request.max_waitlisted_teams,
        max_participants=request.max_participants,
        has_waitlist=request.has_waitlist,
        waitlist_max=request.waitlist_max,
        requires_approval=request.requires_approval,
        questionnaire_schema=request.questionnaire_schema,
        reviewer_emails=request.reviewer_emails,
        registration_open=request.registration_open,
        registration_close=request.registration_close,
        priority_departments=request.priority_departments,
        priority_academic_levels=request.priority_academic_levels,
        required_platform_for_competition=request.required_platform_for_competition,
        eligible_session_ids=request.eligible_session_ids,
        host_role_label=request.host_role_label,
    )

    assert host.id is not None and child.id is not None
    await session.commit()
    await sync_cluster_redis_caches(session, redis_client, host.id)

    loaded = (
        await session.exec(
            select(Activity)
            .options(
                selectinload(Activity.organization),  # type: ignore[arg-type]
                selectinload(Activity.stamp_rules),  # type: ignore[arg-type]
            )
            .where(Activity.id == child.id)
        )
    ).one()
    return await build_activity_detail_response(session, loaded, include_internal=True)


async def _collect_active_student_ids_for_activities(
    session: AsyncSession,
    redis_client: Optional[redis.Redis],
    activity_ids: Sequence[int],
) -> set[int]:
    """Collect all student IDs actively participating (DB + in-flight Redis) in `activity_ids`."""
    ids = [int(a) for a in activity_ids]
    if not ids:
        return set()

    active: set[int] = set()
    reg_sids = (
        await session.exec(
            select(ActivityRegistration.student_id).where(
                ActivityRegistration.activity_id.in_(ids),
                ActivityRegistration.status.in_(ACTIVE_REGISTRATION_STATUSES),
            )
        )
    ).all()
    active.update(int(s) for s in reg_sids)

    wl_sids = (
        await session.exec(
            select(RegistrationWaitlist.student_id).where(
                RegistrationWaitlist.activity_id.in_(ids),
                RegistrationWaitlist.status == WaitlistStatus.WAITING,
            )
        )
    ).all()
    active.update(int(s) for s in wl_sids)

    team_sids = (
        await session.exec(
            select(ActivityTeamMembership.student_id)
            .join(ActivityTeam, ActivityTeam.id == ActivityTeamMembership.team_id)
            .where(
                ActivityTeamMembership.activity_id.in_(ids),
                ActivityTeamMembership.left_at.is_(None),
                ActivityTeam.status.in_(ACTIVE_TEAM_STATUSES),
            )
        )
    ).all()
    active.update(int(s) for s in team_sids)

    if redis_client is not None:
        for aid in ids:
            raw_map = await redis_client.hgetall(f"activity:{aid}:participants")
            for sid_str, raw_val in raw_map.items():
                try:
                    receipt = json.loads(raw_val)
                    if receipt.get("status") in REDIS_ACTIVE_RECEIPT_STATUSES:
                        active.add(int(sid_str))
                except (ValueError, TypeError):
                    continue

    return active


async def link_role(
    session: AsyncSession,
    redis_client: Optional[redis.Redis],
    *,
    host_id: int,
    request: ActivityRoleLinkRequest,
) -> ActivityDetailResponse:
    """Path B: Retroactively link an existing standalone activity under `host_id` (all 8 guardrails)."""
    from app.services.activity_service import ActivityService

    child_id = request.child_activity_id
    # Pre-lock: settle due TEAM work on both sides before acquiring FOR UPDATE locks.
    await ensure_cluster_teams_current(session, host_id)
    await ensure_cluster_teams_current(session, child_id)

    host, child, existing_children = await lock_for_retroactive_link(
        session, host_id, child_id
    )
    assert host.id is not None and child.id is not None

    # Guardrail 1: Same org (host != child & depth checked in lock_for_retroactive_link)
    if host.org_id != child.org_id:
        raise ValidationError("Cannot link activities belonging to different organizations.")

    # Guardrail 3: Allowed statuses & status ordering
    if host.status not in (
        ActivityStatus.DRAFT,
        ActivityStatus.PUBLISHED,
        ActivityStatus.ACTIVE,
    ):
        raise ValidationError(
            f"Cannot link roles into a Host activity with status '{host.status.value}'."
        )
    if child.status not in (ActivityStatus.DRAFT, ActivityStatus.PUBLISHED):
        raise ValidationError(
            f"Only DRAFT or PUBLISHED standalone activities can be linked (current: '{child.status.value}')."
        )
    if child.status == ActivityStatus.PUBLISHED and host.status not in LIVE_CLUSTER_STATUSES:
        raise ValidationError(
            "Cannot link a PUBLISHED activity under a DRAFT Host activity."
        )

    # Guardrail 4: Zero attendance history and zero stamp rules on child
    has_stamp_rule = (
        await session.exec(
            select(StampRule.id).where(StampRule.activity_id == child.id).limit(1)
        )
    ).first()
    if has_stamp_rule is not None:
        raise ValidationError(
            "Cannot link an activity that already has stamp rules. Remove stamp rules before linking."
        )

    child_session_ids = list(
        (
            await session.exec(
                select(ActivitySession.id).where(ActivitySession.activity_id == child.id)
            )
        ).all()
    )
    has_check_direct = (
        await session.exec(
            select(AttendanceCheck.id)
            .where(AttendanceCheck.matched_activity_id == child.id)
            .limit(1)
        )
    ).first()
    if has_check_direct is not None:
        raise ValidationError(
            "Cannot link an activity that already has attendance check records."
        )
    if child_session_ids:
        has_window = (
            await session.exec(
                select(AttendanceWindow.id)
                .where(AttendanceWindow.session_id.in_(child_session_ids))
                .limit(1)
            )
        ).first()
        if has_window is not None:
            raise ValidationError(
                "Cannot link an activity that already has attendance windows."
            )
        has_scan_log = (
            await session.exec(
                select(VolunteerScanLog.id)
                .join(SessionVolunteer, SessionVolunteer.id == VolunteerScanLog.session_volunteer_id)
                .where(SessionVolunteer.session_id.in_(child_session_ids))
                .limit(1)
            )
        ).first()
        if has_scan_log is not None:
            raise ValidationError(
                "Cannot link an activity that already has volunteer scan logs."
            )

    # Guardrail 5: At most one WALK_IN in merged cluster
    if child.entry_mode == ActivityEntryMode.WALK_IN and any(
        m.entry_mode == ActivityEntryMode.WALK_IN for m in (host, *existing_children)
    ):
        raise ConflictError(
            "This event already has a walk-in role.",
            details={
                "error_code": "WALK_IN_ROLE_ALREADY_EXISTS",
                "code": "WALK_IN_ROLE_ALREADY_EXISTS",
            },
        )

    # Guardrail 6: Case-insensitive unique role_label across merged cluster
    effective_host_label = (host.role_label or request.host_role_label or "Participant").strip()
    child_label = request.role_label.strip()
    existing_labels = {effective_host_label.lower()} | {
        (c.role_label or "").strip().lower() for c in existing_children if c.role_label
    }
    if child_label.lower() in existing_labels:
        raise ConflictError(
            f"Role label '{child_label}' is already used in this event.",
            details={
                "error_code": "DUPLICATE_ROLE_LABEL",
                "code": "DUPLICATE_ROLE_LABEL",
            },
        )

    # Guardrail 7: Zero active student overlap (PostgreSQL + in-flight Redis receipts)
    cluster_ids = [host.id, *[int(c.id) for c in existing_children if c.id is not None]]
    cluster_students = await _collect_active_student_ids_for_activities(
        session, redis_client, cluster_ids
    )
    child_students = await _collect_active_student_ids_for_activities(
        session, redis_client, [child.id]
    )
    overlap = sorted(cluster_students & child_students)
    if overlap:
        raise ConflictError(
            "Students are actively registered in both activities.",
            details={
                "error_code": "OVERLAPPING_REGISTRATIONS",
                "code": "OVERLAPPING_REGISTRATIONS",
                "overlap_count": len(overlap),
                "conflicting_student_ids": overlap,
            },
        )

    # Guardrail 8: Delete child's unused sessions/volunteers, attach to Host, apply eligibility & dates
    if child_session_ids:
        await session.exec(
            delete(SessionVolunteer).where(SessionVolunteer.session_id.in_(child_session_ids))
        )
        await session.exec(
            delete(ActivitySession).where(ActivitySession.activity_id == child.id)
        )
        await session.flush()

    link_now = datetime.now(timezone.utc)
    if host.role_label is None:
        host.role_label = effective_host_label
        host.updated_at = link_now
        session.add(host)

    child.parent_activity_id = host.id
    child.role_label = child_label
    child.updated_at = link_now
    session.add(child)
    await session.flush()

    await _apply_eligible_session_ids(
        session,
        host_id=host.id,
        child_id=child.id,
        prior_member_ids=cluster_ids,
        eligible_session_ids=request.eligible_session_ids,
    )

    eligible_after = await get_eligible_sessions(session, child.id, include_cancelled=False)
    if child.status == ActivityStatus.PUBLISHED and not eligible_after:
        raise ValidationError(
            "A published linked role must have at least one non-cancelled eligible Host session."
        )

    await sync_activity_dates_from_eligible_sessions(
        session, child, allow_team_boundary_shift=True
    )

    if child.registration_mode == RegistrationMode.TEAM:
        if child.status == ActivityStatus.PUBLISHED and child.start_date is not None:
            from app.services.team_registration_service import TeamRegistrationService

            ActivityService.validate_team_settings(
                child, first_session_start=child.start_date, publishing=True
            )
            svc = TeamRegistrationService(session)
            svc.activity = child
            svc.now = ensure_timezone_aware(await svc._time())
            svc.teams = list(
                (
                    await session.exec(
                        select(ActivityTeam)
                        .where(ActivityTeam.activity_id == child.id)
                        .order_by(ActivityTeam.id.asc())
                        .with_for_update()
                        .execution_options(populate_existing=True)
                    )
                ).all()
            )
            await svc.reconcile()
    else:
        ActivityService.validate_v2_activity_invariants(
            child,
            earliest_session_start=child.start_date,
            validate_questionnaire=False,
        )

    await session.exec(text("SET CONSTRAINTS ALL IMMEDIATE"))
    await session.exec(text("SET CONSTRAINTS ALL DEFERRED"))

    from app.services.scheduled_action_service import (
        reconcile_scheduled_actions_for_activities_tx,
        reconcile_scheduled_actions_for_activity_tx,
    )
    if child_session_ids:
        for deleted_sid in child_session_ids:
            if deleted_sid is not None:
                await reconcile_scheduled_actions_for_activity_tx(
                    session,
                    child.id,
                    event_kind="session_deleted",
                    deleted_session_id=int(deleted_sid),
                )
    await reconcile_scheduled_actions_for_activities_tx(
        session,
        [child.id, host.id],
        event_kind="role_linked",
    )
    await session.commit()

    if child.status == ActivityStatus.PUBLISHED:
        await reschedule_activity_jobs(child)
    await sync_cluster_redis_caches(session, redis_client, host.id)

    loaded = (
        await session.exec(
            select(Activity)
            .options(
                selectinload(Activity.organization),  # type: ignore[arg-type]
                selectinload(Activity.stamp_rules),  # type: ignore[arg-type]
            )
            .where(Activity.id == child.id)
        )
    ).one()
    return await build_activity_detail_response(session, loaded, include_internal=True)


async def unlink_role(
    session: AsyncSession,
    redis_client: Optional[redis.Redis],
    *,
    host_id: int,
    child_id: int,
) -> ActivityRoleUnlinkResponse:
    """Unlink a DRAFT child role with zero checks and zero participation records."""
    host, target, children = await lock_cluster_activity(
        session, host_id, lock_all_children=True
    )
    if target.parent_activity_id is not None or target.id != host.id:
        raise ValidationError(
            "Must unlink roles from the Host activity.",
            details={
                "error_code": "CHILD_SESSIONS_MANAGED_ON_HOST",
                "code": "CHILD_SESSIONS_MANAGED_ON_HOST",
            },
        )
    assert host.id is not None

    child = next((c for c in children if c.id == child_id), None)
    if child is None:
        raise NotFoundError(f"Child role {child_id} not found under Host {host_id}")

    if child.status != ActivityStatus.DRAFT:
        raise ValidationError(
            "Only DRAFT child roles can be unlinked from their Host activity."
        )

    has_check = (
        await session.exec(
            select(AttendanceCheck.id)
            .where(AttendanceCheck.matched_activity_id == child_id)
            .limit(1)
        )
    ).first()
    if has_check is not None:
        raise ValidationError("Cannot unlink a role that has attendance check records.")

    has_reg = (
        await session.exec(
            select(ActivityRegistration.id)
            .where(ActivityRegistration.activity_id == child_id)
            .limit(1)
        )
    ).first()
    has_wl = (
        await session.exec(
            select(RegistrationWaitlist.id)
            .where(RegistrationWaitlist.activity_id == child_id)
            .limit(1)
        )
    ).first()
    has_team = (
        await session.exec(
            select(ActivityTeam.id)
            .where(ActivityTeam.activity_id == child_id)
            .limit(1)
        )
    ).first()
    if has_reg is not None or has_wl is not None or has_team is not None:
        raise ValidationError(
            "Cannot unlink a role that already has registration, waitlist, or team records."
        )

    await session.exec(
        delete(ActivitySessionRole).where(ActivitySessionRole.activity_id == child_id)
    )
    await session.flush()

    # Never leave a Host session with `applies_to_all_roles=False` and zero eligible roles.
    reset_any_session = False
    restricted_host_sessions = list(
        (
            await session.exec(
                select(ActivitySession).where(
                    ActivitySession.activity_id == host.id,
                    ActivitySession.applies_to_all_roles == False,  # noqa: E712
                )
            )
        ).all()
    )
    for hs in restricted_host_sessions:
        if hs.id is None:
            continue
        remaining_role = (
            await session.exec(
                select(ActivitySessionRole.activity_id)
                .where(ActivitySessionRole.session_id == hs.id)
                .limit(1)
            )
        ).first()
        if remaining_role is None:
            hs.applies_to_all_roles = True
            session.add(hs)
            reset_any_session = True

    child.parent_activity_id = None
    child.start_date = None
    child.end_date = None
    child.updated_at = datetime.now(timezone.utc)
    session.add(child)
    await session.flush()

    if reset_any_session:
        await sync_cluster_dates_in_tx(session, host.id)
        await session.flush()

    from app.services.scheduled_action_service import (
        reconcile_scheduled_actions_for_activities_tx,
    )
    reconcile_ids = [child_id, host.id] + [
        int(c.id) for c in children if c.id is not None and c.id != child_id
    ]
    await reconcile_scheduled_actions_for_activities_tx(
        session, reconcile_ids, event_kind="role_unlinked"
    )
    await session.commit()

    if reset_any_session:
        await reschedule_cluster_member_jobs(session, host.id)
    await sync_cluster_redis_caches(
        session, redis_client, host.id, extra_invalidated_ids=[child_id]
    )
    return ActivityRoleUnlinkResponse(
        unlinked=True,
        host_activity_id=host.id,
        child_activity_id=child_id,
    )


async def list_cluster_roles(
    session: AsyncSession,
    *,
    activity_id: int,
    include_internal: bool,
) -> ActivityRolesListResponse:
    """List cluster roles (Host first then children ASC) honoring visibility."""
    activity = await session.get(Activity, activity_id)
    if activity is None:
        raise NotFoundError(f"Activity with id {activity_id} not found")
    if not include_internal and activity.status not in PUBLIC_CLUSTER_STATUSES:
        raise AuthorizationError("You do not have permission to view this activity.")

    host_id = resolve_host_id(activity)
    roles_map = await build_related_roles_map(
        session, [host_id], include_internal=include_internal
    )
    return ActivityRolesListResponse(
        host_activity_id=host_id,
        roles=roles_map.get(host_id, []),
    )


async def set_session_roles(
    session: AsyncSession,
    redis_client: Optional[redis.Redis],
    *,
    host_id: int,
    session_id: int,
    request: SessionRolesUpdateRequest,
) -> ActivitySessionResponse:
    """Update per-session role eligibility on a Host session."""
    await ensure_cluster_teams_current(session, host_id)
    host, target, children = await lock_cluster_activity(
        session, host_id, lock_all_children=True
    )
    if target.parent_activity_id is not None or target.id != host.id:
        raise ValidationError(
            "Manage sessions on the Host activity.",
            details={
                "error_code": "CHILD_SESSIONS_MANAGED_ON_HOST",
                "code": "CHILD_SESSIONS_MANAGED_ON_HOST",
            },
        )
    assert host.id is not None

    activity_session = await session.get(ActivitySession, session_id)
    if activity_session is None or activity_session.activity_id != host.id:
        raise NotFoundError(f"Session {session_id} does not belong to Host activity {host_id}")

    all_members = [host, *children]
    member_by_id = {int(m.id): m for m in all_members if m.id is not None}
    cluster_ids = set(member_by_id.keys())

    if request.applies_to_all_roles:
        desired_ids = set(cluster_ids)
    else:
        desired_ids = {int(aid) for aid in request.activity_ids}
        if not desired_ids:
            raise ValidationError("At least one eligible role activity_id must be selected.")
        invalid = sorted(desired_ids - cluster_ids)
        if invalid:
            raise ValidationError(
                f"Activity ID(s) {invalid} do not belong to Host activity {host_id}'s cluster."
            )

    current_eligible = set(
        await get_session_eligible_activity_ids(session, activity_session)
    )
    removed_ids = current_eligible - desired_ids

    for removed_id in sorted(removed_ids):
        has_check = (
            await session.exec(
                select(AttendanceCheck.id)
                .join(AttendanceWindow, AttendanceWindow.id == AttendanceCheck.window_id)
                .where(
                    AttendanceWindow.session_id == session_id,
                    AttendanceCheck.matched_activity_id == removed_id,
                )
                .limit(1)
            )
        ).first()
        if has_check is not None:
            raise ValidationError(
                "Cannot remove role eligibility from a session that already has attendance checks for that role."
            )
        removed_member = member_by_id.get(removed_id)
        if removed_member is not None and removed_member.status in LIVE_CLUSTER_STATUSES:
            elig = await get_eligible_sessions(session, removed_id, include_cancelled=False)
            remaining = [s for s in elig if s.id != session_id]
            if not remaining:
                raise ValidationError(
                    f"Cannot remove role '{removed_member.role_label or removed_id}': "
                    "this is its sole eligible session."
                )

    activity_session.applies_to_all_roles = request.applies_to_all_roles
    session.add(activity_session)
    await session.exec(
        delete(ActivitySessionRole).where(ActivitySessionRole.session_id == session_id)
    )
    if not request.applies_to_all_roles:
        await session.exec(
            pg_insert(ActivitySessionRole).values(
                [
                    {"session_id": session_id, "activity_id": aid}
                    for aid in sorted(desired_ids)
                ]
            )
        )
    await session.flush()

    await sync_cluster_dates_in_tx(session, host.id)
    await session.flush()
    from app.services.scheduled_action_service import (
        reconcile_scheduled_actions_for_activities_tx,
    )
    await reconcile_scheduled_actions_for_activities_tx(
        session,
        [host.id, *(c.id for c in children if c.id is not None)],
        event_kind="session_updated",
    )
    await session.commit()
    await session.refresh(activity_session)

    await reschedule_cluster_member_jobs(session, host.id)
    await sync_cluster_redis_caches(session, redis_client, host.id)

    elig_ids = await get_session_eligible_activity_ids(session, activity_session)
    return ActivitySessionResponse(
        id=int(activity_session.id),  # type: ignore[arg-type]
        activity_id=activity_session.activity_id,
        session_number=activity_session.session_number,
        session_date=activity_session.session_date,
        location=activity_session.location,
        start_time=activity_session.start_time,
        end_time=activity_session.end_time,
        status=activity_session.status.value,
        applies_to_all_roles=activity_session.applies_to_all_roles,
        eligible_activity_ids=elig_ids,
        created_at=activity_session.created_at,
    )
