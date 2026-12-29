"""Read-only & dry-run validation service for Core's `/ai-tools/v2/*` contract (`AI -> Core`).

Security invariants:
    - Every method is strictly read-only (zero mutations anywhere in `/ai-tools/v2/*`).
    - Every user-scoped method requires a verified active actor (`X-Campusly-Actor-Id`)
      and enforces `C6` `PermissionService` before exposing org or activity data.
    - All returned DTOs use `extra="forbid"`.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any, Callable, Literal, Optional, Sequence
import uuid

import sqlalchemy as sa
from sqlalchemy.orm import selectinload
from sqlmodel import func, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.ai.client import AIEngineClient
from app.core import database as core_database
from app.core.config import settings
from app.exceptions import (
    AuthorizationError,
    NotFoundError,
    ServiceUnavailableError,
    ValidationError,
)
from app.messaging.engine_client import MessagingEngineClient
from app.models.activity import Activity
from app.models.activity_registration import ActivityRegistration
from app.models.activity_session import ActivitySession
from app.models.activity_session_role import ActivitySessionRole
from app.models.attendance_check import AttendanceCheck
from app.models.attendance_window import AttendanceWindow
from app.models.enums import (
    ActivityStatus,
    RegistrationStatus,
    SessionStatus,
    UserType,
    WaitlistStatus,
)
from app.models.messaging import MessagingGroup, MessagingGroupActivity
from app.models.registration_waitlist import RegistrationWaitlist
from app.models.session_volunteer import SessionVolunteer
from app.models.student import Student
from app.models.user import User
from app.models.volunteer_scan_log import VolunteerScanLog
from app.schemas.ai_tools_v2 import (
    ActivityAttendanceReportOut,
    AttendanceCompletionStatsOut,
    AttendanceReportSessionOut,
    AttendanceReportVolunteerOut,
    AttendanceReportWindowOut,
    OrgActivitiesListOut,
    OrgActivityListItemOut,
    OrgAttendanceReportOut,
    OrgGroupsListOut,
    OrgGroupSummaryOut,
    OrganizerActivityDetailOut,
    OrganizerContextOut,
    OrganizerOrgContextOut,
    OrganizerRelatedRoleOut,
    OrganizerSessionOut,
    ScheduledActionDetailOut,
    ScheduledActionsListOut,
    StudentSearchItemOut,
    StudentSearchOut,
    UnscannedStudentOut,
    ValidateProposalInput,
    ValidateProposalOut,
    compute_activity_facts_version,
    compute_activity_version,
    is_activity_recent_for_group,
)
from app.schemas.organization import (
    OrgMemberListResponse,
    OrgPowerAuditResponse,
    PowerCatalogResponse,
)
from app.services import org_member_service
from app.services.activity_cluster_service import (
    get_cluster_members,
    get_eligible_sessions,
    get_eligible_sessions_batch,
    resolve_host_id,
)
from app.services.permission_service import (
    POWER_ACTIVITY_READ_INTERNAL,
    POWER_ATTENDANCE_READ_STATS,
    POWER_GROUP_ASSISTANT_MANAGE,
    POWER_GROUP_NOTICE_SEND,
    POWER_PERSONAL_ASSISTANT_USE,
    POWER_REGISTRATION_REVIEW,
    POWER_VOLUNTEER_MANAGE,
    PermissionService,
)
from app.services.personal_assistant_executor import (
    _fetch_conversation_members_bounded,
    run_validate_proposal_phase_b,
    validate_proposal_phase_a_in_readonly_tx,
)
from app.utils.datetime_utils import ensure_timezone_aware


def _escape_like(raw: str) -> str:
    return raw.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _enum_str(val: object) -> str:
    return str(val.value) if hasattr(val, "value") else str(val)


def _effective_session_predicates() -> list[Any]:
    """SQL predicates matching ActivitySession rows eligible for Activity (Host or Child)."""
    role_exists = (
        select(ActivitySessionRole.session_id)
        .where(
            ActivitySessionRole.session_id == ActivitySession.id,
            ActivitySessionRole.activity_id == Activity.id,
        )
        .exists()
    )
    return [
        ActivitySession.activity_id == func.coalesce(Activity.parent_activity_id, Activity.id),
        ActivitySession.status != SessionStatus.CANCELLED,
        sa.or_(ActivitySession.applies_to_all_roles == True, role_exists),  # noqa: E712
    ]


class AIToolsV2Service:
    """Authoritative read-only + dry-run validation service for V2 Personal Assistant."""

    def __init__(
        self,
        *,
        session_maker: Optional[Callable[[], AsyncSession]] = None,
        engine_client: Optional[MessagingEngineClient] = None,
        ai_client: Optional[AIEngineClient] = None,
    ) -> None:
        self._session_maker_override = session_maker
        self._engine = engine_client
        self._ai = ai_client

    def _open_session(self) -> AsyncSession:
        maker = self._session_maker_override or core_database.async_session_maker
        return maker()

    async def _load_active_actor(self, session: AsyncSession, actor_id: str) -> User:
        actor = await session.get(User, actor_id)
        if actor is None or not actor.is_active:
            raise AuthorizationError("Actor is inactive or not authorized")
        return actor

    # ------------------------------------------------------------------
    # 4.1 GET /ai-tools/v2/users/{user_id}/context
    # ------------------------------------------------------------------

    async def get_user_context(
        self,
        *,
        user_id: str,
        actor_id: str,
    ) -> Optional[OrganizerContextOut]:
        if not actor_id or actor_id != user_id:
            raise AuthorizationError("Actor mismatch on user context lookup")

        async with self._open_session() as session:
            user = await session.get(User, user_id)
            if user is None or not user.is_active:
                return None

            orgs = await PermissionService.list_authorized_organizations(session, user)
            eligible = (user.user_type == UserType.ADMIN) or bool(orgs)
            return OrganizerContextOut(
                user_id=user.id,
                name=user.name,
                eligible=eligible,
                is_admin=user.user_type == UserType.ADMIN,
                default_timezone=settings.AI_DEFAULT_TIMEZONE,
                organizations=[
                    OrganizerOrgContextOut(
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
                ],
            )

    # ------------------------------------------------------------------
    # 4.2 GET /ai-tools/v2/orgs/{org_id}/activities
    # ------------------------------------------------------------------

    async def list_org_activities(
        self,
        *,
        actor_id: str,
        org_id: int,
        q: Optional[str] = None,
        statuses: Optional[Sequence[ActivityStatus]] = None,
        session_date: Optional[date] = None,
        from_date: Optional[date] = None,
        to_date: Optional[date] = None,
        upcoming_only: bool = False,
        limit: int = 20,
    ) -> OrgActivitiesListOut:
        clamped_limit = max(1, min(50, limit))
        now_utc = datetime.now(timezone.utc)

        async with self._open_session() as session:
            actor = await self._load_active_actor(session, actor_id)
            await PermissionService.require(
                session,
                actor,
                POWER_ACTIVITY_READ_INTERNAL,
                org_id=org_id,
            )

            stmt = select(Activity).where(Activity.org_id == org_id)
            if statuses:
                stmt = stmt.where(Activity.status.in_(list(statuses)))

            if q is not None and q.strip():
                trimmed = q.strip()
                escaped = _escape_like(trimmed)
                contains_pat = f"%{escaped}%"
                tokens = [t for t in trimmed.split() if t]
                token_clauses = []
                for tok in tokens[:6]:
                    tp = f"%{_escape_like(tok)}%"
                    token_clauses.append(
                        sa.or_(
                            Activity.title.ilike(tp, escape="\\"),
                            Activity.category.ilike(tp, escape="\\"),
                            Activity.description.ilike(tp, escape="\\"),
                            sa.cast(Activity.type, sa.String).ilike(tp, escape="\\"),
                        )
                    )
                stmt = stmt.where(
                    sa.or_(
                        Activity.title.ilike(contains_pat, escape="\\"),
                        Activity.category.ilike(contains_pat, escape="\\"),
                        Activity.description.ilike(contains_pat, escape="\\"),
                        sa.cast(Activity.type, sa.String).ilike(contains_pat, escape="\\"),
                        sa.and_(*token_clauses),
                    )
                )

            if session_date is not None:
                sess_exists = (
                    select(ActivitySession.id)
                    .where(
                        *_effective_session_predicates(),
                        ActivitySession.session_date == session_date,
                    )
                    .exists()
                )
                stmt = stmt.where(sess_exists)

            if from_date is not None or to_date is not None:
                sess_conds = list(_effective_session_predicates())
                if from_date is not None:
                    sess_conds.append(ActivitySession.session_date >= from_date)
                if to_date is not None:
                    sess_conds.append(ActivitySession.session_date <= to_date)
                sess_range_exists = select(ActivitySession.id).where(*sess_conds).exists()

                act_conds = []
                if from_date is not None:
                    from_dt = datetime(
                        from_date.year, from_date.month, from_date.day, tzinfo=timezone.utc
                    )
                    act_conds.append(
                        sa.or_(Activity.end_date >= from_dt, Activity.start_date >= from_dt)
                    )
                if to_date is not None:
                    next_day_dt = datetime(
                        to_date.year,
                        to_date.month,
                        to_date.day,
                        tzinfo=timezone.utc,
                    ) + timedelta(days=1)
                    act_conds.append(Activity.start_date < next_day_dt)
                stmt = stmt.where(sa.or_(sess_range_exists, sa.and_(*act_conds)))

            if upcoming_only:
                upcoming_sess = (
                    select(ActivitySession.id)
                    .where(
                        *_effective_session_predicates(),
                        ActivitySession.end_time >= now_utc,
                    )
                    .exists()
                )
                stmt = stmt.where(
                    sa.or_(upcoming_sess, Activity.start_date >= now_utc)
                )

            if q is not None and q.strip():
                prefix_pat = f"{_escape_like(q.strip())}%"
                contains_pat = f"%{_escape_like(q.strip())}%"
                rank_expr = sa.case(
                    (Activity.title.ilike(prefix_pat, escape="\\"), 0),
                    (Activity.title.ilike(contains_pat, escape="\\"), 1),
                    else_=2,
                )
                stmt = stmt.order_by(rank_expr.asc(), Activity.updated_at.desc(), Activity.id.desc())
            else:
                stmt = stmt.order_by(Activity.updated_at.desc(), Activity.id.desc())

            activities = list((await session.exec(stmt.limit(clamped_limit))).all())
            act_ids = [int(a.id) for a in activities if a.id is not None]

            reg_counts: dict[int, int] = {}
            if act_ids:
                reg_rows = (
                    await session.exec(
                        select(
                            ActivityRegistration.activity_id,
                            func.count(ActivityRegistration.id),
                        )
                        .where(
                            ActivityRegistration.activity_id.in_(act_ids),
                            ActivityRegistration.status == RegistrationStatus.REGISTERED,
                        )
                        .group_by(ActivityRegistration.activity_id)
                    )
                ).all()
                reg_counts = {int(aid): int(cnt) for aid, cnt in reg_rows}

            sessions_by_act = await get_eligible_sessions_batch(
                session, act_ids, include_cancelled=False
            )

            child_counts_by_host: dict[int, int] = {}
            host_ids_in_page = [
                int(a.id)
                for a in activities
                if a.id is not None and a.parent_activity_id is None
            ]
            if host_ids_in_page:
                cc_rows = (
                    await session.exec(
                        select(Activity.parent_activity_id, func.count(Activity.id))
                        .where(Activity.parent_activity_id.in_(host_ids_in_page))
                        .group_by(Activity.parent_activity_id)
                    )
                ).all()
                child_counts_by_host = {
                    int(pid): int(cnt) for pid, cnt in cc_rows if pid is not None
                }

            items: list[OrgActivityListItemOut] = []
            for act in activities:
                assert act.id is not None
                active_sessions = sessions_by_act.get(act.id, [])
                future_starts = [
                    ensure_timezone_aware(s.start_time)
                    for s in active_sessions
                    if ensure_timezone_aware(s.start_time) is not None
                    and ensure_timezone_aware(s.start_time) >= now_utc  # type: ignore[operator]
                ]
                next_sess_at = min(future_starts) if future_starts else None
                items.append(
                    OrgActivityListItemOut(
                        id=act.id,
                        org_id=act.org_id,
                        title=act.title,
                        type=_enum_str(act.type),
                        category=act.category,
                        status=_enum_str(act.status),
                        entry_mode=_enum_str(act.entry_mode),
                        registration_mode=act.registration_mode,
                        start_date=act.start_date,
                        end_date=act.end_date,
                        max_participants=act.max_participants,
                        registered_count=reg_counts.get(act.id, 0),
                        session_count=len(active_sessions),
                        next_session_at=next_sess_at,
                        updated_at=act.updated_at,
                        parent_activity_id=act.parent_activity_id,
                        role_label=act.role_label,
                        related_role_count=(
                            child_counts_by_host.get(act.id, 0)
                            if act.parent_activity_id is None
                            else 0
                        ),
                        team_size_min=act.team_size_min,
                        team_size_max=act.team_size_max,
                        max_teams=act.max_teams,
                    )
                )

            return OrgActivitiesListOut(org_id=org_id, activities=items)

    # ------------------------------------------------------------------
    # 4.3 GET /ai-tools/v2/activities/{activity_id}
    # ------------------------------------------------------------------

    async def get_organizer_activity_detail(
        self,
        *,
        actor_id: str,
        activity_id: int,
    ) -> Optional[OrganizerActivityDetailOut]:
        async with self._open_session() as session:
            actor = await self._load_active_actor(session, actor_id)
            await PermissionService.require(
                session,
                actor,
                POWER_PERSONAL_ASSISTANT_USE,
            )

            act = (
                await session.exec(
                    select(Activity)
                    .options(
                        selectinload(Activity.organization),
                    )
                    .where(Activity.id == activity_id)
                )
            ).first()
            if act is None or act.id is None:
                return None

            await PermissionService.require(
                session,
                actor,
                POWER_ACTIVITY_READ_INTERNAL,
                resource=act,
            )

            org_name = act.organization.name if act.organization is not None else ""
            ordered_sessions = await get_eligible_sessions(
                session, act.id, include_cancelled=True
            )
            sess_ids = [int(s.id) for s in ordered_sessions if s.id is not None]

            win_counts: dict[int, int] = {}
            vol_counts: dict[int, int] = {}
            if sess_ids:
                w_rows = (
                    await session.exec(
                        select(AttendanceWindow.session_id, func.count(AttendanceWindow.id))
                        .where(AttendanceWindow.session_id.in_(sess_ids))
                        .group_by(AttendanceWindow.session_id)
                    )
                ).all()
                win_counts = {int(sid): int(cnt) for sid, cnt in w_rows}

                v_rows = (
                    await session.exec(
                        select(SessionVolunteer.session_id, func.count(SessionVolunteer.id))
                        .where(SessionVolunteer.session_id.in_(sess_ids))
                        .group_by(SessionVolunteer.session_id)
                    )
                ).all()
                vol_counts = {int(sid): int(cnt) for sid, cnt in v_rows}

            reg_status_rows = (
                await session.exec(
                    select(ActivityRegistration.status, func.count(ActivityRegistration.id))
                    .where(ActivityRegistration.activity_id == act.id)
                    .group_by(ActivityRegistration.status)
                )
            ).all()
            reg_map = {st: int(cnt) for st, cnt in reg_status_rows}

            waitlist_count = int(
                (
                    await session.exec(
                        select(func.count(RegistrationWaitlist.id)).where(
                            RegistrationWaitlist.activity_id == act.id,
                            RegistrationWaitlist.status == WaitlistStatus.WAITING,
                        )
                    )
                ).one()
            )

            linked_conv: Optional[uuid.UUID] = (
                await session.exec(
                    select(MessagingGroup.conversation_id)
                    .join(
                        MessagingGroupActivity,
                        MessagingGroupActivity.group_id == MessagingGroup.id,
                    )
                    .where(
                        MessagingGroupActivity.activity_id == act.id,
                        MessagingGroup.status == "active",
                        MessagingGroup.conversation_id.is_not(None),
                    )
                    .order_by(MessagingGroup.created_at.desc())
                    .limit(1)
                )
            ).first()

            version_token = compute_activity_version(act, ordered_sessions)
            facts_token = compute_activity_facts_version(act, ordered_sessions)
            levels = [
                lv.value if hasattr(lv, "value") else str(lv)
                for lv in (act.priority_academic_levels or [])
            ]
            req_plat = (
                act.required_platform_for_competition.value
                if act.required_platform_for_competition is not None
                else None
            )

            # Build related_roles[] for multi-role clusters (other cluster members)
            host_id = resolve_host_id(act)
            _, cluster_members = await get_cluster_members(session, host_id)
            peer_members = [m for m in cluster_members if m.id is not None and m.id != act.id]
            related_roles_out: list[OrganizerRelatedRoleOut] = []
            if peer_members:
                peer_ids = [int(m.id) for m in peer_members if m.id is not None]
                peer_reg_rows = (
                    await session.exec(
                        select(
                            ActivityRegistration.activity_id,
                            func.count(ActivityRegistration.id),
                        )
                        .where(
                            ActivityRegistration.activity_id.in_(peer_ids),
                            ActivityRegistration.status == RegistrationStatus.REGISTERED,
                        )
                        .group_by(ActivityRegistration.activity_id)
                    )
                ).all()
                peer_reg_map = {int(aid): int(cnt) for aid, cnt in peer_reg_rows}
                peer_wl_rows = (
                    await session.exec(
                        select(
                            RegistrationWaitlist.activity_id,
                            func.count(RegistrationWaitlist.id),
                        )
                        .where(
                            RegistrationWaitlist.activity_id.in_(peer_ids),
                            RegistrationWaitlist.status == WaitlistStatus.WAITING,
                        )
                        .group_by(RegistrationWaitlist.activity_id)
                    )
                ).all()
                peer_wl_map = {int(aid): int(cnt) for aid, cnt in peer_wl_rows}
                peer_sessions_map = await get_eligible_sessions_batch(
                    session, peer_ids, include_cancelled=False
                )
                for pm in peer_members:
                    assert pm.id is not None
                    pm_sess = peer_sessions_map.get(pm.id, [])
                    related_roles_out.append(
                        OrganizerRelatedRoleOut(
                            activity_id=pm.id,
                            role_label=pm.role_label or "Participant",
                            title=pm.title,
                            status=_enum_str(pm.status),
                            entry_mode=_enum_str(pm.entry_mode),
                            registration_mode=pm.registration_mode,
                            max_participants=pm.max_participants,
                            has_waitlist=pm.has_waitlist,
                            waitlist_max=pm.waitlist_max,
                            team_size_min=pm.team_size_min,
                            team_size_max=pm.team_size_max,
                            max_teams=pm.max_teams,
                            max_waitlisted_teams=pm.max_waitlisted_teams,
                            team_grace_seconds=pm.team_grace_seconds,
                            registered_count=peer_reg_map.get(pm.id, 0),
                            waitlist_count=peer_wl_map.get(pm.id, 0),
                            eligible_session_numbers=[
                                int(s.session_number) for s in pm_sess
                            ],
                        )
                    )

            return OrganizerActivityDetailOut(
                id=act.id,
                org_id=act.org_id,
                org_name=org_name,
                title=act.title,
                description=act.description,
                category=act.category,
                type=_enum_str(act.type),
                status=_enum_str(act.status),
                entry_mode=_enum_str(act.entry_mode),
                registration_mode=act.registration_mode,
                parent_activity_id=act.parent_activity_id,
                role_label=act.role_label,
                related_roles=related_roles_out,
                team_size_min=act.team_size_min,
                team_size_max=act.team_size_max,
                max_teams=act.max_teams,
                max_waitlisted_teams=act.max_waitlisted_teams,
                team_grace_seconds=act.team_grace_seconds,
                max_participants=act.max_participants,
                has_waitlist=act.has_waitlist,
                waitlist_max=act.waitlist_max,
                registration_open=act.registration_open,
                registration_close=act.registration_close,
                start_date=act.start_date,
                end_date=act.end_date,
                priority_departments=list(act.priority_departments or []),
                priority_academic_levels=levels,
                required_platform_for_competition=req_plat,
                requires_approval=act.requires_approval,
                questionnaire_schema=dict(act.questionnaire_schema or {}),
                reviewer_emails=list(act.reviewer_emails or []),
                published_at=act.published_at,
                updated_at=act.updated_at,
                registered_count=reg_map.get(RegistrationStatus.REGISTERED, 0),
                waitlist_count=waitlist_count,
                pending_approval_count=reg_map.get(RegistrationStatus.PENDING_APPROVAL, 0),
                version=version_token,
                facts_version=facts_token,
                sessions=[
                    OrganizerSessionOut(
                        id=int(s.id),
                        session_number=s.session_number,
                        session_date=s.session_date,
                        start_time=s.start_time,
                        end_time=s.end_time,
                        location=s.location,
                        status=s.status.value,
                        window_count=win_counts.get(int(s.id), 0),
                        volunteer_count=vol_counts.get(int(s.id), 0),
                    )
                    for s in ordered_sessions
                    if s.id is not None
                ],
                linked_group_conversation_id=linked_conv,
            )

    # ------------------------------------------------------------------
    # 4.4 & 4.5 Attendance Reports
    # ------------------------------------------------------------------

    async def _build_activity_attendance_report(
        self,
        session: AsyncSession,
        *,
        activity: Activity,
        session_id: Optional[int] = None,
        session_date: Optional[date] = None,
        include_unscanned_window_id: Optional[int] = None,
        now_utc: datetime,
    ) -> ActivityAttendanceReportOut:
        assert activity.id is not None
        act_id = activity.id

        all_eligible_sessions = await get_eligible_sessions(
            session, act_id, include_cancelled=True, with_windows=True
        )
        eligible_sess_ids_all = {int(s.id) for s in all_eligible_sessions if s.id is not None}
        sessions_list = [
            s
            for s in all_eligible_sessions
            if (session_id is None or s.id == session_id)
            and (session_date is None or s.session_date == session_date)
        ]
        if session_id is not None and not sessions_list:
            raise NotFoundError(f"Session {session_id} not found for activity {act_id}")

        total_registered = int(
            (
                await session.exec(
                    select(func.count(ActivityRegistration.id)).where(
                        ActivityRegistration.activity_id == act_id,
                        ActivityRegistration.status == RegistrationStatus.REGISTERED,
                    )
                )
            ).one()
        )

        # Validate include_unscanned_window_id belongs to an eligible Host session for this activity
        unscanned_students: Optional[list[UnscannedStudentOut]] = None
        if include_unscanned_window_id is not None:
            win_check = (
                await session.exec(
                    select(AttendanceWindow.id).where(
                        AttendanceWindow.id == include_unscanned_window_id,
                        AttendanceWindow.session_id.in_(list(eligible_sess_ids_all))
                        if eligible_sess_ids_all
                        else sa.false(),
                    )
                )
            ).first()
            if win_check is None:
                raise NotFoundError(
                    f"Window {include_unscanned_window_id} not found for activity {act_id}"
                )

            unscanned_rows = (
                await session.exec(
                    select(Student.id, Student.student_id, User.name)
                    .select_from(ActivityRegistration)
                    .join(Student, Student.id == ActivityRegistration.student_id)
                    .join(User, User.id == Student.user_id)
                    .outerjoin(
                        AttendanceCheck,
                        sa.and_(
                            AttendanceCheck.student_id == Student.id,
                            AttendanceCheck.window_id == include_unscanned_window_id,
                            AttendanceCheck.matched_activity_id == act_id,
                            AttendanceCheck.is_valid == True,  # noqa: E712
                        ),
                    )
                    .where(
                        ActivityRegistration.activity_id == act_id,
                        ActivityRegistration.status == RegistrationStatus.REGISTERED,
                        AttendanceCheck.id.is_(None),
                    )
                    .order_by(Student.student_id.asc())
                    .limit(50)
                )
            ).all()
            unscanned_students = [
                UnscannedStudentOut(
                    student_id=int(sid),
                    student_number=snum,
                    name=uname,
                )
                for sid, snum, uname in unscanned_rows
                if sid is not None
            ]

        all_sess_ids = [int(s.id) for s in sessions_list if s.id is not None]
        all_win_ids = [
            int(w.id)
            for s in sessions_list
            for w in s.attendance_windows
            if w.id is not None
        ]

        # Batch window scan counts (scoped to matched_activity_id == act_id)
        win_scan_map: dict[int, int] = {}
        if all_win_ids:
            scan_rows = (
                await session.exec(
                    select(AttendanceCheck.window_id, func.count(AttendanceCheck.id))
                    .where(
                        AttendanceCheck.window_id.in_(all_win_ids),
                        AttendanceCheck.matched_activity_id == act_id,
                        AttendanceCheck.is_valid == True,  # noqa: E712
                    )
                    .group_by(AttendanceCheck.window_id)
                )
            ).all()
            win_scan_map = {int(wid): int(cnt) for wid, cnt in scan_rows}

        # Batch volunteers + volunteer scan counts per session
        vols_by_session: dict[int, list[SessionVolunteer]] = {}
        vol_scan_map: dict[int, int] = {}
        if all_sess_ids:
            vol_rows = list(
                (
                    await session.exec(
                        select(SessionVolunteer)
                        .options(
                            selectinload(SessionVolunteer.student).selectinload(Student.user)
                        )
                        .where(SessionVolunteer.session_id.in_(all_sess_ids))
                        .order_by(SessionVolunteer.created_at.asc(), SessionVolunteer.id.asc())
                    )
                ).all()
            )
            for v in vol_rows:
                vols_by_session.setdefault(v.session_id, []).append(v)
            vol_ids = [int(v.id) for v in vol_rows if v.id is not None]
            if vol_ids:
                vs_rows = (
                    await session.exec(
                        select(
                            VolunteerScanLog.session_volunteer_id,
                            func.count(VolunteerScanLog.id),
                        )
                        .where(VolunteerScanLog.session_volunteer_id.in_(vol_ids))
                        .group_by(VolunteerScanLog.session_volunteer_id)
                    )
                ).all()
                vol_scan_map = {int(vid): int(cnt) for vid, cnt in vs_rows}

        session_reports: list[AttendanceReportSessionOut] = []
        for act_sess in sessions_list:
            assert act_sess.id is not None
            windows = sorted(
                act_sess.attendance_windows,
                key=lambda w: (w.window_number, w.id or 0),
            )
            sess_win_ids = [int(w.id) for w in windows if w.id is not None]
            total_windows = len(sess_win_ids)

            if total_windows == 0:
                comp_stats = AttendanceCompletionStatsOut(
                    completed_all=0,
                    completed_partial=0,
                    completed_none=total_registered,
                )
            else:
                stu_win_rows = (
                    await session.exec(
                        select(
                            ActivityRegistration.student_id,
                            func.count(sa.distinct(AttendanceCheck.window_id)),
                        )
                        .select_from(ActivityRegistration)
                        .outerjoin(
                            AttendanceCheck,
                            sa.and_(
                                AttendanceCheck.student_id == ActivityRegistration.student_id,
                                AttendanceCheck.window_id.in_(sess_win_ids),
                                AttendanceCheck.matched_activity_id == act_id,
                                AttendanceCheck.is_valid == True,  # noqa: E712
                            ),
                        )
                        .where(
                            ActivityRegistration.activity_id == act_id,
                            ActivityRegistration.status == RegistrationStatus.REGISTERED,
                        )
                        .group_by(ActivityRegistration.student_id)
                    )
                ).all()
                comp_all = 0
                comp_partial = 0
                comp_none = 0
                for _, attended_cnt in stu_win_rows:
                    cnt = int(attended_cnt or 0)
                    if cnt >= total_windows:
                        comp_all += 1
                    elif cnt > 0:
                        comp_partial += 1
                    else:
                        comp_none += 1
                comp_stats = AttendanceCompletionStatsOut(
                    completed_all=comp_all,
                    completed_partial=comp_partial,
                    completed_none=comp_none,
                )

            win_outs: list[AttendanceReportWindowOut] = []
            for w in windows:
                assert w.id is not None
                opens = ensure_timezone_aware(w.opens_at)
                closes = ensure_timezone_aware(w.closes_at)
                assert opens is not None and closes is not None
                scanned = win_scan_map.get(w.id, 0)
                pct = round((scanned / total_registered * 100.0), 1) if total_registered > 0 else 0.0
                win_outs.append(
                    AttendanceReportWindowOut(
                        window_id=w.id,
                        window_number=w.window_number,
                        attendance_mode=w.attendance_mode.value,
                        opens_at=opens,
                        closes_at=closes,
                        is_active=bool(w.is_active and opens <= now_utc <= closes),
                        is_expired=bool(now_utc > closes),
                        total_scanned=scanned,
                        scan_percentage=pct,
                    )
                )

            vol_outs: list[AttendanceReportVolunteerOut] = []
            for v in vols_by_session.get(act_sess.id, []):
                if v.id is None or v.student is None or v.student.user is None:
                    continue
                vol_outs.append(
                    AttendanceReportVolunteerOut(
                        student_id=v.student_id,
                        university_id=v.student.student_id,
                        name=v.student.user.name,
                        is_active=v.is_active,
                        is_on_shift=v.is_on_shift,
                        total_scans=vol_scan_map.get(v.id, 0),
                    )
                )

            session_reports.append(
                AttendanceReportSessionOut(
                    session_id=act_sess.id,
                    session_number=act_sess.session_number,
                    session_date=act_sess.session_date,
                    location=act_sess.location,
                    start_time=act_sess.start_time,
                    end_time=act_sess.end_time,
                    status=act_sess.status.value,
                    total_windows=total_windows,
                    completion_stats=comp_stats,
                    windows=win_outs,
                    volunteers=vol_outs,
                )
            )

        return ActivityAttendanceReportOut(
            activity_id=act_id,
            org_id=activity.org_id,
            title=activity.title,
            status=_enum_str(activity.status),
            entry_mode=_enum_str(activity.entry_mode),
            total_registered=total_registered,
            sessions=session_reports,
            unscanned_students=unscanned_students,
        )

    async def get_activity_attendance_report(
        self,
        *,
        actor_id: str,
        activity_id: int,
        session_id: Optional[int] = None,
        session_date: Optional[date] = None,
        include_unscanned_window_id: Optional[int] = None,
    ) -> ActivityAttendanceReportOut:
        now_utc = datetime.now(timezone.utc)
        async with self._open_session() as session:
            actor = await self._load_active_actor(session, actor_id)
            await PermissionService.require(
                session, actor, POWER_PERSONAL_ASSISTANT_USE
            )
            activity = await session.get(Activity, activity_id)
            if activity is None:
                raise NotFoundError(f"Activity {activity_id} not found")
            await PermissionService.require(
                session, actor, POWER_ATTENDANCE_READ_STATS, resource=activity
            )
            return await self._build_activity_attendance_report(
                session,
                activity=activity,
                session_id=session_id,
                session_date=session_date,
                include_unscanned_window_id=include_unscanned_window_id,
                now_utc=now_utc,
            )

    async def get_org_attendance_report(
        self,
        *,
        actor_id: str,
        org_id: int,
        session_date: Optional[date] = None,
        activity_ids: Optional[Sequence[int]] = None,
    ) -> OrgAttendanceReportOut:
        if session_date is None and not activity_ids:
            raise ValidationError("At least one of session_date or activity_ids is required")

        now_utc = datetime.now(timezone.utc)
        async with self._open_session() as session:
            actor = await self._load_active_actor(session, actor_id)
            await PermissionService.require(
                session, actor, POWER_ATTENDANCE_READ_STATS, org_id=org_id
            )

            if activity_ids:
                unique_aids = list(dict.fromkeys(int(a) for a in activity_ids))
                if len(unique_aids) > 10:
                    raise ValidationError("At most 10 activity_ids may be queried at once")
                acts = list(
                    (
                        await session.exec(
                            select(Activity)
                            .where(Activity.id.in_(unique_aids))
                            .order_by(Activity.id.asc())
                        )
                    ).all()
                )
                for a in acts:
                    if a.org_id != org_id:
                        raise AuthorizationError(
                            "Requested activity does not belong to this organization"
                        )
                # Preserve requested ordering for existing activities
                by_id = {int(a.id): a for a in acts if a.id is not None}
                target_activities = [by_id[aid] for aid in unique_aids if aid in by_id]
            else:
                assert session_date is not None
                sess_exists = (
                    select(ActivitySession.id)
                    .where(
                        *_effective_session_predicates(),
                        ActivitySession.session_date == session_date,
                    )
                    .exists()
                )
                target_activities = list(
                    (
                        await session.exec(
                            select(Activity)
                            .where(
                                Activity.org_id == org_id,
                                Activity.status.notin_(
                                    (ActivityStatus.CANCELLED, ActivityStatus.ARCHIVED)
                                ),
                                sess_exists,
                            )
                            .order_by(Activity.start_date.asc(), Activity.id.asc())
                            .limit(20)
                        )
                    ).all()
                )

            reports: list[ActivityAttendanceReportOut] = []
            for act in target_activities:
                reports.append(
                    await self._build_activity_attendance_report(
                        session,
                        activity=act,
                        session_date=session_date,
                        now_utc=now_utc,
                    )
                )

            return OrgAttendanceReportOut(
                org_id=org_id,
                session_date=session_date,
                reports=reports,
            )

    # ------------------------------------------------------------------
    # 4.6 GET /ai-tools/v2/students/search
    # ------------------------------------------------------------------

    async def search_students(
        self,
        *,
        actor_id: str,
        query: str,
        limit: int = 10,
    ) -> StudentSearchOut:
        trimmed = query.strip()
        if not (2 <= len(trimmed) <= 100):
            raise ValidationError("Query must be between 2 and 100 characters")
        clamped_limit = max(1, min(20, limit))

        escaped = _escape_like(trimmed)
        prefix_pat = f"{escaped}%"
        contains_pat = f"%{escaped}%"

        rank_expr = sa.case(
            (Student.student_id.ilike(escaped, escape="\\"), 0),
            (Student.student_id.ilike(prefix_pat, escape="\\"), 1),
            (User.name.ilike(prefix_pat, escape="\\"), 2),
            else_=3,
        )

        async with self._open_session() as session:
            actor = await self._load_active_actor(session, actor_id)
            await PermissionService.require(
                session, actor, POWER_PERSONAL_ASSISTANT_USE
            )
            if actor.user_type != UserType.ADMIN:
                orgs = await PermissionService.list_authorized_organizations(
                    session, actor
                )
                has_search_power = any(
                    (
                        POWER_VOLUNTEER_MANAGE in o.powers
                        or POWER_REGISTRATION_REVIEW in o.powers
                        or o.can_manage_members
                    )
                    for o in orgs
                )
                if not has_search_power:
                    raise AuthorizationError(
                        "Student search requires volunteer.manage or registration.review permission"
                    )

            rows = list(
                (
                    await session.exec(
                        select(Student)
                        .options(selectinload(Student.user))
                        .join(User, Student.user_id == User.id)
                        .where(
                            User.is_active == True,  # noqa: E712
                            sa.or_(
                                User.name.ilike(contains_pat, escape="\\"),
                                Student.student_id.ilike(contains_pat, escape="\\"),
                            ),
                        )
                        .order_by(rank_expr.asc(), User.name.asc(), Student.id.asc())
                        .limit(clamped_limit)
                    )
                ).all()
            )

            items = [
                StudentSearchItemOut(
                    student_id=int(s.id),
                    university_id=s.student_id,
                    name=s.user.name,
                    department=s.department.value,
                    year=s.year,
                )
                for s in rows
                if s.id is not None and s.user is not None
            ]
            return StudentSearchOut(query=trimmed, results=items, total=len(items))

    # ------------------------------------------------------------------
    # V3-M2 3.1 GET /ai-tools/v2/orgs/{org_id}/groups
    # ------------------------------------------------------------------

    async def list_org_groups(
        self,
        *,
        actor_id: str,
        org_id: int,
        limit: int = 25,
    ) -> OrgGroupsListOut:
        """List active org groups enriched outside DB TX with live Messaging role/membership."""
        clamped_limit = max(1, min(50, limit))

        # Phase 1: short read DB TX closed BEFORE any Messaging HTTP calls!
        async with self._open_session() as session:
            actor = await self._load_active_actor(session, actor_id)
            await PermissionService.require(
                session,
                actor,
                POWER_ACTIVITY_READ_INTERNAL,
                org_id=org_id,
            )
            has_notice_power = await PermissionService.can(
                session, actor, POWER_GROUP_NOTICE_SEND, org_id=org_id
            )
            has_assistant_power = await PermissionService.can(
                session, actor, POWER_GROUP_ASSISTANT_MANAGE, org_id=org_id
            )

            group_rows = list(
                (
                    await session.exec(
                        select(MessagingGroup)
                        .where(
                            MessagingGroup.org_id == org_id,
                            MessagingGroup.status == "active",
                            MessagingGroup.conversation_id.is_not(None),
                        )
                        .order_by(MessagingGroup.created_at.desc(), MessagingGroup.id.desc())
                        .limit(clamped_limit)
                    )
                ).all()
            )
            if not group_rows:
                return OrgGroupsListOut(org_id=org_id, groups=[])

            gids = [g.id for g in group_rows]
            link_rows = (
                await session.exec(
                    select(
                        MessagingGroupActivity.group_id,
                        MessagingGroupActivity.activity_id,
                    )
                    .where(MessagingGroupActivity.group_id.in_(gids))
                    .order_by(
                        MessagingGroupActivity.created_at.asc(),
                        MessagingGroupActivity.activity_id.asc(),
                    )
                )
            ).all()
            linked_map: dict[uuid.UUID, list[int]] = defaultdict(list)
            all_linked_aids: set[int] = set()
            for gid, aid in link_rows:
                aid_int = int(aid)
                linked_map[gid].append(aid_int)
                all_linked_aids.add(aid_int)

            now_utc = datetime.now(timezone.utc)
            activities_by_id: dict[int, tuple[str, Any, Optional[datetime], Optional[datetime]]] = {}
            if all_linked_aids:
                act_meta_rows = (
                    await session.exec(
                        select(
                            Activity.id,
                            Activity.title,
                            Activity.status,
                            Activity.end_date,
                            Activity.updated_at,
                        ).where(Activity.id.in_(list(all_linked_aids)))
                    )
                ).all()
                for a_id, a_title, a_status, a_end, a_upd in act_meta_rows:
                    if a_id is not None:
                        activities_by_id[int(a_id)] = (a_title, a_status, a_end, a_upd)

            group_snaps = []
            for g in group_rows:
                if g.conversation_id is None:
                    continue
                l_ids = list(linked_map.get(g.id, []))
                primary_aid = l_ids[0] if l_ids else None
                group_kind: Literal["org", "activity"] = (
                    "activity" if primary_aid is not None else "org"
                )
                act_title = (
                    activities_by_id[primary_aid][0]
                    if primary_aid is not None and primary_aid in activities_by_id
                    else None
                )
                is_recent = False
                if group_kind == "activity":
                    for aid_item in l_ids:
                        meta = activities_by_id.get(aid_item)
                        if meta is not None and is_activity_recent_for_group(
                            status=meta[1],
                            end_date=meta[2],
                            updated_at=meta[3],
                            now_utc=now_utc,
                        ):
                            is_recent = True
                            break
                group_snaps.append(
                    SimpleNamespace(
                        group_id=str(g.id),
                        conversation_id=str(g.conversation_id),
                        name=g.name,
                        assistant_enabled=bool(g.assistant_enabled),
                        linked_activity_ids=l_ids,
                        group_kind=group_kind,
                        activity_title=act_title,
                        is_recent_activity_group=is_recent,
                        created_at=ensure_timezone_aware(g.created_at),
                    )
                )

        if self._engine is None:
            raise ServiceUnavailableError("Messaging service temporarily unavailable")

        # Phase 2: bounded Messaging fan-out OUTSIDE DB TX (Semaphore(5), 3s/group, 10s total)
        member_map = await _fetch_conversation_members_bounded(
            self._engine,
            [g.conversation_id for g in group_snaps],
        )

        summaries: list[OrgGroupSummaryOut] = []
        failed_count = 0
        for g in group_snaps:
            members, err_kind = member_map.get(g.conversation_id, (None, "unavailable"))
            if err_kind == "not_found":
                # Upstream conversation deleted/archived -> omit row
                continue
            primary_aid = g.linked_activity_ids[0] if g.linked_activity_ids else None
            if err_kind is not None or members is None:
                failed_count += 1
                summaries.append(
                    OrgGroupSummaryOut(
                        group_id=g.group_id,
                        conversation_id=g.conversation_id,
                        name=g.name,
                        activity_id=primary_aid,
                        assistant_enabled=g.assistant_enabled,
                        linked_activity_ids=g.linked_activity_ids,
                        member_count=None,
                        caller_is_member=False,
                        caller_role=None,
                        can_post_notice=False,
                        can_manage_assistant=False,
                        membership_lookup_failed=True,
                        group_kind=g.group_kind,
                        activity_title=g.activity_title,
                        is_recent_activity_group=g.is_recent_activity_group,
                        created_at=g.created_at,
                    )
                )
                continue

            caller_member = next(
                (m for m in members if m.kind == "human" and m.sub == actor_id),
                None,
            )
            caller_is_member = caller_member is not None
            caller_role = (
                ("manager" if caller_member.role == "manager" else "member")
                if caller_member is not None
                else None
            )
            human_count = sum(1 for m in members if m.kind == "human")
            # Privacy rule: null headcount for non-member organizers
            visible_member_count = human_count if caller_is_member else None
            can_post_notice = (caller_role == "manager") and has_notice_power
            can_manage_assistant = (
                g.assistant_enabled
                and caller_is_member
                and ((caller_role == "manager") or has_assistant_power)
            )
            summaries.append(
                OrgGroupSummaryOut(
                    group_id=g.group_id,
                    conversation_id=g.conversation_id,
                    name=g.name,
                    activity_id=primary_aid,
                    assistant_enabled=g.assistant_enabled,
                    linked_activity_ids=g.linked_activity_ids,
                    member_count=visible_member_count,
                    caller_is_member=caller_is_member,
                    caller_role=caller_role,
                    can_post_notice=can_post_notice,
                    can_manage_assistant=can_manage_assistant,
                    membership_lookup_failed=False,
                    group_kind=g.group_kind,
                    activity_title=g.activity_title,
                    is_recent_activity_group=g.is_recent_activity_group,
                    created_at=g.created_at,
                )
            )

        if group_snaps and failed_count == len(group_snaps):
            raise ServiceUnavailableError("Messaging service temporarily unavailable")

        return OrgGroupsListOut(org_id=org_id, groups=summaries)

    # ------------------------------------------------------------------
    # V3-M2 3.2 - 3.4 Org Members, Power Audit & Power Catalog
    # ------------------------------------------------------------------

    async def list_org_members(
        self,
        *,
        actor_id: str,
        org_id: int,
    ) -> OrgMemberListResponse:
        async with self._open_session() as session:
            actor = await self._load_active_actor(session, actor_id)
            if not await PermissionService.can_view_org_team(session, actor, org_id):
                raise AuthorizationError(
                    "Only the organization President, Acting President, or org-owning Admin can view org members"
                )
            return await org_member_service.list_org_members(session, org_id, actor)

    async def get_org_power_audit(
        self,
        *,
        actor_id: str,
        org_id: int,
        student_id: Optional[int] = None,
        limit: int = 20,
    ) -> OrgPowerAuditResponse:
        clamped_limit = max(1, min(50, limit))
        async with self._open_session() as session:
            actor = await self._load_active_actor(session, actor_id)
            if not await PermissionService.can_view_org_team(session, actor, org_id):
                raise AuthorizationError(
                    "Only the organization President, Acting President, or org-owning Admin can view power audit"
                )
            return await org_member_service.list_org_power_audit(
                session,
                org_id,
                student_id=student_id,
                limit=clamped_limit,
            )

    async def get_power_catalog(
        self,
        *,
        actor_id: str,
    ) -> PowerCatalogResponse:
        async with self._open_session() as session:
            actor = await self._load_active_actor(session, actor_id)
            await PermissionService.require(
                session, actor, POWER_PERSONAL_ASSISTANT_USE
            )
            return org_member_service.get_power_catalog()

    # ------------------------------------------------------------------
    # 4.7 POST /ai-tools/v2/proposals/validate (Two-Phase Dry-Run)
    # ------------------------------------------------------------------

    async def validate_proposal(
        self,
        *,
        actor_id: str,
        request: ValidateProposalInput,
    ) -> ValidateProposalOut:
        # Phase A: strictly PostgreSQL READ ONLY transaction (closed BEFORE any HTTP!)
        async with self._open_session() as session:
            try:
                await session.execute(sa.text("SET TRANSACTION READ ONLY"))
                actor = await self._load_active_actor(session, actor_id)
                phase_a = await validate_proposal_phase_a_in_readonly_tx(
                    session,
                    actor=actor,
                    request=request,
                )
                if session.new or session.dirty or session.deleted:
                    raise RuntimeError("Read-only proposal validation dirtied the session")
            finally:
                await session.rollback()

        # Phase B: external Messaging & AI Engine HTTP outside any DB transaction!
        return await run_validate_proposal_phase_b(
            phase_a=phase_a,
            engine_client=self._engine,
            ai_client=self._ai,
        )

    # ------------------------------------------------------------------
    # V3 Slice 1: Read-Only Scheduled Actions (`/ai-tools/v2/orgs/{id}/scheduled-actions*`)
    # ------------------------------------------------------------------

    async def list_scheduled_actions(
        self,
        *,
        actor_id: str,
        org_id: int,
        status: Optional[str] = None,
        activity_id: Optional[int] = None,
        limit: int = 50,
    ) -> ScheduledActionsListOut:
        from app.services.scheduled_action_service import ScheduledActionService

        svc = ScheduledActionService(session_maker=self._session_maker_override)
        return await svc.list_for_ai_tools(
            actor_id=actor_id,
            org_id=org_id,
            status_filter=status,
            activity_id=activity_id,
            limit=limit,
        )

    async def get_scheduled_action(
        self,
        *,
        actor_id: str,
        org_id: int,
        scheduled_action_id: str,
    ) -> Optional[ScheduledActionDetailOut]:
        from app.services.scheduled_action_service import ScheduledActionService

        svc = ScheduledActionService(session_maker=self._session_maker_override)
        return await svc.get_for_ai_tools(
            actor_id=actor_id,
            org_id=org_id,
            scheduled_action_id=scheduled_action_id,
        )
