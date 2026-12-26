"""Read-only proposal dry-run validator and single-TX atomic action executor (`C6` + `C7` + `C10`).

Invariants:
    - `validate_proposal_in_readonly_tx` runs inside a PostgreSQL `READ ONLY` transaction
      and NEVER mutates any table.
    - `execute_approved_proposal` verifies canonical SHA-256 `content_hash` (`C7`),
      re-checks `PermissionService` (`C6`), locks target activities in ascending ID order,
      verifies optimistic `expected_version`, inserts `ai_approval_receipts` (`C10`), and
      commits ALL 1..10 typed actions atomically in ONE PostgreSQL transaction.
    - Zero Redis, APScheduler, Messaging Engine, or AI Engine side effects run inside the
      database transaction; all side effects are returned as `PostCommitEffect` objects to
      execute AFTER commit.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta, timezone
import hmac
from types import SimpleNamespace
from typing import Any, Callable, Optional, Sequence
import uuid

from pydantic import ValidationError as PydanticValidationError
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import selectinload
from sqlmodel import col, func, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.constants import ATTENDANCE_EARLY_OPENING_MINUTES
from app.exceptions import AuthorizationError, ValidationError
from app.models.activity import Activity
from app.models.activity_registration import ActivityRegistration
from app.models.activity_session import ActivitySession
from app.models.attendance_window import AttendanceWindow
from app.models.enums import (
    ActivityEntryMode,
    ActivityStatus,
    AttendanceMode,
    RegistrationStatus,
    SessionStatus,
    WaitlistStatus,
)
from app.models.messaging import AIApprovalReceipt
from app.models.organization import Organization
from app.models.registration_waitlist import RegistrationWaitlist
from app.models.session_volunteer import SessionVolunteer
from app.models.student import Student
from app.models.user import User
from app.schemas.ai_tools_v2 import (
    ActivateAttendanceWindowAction,
    AddSessionAction,
    AssignSessionVolunteersAction,
    CreateActivityBundleAction,
    CreateAttendanceWindowAction,
    DeactivateAttendanceWindowAction,
    DeleteSessionAction,
    ExtendAttendanceWindowAction,
    HydratedActivityOut,
    HydratedEntitiesOut,
    HydratedSessionOut,
    ProposalExecutionResultOut,
    ProposalValidationErrorItem,
    ProposalVariant,
    PublishActivityAction,
    RemoveSessionVolunteerAction,
    StudentSearchItemOut,
    UpdateActivityAction,
    UpdateSessionAction,
    V2Action,
    ValidateProposalInput,
    ValidateProposalOut,
    build_receipt_idempotency_key,
    compute_activity_version,
    compute_proposal_content_hash,
    validate_questionnaire_schema,
)
from app.services.activity_service import ActivityService
from app.services.activity_cluster_service import (
    get_eligible_sessions,
    resolve_host_id,
    sync_cluster_redis_caches,
)
from app.services.attendance_service import AttendanceService
from app.services.permission_service import (
    POWER_ACTIVITY_CREATE,
    POWER_ACTIVITY_EDIT,
    POWER_ACTIVITY_PUBLISH,
    POWER_ATTENDANCE_MANAGE,
    POWER_PERSONAL_ASSISTANT_USE,
    POWER_VOLUNTEER_MANAGE,
    PermissionService,
)
from app.utils.datetime_utils import ensure_timezone_aware


def required_power_for_action(action: V2Action) -> str:
    """Map a typed V2 action to its mandatory C6 PermissionService power."""
    if isinstance(action, CreateActivityBundleAction):
        return POWER_ACTIVITY_CREATE
    if isinstance(
        action,
        (UpdateActivityAction, AddSessionAction, UpdateSessionAction, DeleteSessionAction),
    ):
        return POWER_ACTIVITY_EDIT
    if isinstance(action, PublishActivityAction):
        return POWER_ACTIVITY_PUBLISH
    if isinstance(
        action,
        (
            CreateAttendanceWindowAction,
            ExtendAttendanceWindowAction,
            ActivateAttendanceWindowAction,
            DeactivateAttendanceWindowAction,
        ),
    ):
        return POWER_ATTENDANCE_MANAGE
    if isinstance(action, (AssignSessionVolunteersAction, RemoveSessionVolunteerAction)):
        return POWER_VOLUNTEER_MANAGE
    raise ValueError(f"Unsupported action type: {type(action).__name__}")


@dataclass(frozen=True)
class PostCommitActivityEffect:
    """Deferred Redis / APScheduler / Messaging / AI conflict-recheck side effect."""

    activity_id: int
    kind: str  # "published" | "live_updated"
    reason: str
    create_group: bool = False
    reschedule_priority: bool = False
    cancel_priority: bool = False
    reschedule_block_consumption: bool = False
    title: str = ""
    description: Optional[str] = None
    org_id: int = 0
    entry_mode: str = "REGISTERED"
    start_date: Optional[datetime] = None
    registration_close: Optional[datetime] = None
    is_priority_activity: bool = False


@dataclass
class ProposalExecutionOutcome:
    """Committed Core execution result + authoritative receipt."""

    receipt: AIApprovalReceipt
    execution_result: ProposalExecutionResultOut
    idempotent_replay: bool = False
    post_commit_effects: list[PostCommitActivityEffect] = field(default_factory=list)


class ProposalExecutionError(Exception):
    """Structured terminal or conflict failure during proposal execution."""

    def __init__(
        self,
        *,
        status_code: int,
        code: str,
        message: str,
        record_failed_receipt: bool = True,
        receipt: Optional[AIApprovalReceipt] = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.record_failed_receipt = record_failed_receipt
        self.receipt = receipt


def _clone_activity_in_memory(activity: Activity) -> SimpleNamespace:
    return SimpleNamespace(
        id=activity.id,
        parent_activity_id=activity.parent_activity_id,
        role_label=activity.role_label,
        org_id=activity.org_id,
        created_by=activity.created_by,
        title=activity.title,
        description=activity.description,
        category=activity.category,
        type=activity.type,
        entry_mode=activity.entry_mode,
        registration_mode=activity.registration_mode,
        team_size_min=activity.team_size_min,
        team_size_max=activity.team_size_max,
        max_teams=activity.max_teams,
        max_waitlisted_teams=activity.max_waitlisted_teams,
        team_grace_seconds=activity.team_grace_seconds,
        max_participants=activity.max_participants,
        has_waitlist=activity.has_waitlist,
        waitlist_max=activity.waitlist_max,
        requires_approval=activity.requires_approval,
        questionnaire_schema=dict(activity.questionnaire_schema or {}),
        reviewer_emails=list(activity.reviewer_emails or []),
        registration_open=activity.registration_open,
        registration_close=activity.registration_close,
        start_date=activity.start_date,
        end_date=activity.end_date,
        status=activity.status,
        priority_departments=list(activity.priority_departments or []),
        priority_academic_levels=list(activity.priority_academic_levels or []),
        priority_finalized_at=activity.priority_finalized_at,
        required_platform_for_competition=activity.required_platform_for_competition,
        member_invite_token=activity.member_invite_token,
        is_priority_activity=bool(
            activity.priority_departments or activity.priority_academic_levels
        ),
    )


def _validate_window_times(
    *,
    activity_entry_mode: ActivityEntryMode,
    session_date: date,
    session_start: datetime,
    session_end: datetime,
    attendance_mode: AttendanceMode,
    is_live: bool,
    duration_minutes: Optional[int],
    opens_at: Optional[datetime],
    closes_at: Optional[datetime],
    now_utc: datetime,
) -> tuple[datetime, datetime]:
    """Validate attendance window creation guardrails matching `AttendanceService.create_window`."""
    if activity_entry_mode == ActivityEntryMode.WALK_IN and attendance_mode != AttendanceMode.VOLUNTEER:
        raise ValidationError(
            "Walk-in activities require volunteer attendance windows.",
            details={"code": "walk_in_requires_volunteer", "field": "attendance_mode"},
        )

    sess_start = ensure_timezone_aware(session_start)
    sess_end = ensure_timezone_aware(session_end)
    assert sess_start is not None and sess_end is not None

    if is_live:
        assert duration_minutes is not None
        eff_open = now_utc
        eff_close = now_utc + timedelta(minutes=duration_minutes)

        if eff_open.date() != session_date:
            raise ValidationError(
                f"Cannot create live window. Current date ({eff_open.date()}) does not match session date ({session_date}).",
                details={"code": "window_outside_session", "field": "is_live"},
            )
        if eff_open < sess_start - timedelta(minutes=ATTENDANCE_EARLY_OPENING_MINUTES):
            raise ValidationError(
                f"Cannot create live window more than {ATTENDANCE_EARLY_OPENING_MINUTES} minutes before session start.",
                details={"code": "window_outside_session", "field": "is_live"},
            )
        if eff_close > sess_end + timedelta(hours=1):
            raise ValidationError(
                "Cannot create live window closing more than 1 hour after session end.",
                details={"code": "window_outside_session", "field": "duration_minutes"},
            )
        return eff_open, eff_close

    assert opens_at is not None and closes_at is not None
    eff_open = ensure_timezone_aware(opens_at)
    eff_close = ensure_timezone_aware(closes_at)
    assert eff_open is not None and eff_close is not None

    if eff_close <= eff_open:
        raise ValidationError(
            "Window close time must be after open time.",
            details={"code": "invalid_window_range", "field": "closes_at"},
        )
    if eff_close - eff_open > timedelta(hours=24):
        raise ValidationError(
            "Window duration cannot exceed 24 hours.",
            details={"code": "invalid_window_range", "field": "closes_at"},
        )
    if eff_open.date() != session_date:
        raise ValidationError(
            f"Window start date ({eff_open.date()}) must match session date ({session_date}).",
            details={"code": "window_outside_session", "field": "opens_at"},
        )
    if eff_close.date() != session_date:
        raise ValidationError(
            f"Window end date ({eff_close.date()}) must match session date ({session_date}).",
            details={"code": "window_outside_session", "field": "closes_at"},
        )
    if eff_open < sess_start - timedelta(minutes=ATTENDANCE_EARLY_OPENING_MINUTES):
        raise ValidationError(
            f"Window cannot open more than {ATTENDANCE_EARLY_OPENING_MINUTES} minutes before session start.",
            details={"code": "window_outside_session", "field": "opens_at"},
        )
    if eff_close > sess_end:
        raise ValidationError(
            "Window cannot close after session end.",
            details={"code": "window_outside_session", "field": "closes_at"},
        )
    return eff_open, eff_close


def _check_window_overlap(
    windows: Sequence[Any],
    *,
    opens_at: datetime,
    closes_at: datetime,
    exclude_window_id: Optional[int] = None,
) -> Optional[Any]:
    for win in windows:
        if exclude_window_id is not None and win.id == exclude_window_id:
            continue
        w_open = ensure_timezone_aware(win.opens_at)
        w_close = ensure_timezone_aware(win.closes_at)
        assert w_open is not None and w_close is not None
        if w_open < closes_at and w_close > opens_at:
            return win
    return None


def _validate_existing_windows_fit_session(
    windows: Sequence[Any],
    *,
    session_date: date,
    session_start: datetime,
    session_end: datetime,
) -> None:
    """Ensure existing attendance windows remain within updated session date/time bounds."""
    sess_start = ensure_timezone_aware(session_start)
    sess_end = ensure_timezone_aware(session_end)
    assert sess_start is not None and sess_end is not None
    earliest_open = sess_start - timedelta(minutes=ATTENDANCE_EARLY_OPENING_MINUTES)
    latest_close = sess_end + timedelta(hours=1)
    for win in windows:
        w_open = ensure_timezone_aware(win.opens_at)
        w_close = ensure_timezone_aware(win.closes_at)
        assert w_open is not None and w_close is not None
        if (
            w_open.date() != session_date
            or w_open < earliest_open
            or w_close > latest_close
        ):
            raise ValidationError(
                f"Cannot update session: existing attendance Window #{win.window_number} "
                f"would fall outside the updated session bounds.",
                details={"code": "window_outside_session", "field": "session"},
            )


def _validate_extended_window_bounds(
    *,
    session_end: datetime,
    window_open: datetime,
    new_close: datetime,
) -> None:
    """Ensure an extended attendance window remains within session end + 1h grace and 24h cap."""
    sess_end = ensure_timezone_aware(session_end)
    w_open = ensure_timezone_aware(window_open)
    assert sess_end is not None and w_open is not None
    if new_close - w_open > timedelta(hours=24):
        raise ValidationError(
            "Extended window duration cannot exceed 24 hours.",
            details={"code": "invalid_window_range", "field": "additional_minutes"},
        )
    if new_close > sess_end + timedelta(hours=1):
        raise ValidationError(
            "Cannot extend attendance window beyond 1 hour after session end.",
            details={"code": "window_outside_session", "field": "additional_minutes"},
        )


def _simulate_activity_patch_in_memory(
    *,
    virtual_act: SimpleNamespace,
    request: Any,
    virtual_sessions: Sequence[Any],
    active_reg_count: int,
    current_waitlist_count: int,
    now_utc: datetime,
) -> None:
    """Validate and apply an `ActivityUpdateRequest` onto a virtual in-memory activity copy."""
    if virtual_act.registration_mode == "TEAM":
        raise ValidationError(
            "Team registration activities are not supported in V2.",
            details={"code": "team_mode_unsupported"},
        )
    if virtual_act.status in (
        ActivityStatus.COMPLETED,
        ActivityStatus.CANCELLED,
        ActivityStatus.ARCHIVED,
    ):
        raise ValidationError(
            f"Activities with status '{virtual_act.status.value}' cannot be edited.",
            details={"code": "activity_not_editable"},
        )

    updates = request.model_dump(exclude_unset=True)
    is_live = virtual_act.status in (ActivityStatus.PUBLISHED, ActivityStatus.ACTIVE)

    if is_live:
        reg_open_aware = ensure_timezone_aware(virtual_act.registration_open)
        reg_has_opened = reg_open_aware is None or reg_open_aware <= now_utc

        if "type" in updates and updates["type"] != virtual_act.type:
            raise ValidationError(
                "Cannot change activity type after publishing.",
                details={"code": "field_immutable_live", "field": "type"},
            )
        if "entry_mode" in updates and updates["entry_mode"] != virtual_act.entry_mode:
            raise ValidationError(
                "Cannot change entry_mode after publishing.",
                details={"code": "field_immutable_live", "field": "entry_mode"},
            )

        def _norm_levels(vals: object) -> list[str]:
            if not vals:
                return []
            return [v.value if hasattr(v, "value") else str(v) for v in vals]  # type: ignore[union-attr]

        guarded: list[tuple[str, bool]] = []
        if "requires_approval" in updates:
            guarded.append(
                ("requires_approval", bool(updates["requires_approval"]) != bool(virtual_act.requires_approval))
            )
        if "questionnaire_schema" in updates:
            new_qs = validate_questionnaire_schema(updates["questionnaire_schema"])
            try:
                cur_qs: Any = validate_questionnaire_schema(virtual_act.questionnaire_schema)
            except ValueError:
                cur_qs = virtual_act.questionnaire_schema
            guarded.append(("questionnaire_schema", new_qs != cur_qs))
        if "priority_departments" in updates:
            guarded.append(
                (
                    "priority_departments",
                    list(updates["priority_departments"] or []) != list(virtual_act.priority_departments or []),
                )
            )
        if "priority_academic_levels" in updates:
            guarded.append(
                (
                    "priority_academic_levels",
                    _norm_levels(updates["priority_academic_levels"])
                    != _norm_levels(virtual_act.priority_academic_levels),
                )
            )
        if "registration_open" in updates:
            guarded.append(
                (
                    "registration_open",
                    ensure_timezone_aware(updates["registration_open"]) != reg_open_aware,
                )
            )
        for fname, changed in guarded:
            if changed and (
                active_reg_count > 0 or reg_has_opened or virtual_act.priority_finalized_at is not None
            ):
                raise ValidationError(
                    f"Cannot modify '{fname}' after registration has opened or registrations exist.",
                    details={"code": "field_immutable_live", "field": fname},
                )

        if (
            "required_platform_for_competition" in updates
            and updates["required_platform_for_competition"]
            != virtual_act.required_platform_for_competition
            and active_reg_count > 0
        ):
            raise ValidationError(
                "Cannot change required_platform_for_competition once registrations exist.",
                details={"code": "field_immutable_live", "field": "required_platform_for_competition"},
            )

        if "max_participants" in updates:
            new_max = updates["max_participants"]
            if new_max is not None and new_max < active_reg_count:
                raise ValidationError(
                    f"Cannot reduce max_participants ({new_max}) below active registration count ({active_reg_count}).",
                    details={"code": "capacity_below_registered", "field": "max_participants"},
                )

        if "has_waitlist" in updates and updates["has_waitlist"] is False and current_waitlist_count > 0:
            raise ValidationError(
                f"Cannot disable waitlist while {current_waitlist_count} student(s) are waiting.",
                details={"code": "waitlist_non_empty", "field": "has_waitlist"},
            )

        if "waitlist_max" in updates:
            new_wl = updates["waitlist_max"]
            if new_wl is not None and new_wl < current_waitlist_count:
                raise ValidationError(
                    f"Cannot reduce waitlist_max ({new_wl}) below current waitlist count ({current_waitlist_count}).",
                    details={"code": "waitlist_below_current", "field": "waitlist_max"},
                )

        if "registration_close" in updates:
            new_close = ensure_timezone_aware(updates["registration_close"])
            old_close = ensure_timezone_aware(virtual_act.registration_close)
            if new_close != old_close:
                if virtual_act.is_priority_activity and virtual_act.priority_finalized_at is not None:
                    raise ValidationError(
                        "Cannot change registration_close after priority allocation has finalized.",
                        details={"code": "priority_finalized", "field": "registration_close"},
                    )
                if new_close is not None and new_close <= now_utc:
                    raise ValidationError(
                        "registration_close must be in the future for published/active activities.",
                        details={"code": "registration_close_in_past", "field": "registration_close"},
                    )

    for key, value in updates.items():
        if key == "priority_academic_levels":
            setattr(
                virtual_act,
                key,
                [lv.value if hasattr(lv, "value") else lv for lv in (value or [])],
            )
        elif key in ("priority_departments", "reviewer_emails"):
            setattr(virtual_act, key, list(value or []))
        elif key == "questionnaire_schema":
            setattr(virtual_act, key, validate_questionnaire_schema(value))
        else:
            setattr(virtual_act, key, value)

    if (
        "has_waitlist" in updates
        and updates["has_waitlist"] is False
        and "waitlist_max" not in updates
    ):
        virtual_act.waitlist_max = None

    virtual_act.is_priority_activity = bool(
        virtual_act.priority_departments or virtual_act.priority_academic_levels
    )

    non_cancelled = [s for s in virtual_sessions if s.status != SessionStatus.CANCELLED]
    earliest = min((ensure_timezone_aware(s.start_time) for s in non_cancelled), default=None)
    ActivityService.validate_v2_activity_invariants(
        virtual_act,  # type: ignore[arg-type]
        earliest_session_start=earliest,
        validate_questionnaire=("questionnaire_schema" in updates),
    )


# ------------------------------------------------------------------
# Strictly Read-Only Dry-Run Proposal Validator
# ------------------------------------------------------------------


async def validate_proposal_in_readonly_tx(
    session: AsyncSession,
    *,
    actor: User,
    request: ValidateProposalInput,
) -> ValidateProposalOut:
    """Validate a candidate V2 proposal strictly read-only (zero DB mutations; caller rolls back)."""
    if not await PermissionService.can(session, actor, POWER_PERSONAL_ASSISTANT_USE):
        raise AuthorizationError("Actor does not hold personal_assistant.use permission")

    for action in request.actions:
        power = required_power_for_action(action)
        if not await PermissionService.can(session, actor, power, org_id=request.org_id):
            raise AuthorizationError(f"Actor lacks '{power}' for organization {request.org_id}")

    now_utc = datetime.now(timezone.utc)
    errors: list[ProposalValidationErrorItem] = []
    warnings: list[str] = []
    publish_blockers: list[str] = []
    expected_versions: dict[str, str] = {}
    hydrated_activities: dict[int, HydratedActivityOut] = {}
    hydrated_sessions: dict[int, HydratedSessionOut] = {}
    hydrated_students: dict[int, StudentSearchItemOut] = {}

    # In-memory virtual state for multi-action bundle simulation
    virtual_activities: dict[int, SimpleNamespace] = {}
    virtual_sessions_by_act: dict[int, list[SimpleNamespace]] = {}
    virtual_windows_by_session: dict[int, list[SimpleNamespace]] = {}
    virtual_volunteers_by_session: dict[int, set[int]] = {}
    initial_version_by_act: dict[int, str] = {}

    async def _load_activity_state(
        act_id: int,
        *,
        track_expected_version: bool = False,
    ) -> Optional[SimpleNamespace]:
        if act_id in virtual_activities:
            if track_expected_version:
                expected_versions[str(act_id)] = initial_version_by_act[act_id]
            return virtual_activities[act_id]
        act = await session.get(Activity, act_id)
        if act is None:
            return None
        if act.org_id != request.org_id:
            raise AuthorizationError("Referenced activity belongs to another organization")
        sess_rows = await get_eligible_sessions(
            session, act_id, include_cancelled=True
        )
        ver = compute_activity_version(act, sess_rows)
        initial_version_by_act[act_id] = ver
        if track_expected_version:
            expected_versions[str(act_id)] = ver
        hydrated_activities[act_id] = HydratedActivityOut(
            id=act_id,
            title=act.title,
            status=act.status.value,
        )
        virtual_activities[act_id] = _clone_activity_in_memory(act)
        virtual_sessions_by_act[act_id] = [
            SimpleNamespace(
                id=s.id,
                activity_id=s.activity_id,
                session_number=s.session_number,
                session_date=s.session_date,
                start_time=ensure_timezone_aware(s.start_time),
                end_time=ensure_timezone_aware(s.end_time),
                location=s.location,
                status=s.status,
            )
            for s in sess_rows
        ]
        return virtual_activities[act_id]

    async def _load_session_windows(sess_id: int) -> list[SimpleNamespace]:
        if sess_id not in virtual_windows_by_session:
            rows = (
                await session.exec(
                    select(AttendanceWindow)
                    .where(AttendanceWindow.session_id == sess_id)
                    .order_by(AttendanceWindow.window_number.asc(), AttendanceWindow.id.asc())
                )
            ).all()
            virtual_windows_by_session[sess_id] = [
                SimpleNamespace(
                    id=w.id,
                    session_id=w.session_id,
                    window_number=w.window_number,
                    opens_at=ensure_timezone_aware(w.opens_at),
                    closes_at=ensure_timezone_aware(w.closes_at),
                    is_active=w.is_active,
                    attendance_mode=w.attendance_mode,
                )
                for w in rows
            ]
        return virtual_windows_by_session[sess_id]

    async def _load_session_volunteers(sess_id: int) -> set[int]:
        if sess_id not in virtual_volunteers_by_session:
            rows = (
                await session.exec(
                    select(SessionVolunteer.student_id).where(
                        SessionVolunteer.session_id == sess_id,
                        SessionVolunteer.is_active == True,  # noqa: E712
                    )
                )
            ).all()
            virtual_volunteers_by_session[sess_id] = {int(sid) for sid in rows}
        return virtual_volunteers_by_session[sess_id]

    def _hydrate_sess(sess_ns: SimpleNamespace) -> None:
        if sess_ns.id is not None:
            hydrated_sessions[int(sess_ns.id)] = HydratedSessionOut(
                id=int(sess_ns.id),
                activity_id=int(sess_ns.activity_id),
                session_number=int(sess_ns.session_number),
                session_date=sess_ns.session_date,
                start_time=sess_ns.start_time,
                end_time=sess_ns.end_time,
                location=sess_ns.location,
            )

    def _add_val_err(idx: int, exc: ValidationError, default_code: str = "validation_failed") -> None:
        details = exc.details or {}
        errors.append(
            ProposalValidationErrorItem(
                action_index=idx,
                field=details.get("field"),
                code=str(details.get("code") or default_code),
                message=exc.message,
            )
        )

    is_create_bundle = isinstance(request.actions[0], CreateActivityBundleAction)

    for idx, action in enumerate(request.actions):
        if isinstance(action, CreateActivityBundleAction):
            if action.cloned_from_activity_id is not None:
                src = await session.get(Activity, action.cloned_from_activity_id)
                if src is None:
                    errors.append(
                        ProposalValidationErrorItem(
                            action_index=idx,
                            field="cloned_from_activity_id",
                            code="activity_not_found",
                            message=f"Cloned source activity {action.cloned_from_activity_id} not found.",
                        )
                    )
                elif src.org_id != request.org_id:
                    raise AuthorizationError(
                        "Cannot clone an activity belonging to another organization"
                    )
                else:
                    hydrated_activities[action.cloned_from_activity_id] = HydratedActivityOut(
                        id=action.cloned_from_activity_id,
                        title=src.title,
                        status=src.status.value,
                    )
                    if src.registration_mode == "TEAM":
                        warnings.append(
                            f"Source activity '{src.title}' used TEAM mode; V2 creates an INDIVIDUAL activity."
                        )

            seen_dates: set[date] = set()
            for s_idx, sess_spec in enumerate(action.sessions):
                if sess_spec.session_date in seen_dates:
                    errors.append(
                        ProposalValidationErrorItem(
                            action_index=idx,
                            field=f"sessions[{s_idx}].session_date",
                            code="duplicate_session_date",
                            message=f"Duplicate session date {sess_spec.session_date.isoformat()}.",
                        )
                    )
                seen_dates.add(sess_spec.session_date)

            earliest_start = min((s.start_time for s in action.sessions), default=None)
            latest_end = max((s.end_time for s in action.sessions), default=None)
            temp_act = Activity(
                org_id=request.org_id,
                created_by=actor.id,
                title=action.title,
                description=action.description,
                category=action.category,
                type=action.activity_type,
                entry_mode=action.entry_mode,
                registration_mode="INDIVIDUAL",
                max_participants=action.max_participants,
                has_waitlist=action.has_waitlist,
                waitlist_max=action.waitlist_max,
                registration_open=action.registration_open,
                registration_close=action.registration_close,
                start_date=earliest_start,
                end_date=latest_end,
                priority_departments=list(action.priority_departments),
                priority_academic_levels=[lv.value for lv in action.priority_academic_levels],
                required_platform_for_competition=action.required_platform_for_competition,
                requires_approval=action.requires_approval,
                questionnaire_schema=dict(action.questionnaire_schema),
                reviewer_emails=list(action.reviewer_emails),
                status=ActivityStatus.DRAFT,
            )
            try:
                ActivityService.validate_v2_activity_invariants(
                    temp_act,
                    earliest_session_start=earliest_start,
                )
            except ValidationError as exc:
                _add_val_err(idx, exc)

            if len(action.sessions) == 0:
                publish_blockers.append("Add at least one session to publish.")
            if not await PermissionService.can(
                session, actor, POWER_ACTIVITY_PUBLISH, org_id=request.org_id
            ):
                publish_blockers.append("Missing activity.publish permission.")
            if (
                action.registration_close is not None
                and action.registration_close <= now_utc
            ):
                warnings.append("Registration close time is in the past.")

        elif isinstance(action, UpdateActivityAction):
            v_act = await _load_activity_state(action.activity_id, track_expected_version=True)
            if v_act is None:
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="activity_id",
                        code="activity_not_found",
                        message=f"Activity {action.activity_id} not found.",
                    )
                )
                continue
            if action.expected_version != initial_version_by_act[action.activity_id]:
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="expected_version",
                        code="stale_activity",
                        message="Activity has been modified since it was inspected.",
                    )
                )
                continue
            active_reg_count = int(
                (
                    await session.exec(
                        select(func.count(ActivityRegistration.id)).where(
                            ActivityRegistration.activity_id == action.activity_id,
                            ActivityRegistration.status.in_(
                                (
                                    RegistrationStatus.REGISTERED,
                                    RegistrationStatus.PENDING_APPROVAL,
                                    RegistrationStatus.PENDING_PRIORITY,
                                )
                            ),
                        )
                    )
                ).one()
            )
            wl_count = int(
                (
                    await session.exec(
                        select(func.count(RegistrationWaitlist.id)).where(
                            RegistrationWaitlist.activity_id == action.activity_id,
                            RegistrationWaitlist.status == WaitlistStatus.WAITING,
                        )
                    )
                ).one()
            )
            try:
                _simulate_activity_patch_in_memory(
                    virtual_act=v_act,
                    request=action.patch,
                    virtual_sessions=virtual_sessions_by_act[action.activity_id],
                    active_reg_count=active_reg_count,
                    current_waitlist_count=wl_count,
                    now_utc=now_utc,
                )
            except ValidationError as exc:
                _add_val_err(idx, exc)

        elif isinstance(action, PublishActivityAction):
            v_act = await _load_activity_state(action.activity_id, track_expected_version=True)
            if v_act is None:
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="activity_id",
                        code="activity_not_found",
                        message=f"Activity {action.activity_id} not found.",
                    )
                )
                continue
            if action.expected_version != initial_version_by_act[action.activity_id]:
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="expected_version",
                        code="stale_activity",
                        message="Activity has been modified since it was inspected.",
                    )
                )
                continue
            if v_act.registration_mode == "TEAM":
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="activity_id",
                        code="team_mode_unsupported",
                        message="Team registration activities are not supported in V2.",
                    )
                )
                continue
            if v_act.status != ActivityStatus.DRAFT:
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="activity_id",
                        code="activity_not_draft",
                        message=f"Only DRAFT activities can be published (current: {v_act.status.value}).",
                    )
                )
                continue
            v_sessions = [
                s
                for s in virtual_sessions_by_act[action.activity_id]
                if s.status != SessionStatus.CANCELLED
            ]
            if not v_sessions:
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="activity_id",
                        code="no_sessions",
                        message="Cannot publish activity without at least one session.",
                    )
                )
                continue
            earliest = min(s.start_time for s in v_sessions)
            try:
                ActivityService.validate_v2_activity_invariants(
                    v_act,  # type: ignore[arg-type]
                    earliest_session_start=earliest,
                    validate_questionnaire=False,
                )
            except ValidationError as exc:
                _add_val_err(idx, exc)
                continue
            v_act.status = ActivityStatus.PUBLISHED

        elif isinstance(action, AddSessionAction):
            v_act = await _load_activity_state(action.activity_id, track_expected_version=True)
            if v_act is None:
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="activity_id",
                        code="activity_not_found",
                        message=f"Activity {action.activity_id} not found.",
                    )
                )
                continue
            if action.expected_version != initial_version_by_act[action.activity_id]:
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="expected_version",
                        code="stale_activity",
                        message="Activity has been modified since it was inspected.",
                    )
                )
                continue
            if v_act.parent_activity_id is not None:
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="activity_id",
                        code="CHILD_SESSIONS_MANAGED_ON_HOST",
                        message="Manage sessions on the Host activity.",
                    )
                )
                continue
            if v_act.registration_mode == "TEAM":
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="activity_id",
                        code="team_mode_unsupported",
                        message="Team registration activities are not supported in V2.",
                    )
                )
                continue
            if v_act.status in (
                ActivityStatus.COMPLETED,
                ActivityStatus.CANCELLED,
                ActivityStatus.ARCHIVED,
            ):
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="activity_id",
                        code="activity_not_editable",
                        message=f"Cannot add sessions to {v_act.status.value} activity.",
                    )
                )
                continue
            v_sessions = virtual_sessions_by_act[action.activity_id]
            if any(s.session_date == action.session.session_date for s in v_sessions):
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="session.session_date",
                        code="duplicate_session_date",
                        message=f"A session already exists on {action.session.session_date.isoformat()}.",
                    )
                )
                continue
            all_starts = [
                s.start_time for s in v_sessions if s.status != SessionStatus.CANCELLED
            ] + [action.session.start_time]
            earliest = min(all_starts)
            try:
                ActivityService.validate_v2_activity_invariants(
                    v_act,  # type: ignore[arg-type]
                    earliest_session_start=earliest,
                    validate_questionnaire=False,
                )
            except ValidationError as exc:
                _add_val_err(idx, exc)
                continue
            next_num = max((s.session_number for s in v_sessions), default=0) + 1
            v_sessions.append(
                SimpleNamespace(
                    id=None,
                    activity_id=action.activity_id,
                    session_number=next_num,
                    session_date=action.session.session_date,
                    start_time=action.session.start_time,
                    end_time=action.session.end_time,
                    location=action.session.location,
                    status=SessionStatus.SCHEDULED,
                )
            )

        elif isinstance(action, UpdateSessionAction):
            v_act = await _load_activity_state(action.activity_id, track_expected_version=True)
            if v_act is None:
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="activity_id",
                        code="activity_not_found",
                        message=f"Activity {action.activity_id} not found.",
                    )
                )
                continue
            if action.expected_version != initial_version_by_act[action.activity_id]:
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="expected_version",
                        code="stale_activity",
                        message="Activity has been modified since it was inspected.",
                    )
                )
                continue
            if v_act.parent_activity_id is not None:
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="activity_id",
                        code="CHILD_SESSIONS_MANAGED_ON_HOST",
                        message="Manage sessions on the Host activity.",
                    )
                )
                continue
            if v_act.registration_mode == "TEAM":
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="activity_id",
                        code="team_mode_unsupported",
                        message="Team registration activities are not supported in V2.",
                    )
                )
                continue
            if v_act.status in (
                ActivityStatus.COMPLETED,
                ActivityStatus.CANCELLED,
                ActivityStatus.ARCHIVED,
            ):
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="activity_id",
                        code="activity_not_editable",
                        message=f"Cannot modify sessions on {v_act.status.value} activity.",
                    )
                )
                continue
            v_sessions = virtual_sessions_by_act[action.activity_id]
            target_sess = next((s for s in v_sessions if s.id == action.session_id), None)
            if target_sess is None:
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="session_id",
                        code="session_not_found",
                        message=f"Session {action.session_id} not found on activity {action.activity_id}.",
                    )
                )
                continue
            _hydrate_sess(target_sess)
            if target_sess.status == SessionStatus.CANCELLED or target_sess.start_time <= now_utc:
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="session_id",
                        code="session_not_editable",
                        message="Cannot modify a cancelled, live, or past session.",
                    )
                )
                continue
            if any(
                s.id != action.session_id and s.session_date == action.session.session_date
                for s in v_sessions
            ):
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="session.session_date",
                        code="duplicate_session_date",
                        message=f"A session already exists on {action.session.session_date.isoformat()}.",
                    )
                )
                continue
            other_starts = [
                s.start_time
                for s in v_sessions
                if s.id != action.session_id and s.status != SessionStatus.CANCELLED
            ]
            earliest = min(other_starts + [action.session.start_time])
            try:
                ActivityService.validate_v2_activity_invariants(
                    v_act,  # type: ignore[arg-type]
                    earliest_session_start=earliest,
                    validate_questionnaire=False,
                )
                existing_sess_windows = await _load_session_windows(action.session_id)
                _validate_existing_windows_fit_session(
                    existing_sess_windows,
                    session_date=action.session.session_date,
                    session_start=action.session.start_time,
                    session_end=action.session.end_time,
                )
            except ValidationError as exc:
                _add_val_err(idx, exc)
                continue
            target_sess.session_date = action.session.session_date
            target_sess.start_time = action.session.start_time
            target_sess.end_time = action.session.end_time
            target_sess.location = action.session.location

        elif isinstance(action, DeleteSessionAction):
            v_act = await _load_activity_state(action.activity_id, track_expected_version=True)
            if v_act is None:
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="activity_id",
                        code="activity_not_found",
                        message=f"Activity {action.activity_id} not found.",
                    )
                )
                continue
            if action.expected_version != initial_version_by_act[action.activity_id]:
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="expected_version",
                        code="stale_activity",
                        message="Activity has been modified since it was inspected.",
                    )
                )
                continue
            if v_act.parent_activity_id is not None:
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="activity_id",
                        code="CHILD_SESSIONS_MANAGED_ON_HOST",
                        message="Manage sessions on the Host activity.",
                    )
                )
                continue
            if v_act.registration_mode == "TEAM":
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="activity_id",
                        code="team_mode_unsupported",
                        message="Team registration activities are not supported in V2.",
                    )
                )
                continue
            if v_act.status in (
                ActivityStatus.COMPLETED,
                ActivityStatus.CANCELLED,
                ActivityStatus.ARCHIVED,
            ):
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="activity_id",
                        code="activity_not_editable",
                        message=f"Cannot delete sessions from {v_act.status.value} activity.",
                    )
                )
                continue
            v_sessions = virtual_sessions_by_act[action.activity_id]
            target_sess = next((s for s in v_sessions if s.id == action.session_id), None)
            if target_sess is None:
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="session_id",
                        code="session_not_found",
                        message=f"Session {action.session_id} not found on activity {action.activity_id}.",
                    )
                )
                continue
            _hydrate_sess(target_sess)
            if target_sess.status == SessionStatus.CANCELLED or target_sess.start_time <= now_utc:
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="session_id",
                        code="session_not_editable",
                        message="Cannot delete a cancelled, live, or past session.",
                    )
                )
                continue
            remaining = [
                s
                for s in v_sessions
                if s.id != action.session_id and s.status != SessionStatus.CANCELLED
            ]
            if v_act.status in (ActivityStatus.PUBLISHED, ActivityStatus.ACTIVE) and not remaining:
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="session_id",
                        code="cannot_delete_last_session",
                        message="Cannot delete the last remaining session of a published or active activity.",
                    )
                )
                continue
            virtual_sessions_by_act[action.activity_id] = [
                s for s in v_sessions if s.id != action.session_id
            ]

        elif isinstance(action, CreateAttendanceWindowAction):
            v_act = await _load_activity_state(action.activity_id)
            if v_act is None:
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="activity_id",
                        code="activity_not_found",
                        message=f"Activity {action.activity_id} not found.",
                    )
                )
                continue
            if v_act.status in (ActivityStatus.CANCELLED, ActivityStatus.ARCHIVED):
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="activity_id",
                        code="activity_not_editable",
                        message=f"Cannot create attendance windows for {v_act.status.value} activity.",
                    )
                )
                continue
            target_sess = next(
                (s for s in virtual_sessions_by_act[action.activity_id] if s.id == action.session_id),
                None,
            )
            if target_sess is None or target_sess.status == SessionStatus.CANCELLED:
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="session_id",
                        code="session_not_found",
                        message=f"Session {action.session_id} not found on activity {action.activity_id}.",
                    )
                )
                continue
            _hydrate_sess(target_sess)
            try:
                eff_open, eff_close = _validate_window_times(
                    activity_entry_mode=v_act.entry_mode,
                    session_date=target_sess.session_date,
                    session_start=target_sess.start_time,
                    session_end=target_sess.end_time,
                    attendance_mode=action.attendance_mode,
                    is_live=action.is_live,
                    duration_minutes=action.duration_minutes,
                    opens_at=action.opens_at,
                    closes_at=action.closes_at,
                    now_utc=now_utc,
                )
            except ValidationError as exc:
                _add_val_err(idx, exc)
                continue

            windows = await _load_session_windows(action.session_id)
            overlap = _check_window_overlap(windows, opens_at=eff_open, closes_at=eff_close)
            if overlap is not None:
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="opens_at",
                        code="window_overlap",
                        message=(
                            f"Overlaps with Window {overlap.window_number} "
                            f"({overlap.opens_at.strftime('%H:%M')}–{overlap.closes_at.strftime('%H:%M')} UTC)."
                        ),
                    )
                )
                continue
            next_win_num = max((w.window_number for w in windows), default=0) + 1
            windows.append(
                SimpleNamespace(
                    id=None,
                    session_id=action.session_id,
                    window_number=next_win_num,
                    opens_at=eff_open,
                    closes_at=eff_close,
                    is_active=True,
                    attendance_mode=action.attendance_mode,
                )
            )

        elif isinstance(
            action,
            (
                ExtendAttendanceWindowAction,
                ActivateAttendanceWindowAction,
                DeactivateAttendanceWindowAction,
            ),
        ):
            v_act = await _load_activity_state(action.activity_id)
            if v_act is None:
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="activity_id",
                        code="activity_not_found",
                        message=f"Activity {action.activity_id} not found.",
                    )
                )
                continue
            if v_act.status in (ActivityStatus.CANCELLED, ActivityStatus.ARCHIVED):
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="activity_id",
                        code="activity_not_editable",
                        message=f"Cannot modify attendance windows on {v_act.status.value} activity.",
                    )
                )
                continue
            win_row = (
                await session.exec(
                    select(AttendanceWindow)
                    .options(selectinload(AttendanceWindow.session))
                    .where(AttendanceWindow.id == action.window_id)
                )
            ).first()
            if (
                win_row is None
                or win_row.session is None
                or win_row.session.activity_id != action.activity_id
            ):
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="window_id",
                        code="window_not_found",
                        message=f"Attendance window {action.window_id} not found on activity {action.activity_id}.",
                    )
                )
                continue
            sess_ns = next(
                (
                    s
                    for s in virtual_sessions_by_act[action.activity_id]
                    if s.id == win_row.session_id
                ),
                None,
            )
            if sess_ns is None or sess_ns.status == SessionStatus.CANCELLED:
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="window_id",
                        code="session_not_editable",
                        message=f"Cannot modify attendance window on cancelled session {win_row.session_id}.",
                    )
                )
                continue
            _hydrate_sess(sess_ns)
            windows = await _load_session_windows(win_row.session_id)
            v_win = next((w for w in windows if w.id == action.window_id), None)
            if v_win is None:
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="window_id",
                        code="window_not_found",
                        message=f"Attendance window {action.window_id} not found.",
                    )
                )
                continue
            if isinstance(action, ExtendAttendanceWindowAction):
                new_close = v_win.closes_at + timedelta(minutes=action.additional_minutes)
                try:
                    _validate_extended_window_bounds(
                        session_end=sess_ns.end_time,
                        window_open=v_win.opens_at,
                        new_close=new_close,
                    )
                except ValidationError as exc:
                    _add_val_err(idx, exc)
                    continue
                overlap = _check_window_overlap(
                    windows,
                    opens_at=v_win.opens_at,
                    closes_at=new_close,
                    exclude_window_id=action.window_id,
                )
                if overlap is not None:
                    errors.append(
                        ProposalValidationErrorItem(
                            action_index=idx,
                            field="additional_minutes",
                            code="window_overlap",
                            message=(
                                f"Extending overlaps with Window {overlap.window_number} "
                                f"({overlap.opens_at.strftime('%H:%M')}–{overlap.closes_at.strftime('%H:%M')} UTC)."
                            ),
                        )
                    )
                    continue
                v_win.closes_at = new_close
            elif isinstance(action, ActivateAttendanceWindowAction):
                v_win.is_active = True
            else:
                v_win.is_active = False

        elif isinstance(action, AssignSessionVolunteersAction):
            v_act = await _load_activity_state(action.activity_id)
            if v_act is None:
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="activity_id",
                        code="activity_not_found",
                        message=f"Activity {action.activity_id} not found.",
                    )
                )
                continue
            if v_act.status in (ActivityStatus.CANCELLED, ActivityStatus.ARCHIVED):
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="activity_id",
                        code="activity_not_editable",
                        message=f"Cannot assign volunteers on {v_act.status.value} activity.",
                    )
                )
                continue
            target_sess = next(
                (s for s in virtual_sessions_by_act[action.activity_id] if s.id == action.session_id),
                None,
            )
            if target_sess is None or target_sess.status == SessionStatus.CANCELLED:
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="session_id",
                        code="session_not_found",
                        message=f"Session {action.session_id} not found on activity {action.activity_id}.",
                    )
                )
                continue
            _hydrate_sess(target_sess)

            student_rows = list(
                (
                    await session.exec(
                        select(Student)
                        .options(selectinload(Student.user))
                        .join(User, User.id == Student.user_id)
                        .where(
                            Student.id.in_(action.student_ids),
                            User.is_active == True,  # noqa: E712
                        )
                    )
                ).all()
            )
            by_sid = {int(s.id): s for s in student_rows if s.id is not None}
            missing = [sid for sid in action.student_ids if sid not in by_sid]
            if missing:
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="student_ids",
                        code="student_not_found",
                        message=f"Student(s) not found or inactive: {missing}.",
                    )
                )
                continue
            existing_vols = await _load_session_volunteers(action.session_id)
            for sid in action.student_ids:
                stu = by_sid[sid]
                hydrated_students[sid] = StudentSearchItemOut(
                    student_id=sid,
                    university_id=stu.student_id,
                    name=stu.user.name,
                    department=stu.department.value,
                    year=stu.year,
                )
                if sid in existing_vols:
                    warnings.append(
                        f"{stu.user.name} ({stu.student_id}) is already assigned as a volunteer for Session {target_sess.session_number}."
                    )
                existing_vols.add(sid)

        elif isinstance(action, RemoveSessionVolunteerAction):
            v_act = await _load_activity_state(action.activity_id)
            if v_act is None:
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="activity_id",
                        code="activity_not_found",
                        message=f"Activity {action.activity_id} not found.",
                    )
                )
                continue
            if v_act.status in (ActivityStatus.CANCELLED, ActivityStatus.ARCHIVED):
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="activity_id",
                        code="activity_not_editable",
                        message=f"Cannot remove volunteers on {v_act.status.value} activity.",
                    )
                )
                continue
            target_sess = next(
                (s for s in virtual_sessions_by_act[action.activity_id] if s.id == action.session_id),
                None,
            )
            if target_sess is None:
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="session_id",
                        code="session_not_found",
                        message=f"Session {action.session_id} not found on activity {action.activity_id}.",
                    )
                )
                continue
            _hydrate_sess(target_sess)

            stu = (
                await session.exec(
                    select(Student)
                    .options(selectinload(Student.user))
                    .where(Student.id == action.student_id)
                )
            ).first()
            if stu is not None and stu.id is not None and stu.user is not None:
                hydrated_students[int(stu.id)] = StudentSearchItemOut(
                    student_id=int(stu.id),
                    university_id=stu.student_id,
                    name=stu.user.name,
                    department=stu.department.value,
                    year=stu.year,
                )
            existing_vols = await _load_session_volunteers(action.session_id)
            if action.student_id not in existing_vols:
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="student_id",
                        code="volunteer_not_found",
                        message=f"Student {action.student_id} is not assigned as a volunteer for Session {target_sess.session_number}.",
                    )
                )
                continue
            existing_vols.discard(action.student_id)

    valid = len(errors) == 0
    allowed_variants: list[ProposalVariant]
    if not valid:
        allowed_variants = []
    elif is_create_bundle:
        allowed_variants = ["publish", "draft"] if not publish_blockers else ["draft"]
    else:
        allowed_variants = ["execute"]

    return ValidateProposalOut(
        valid=valid,
        allowed_variants=allowed_variants,
        publish_blockers=publish_blockers,
        errors=errors,
        warnings=warnings,
        expected_versions=expected_versions,
        hydrated_entities=HydratedEntitiesOut(
            activities=list(hydrated_activities.values()),
            sessions=list(hydrated_sessions.values()),
            students=list(hydrated_students.values()),
        ),
    )


# ------------------------------------------------------------------
# Single-Transaction Atomic Action Executor (`C6` + `C7` + `C10`)
# ------------------------------------------------------------------


async def _record_failed_receipt(
    session_maker: Callable[[], AsyncSession],
    *,
    proposal_id: uuid.UUID,
    revision: int,
    user_id: str,
    org_id: int,
    variant: ProposalVariant,
    content_hash: str,
    idempotency_key: str,
    error_code: str,
    error_message: str,
) -> Optional[AIApprovalReceipt]:
    """Persist a terminal failed receipt cleanly AFTER rolling back business mutations."""
    async with session_maker() as session:
        now_ts = (await session.execute(sa.select(sa.func.statement_timestamp()))).scalar_one()
        stmt = (
            pg_insert(AIApprovalReceipt)
            .values(
                id=uuid.uuid4(),
                proposal_id=proposal_id,
                revision=revision,
                user_id=user_id,
                org_id=org_id,
                decision="approve",
                variant=variant,
                content_hash=content_hash,
                idempotency_key=idempotency_key,
                execution_status="failed",
                execution_result=None,
                error_code=error_code[:64],
                error_message=error_message[:500],
                ai_synced_at=None,
                decided_at=now_ts,
            )
            .on_conflict_do_nothing()
            .returning(AIApprovalReceipt.id)
        )
        await session.execute(stmt)
        await session.commit()

        return (
            await session.exec(
                select(AIApprovalReceipt).where(
                    AIApprovalReceipt.proposal_id == proposal_id,
                    AIApprovalReceipt.revision == revision,
                    AIApprovalReceipt.user_id == user_id,
                )
            )
        ).first()


async def execute_approved_proposal(
    *,
    session_maker: Callable[[], AsyncSession],
    caller: User,
    proposal_id: uuid.UUID,
    revision: int,
    org_id: int,
    variant: ProposalVariant,
    expected_content_hash: str,
    raw_actions: list[dict[str, Any]],
    expected_versions_map: Optional[dict[str, str]] = None,
) -> ProposalExecutionOutcome:
    """Verify C7 hash & C6 permissions, and atomically execute 1..10 actions with C10 receipt.

    Guarantees:
        - Single PostgreSQL transaction for `ai_approval_receipts` + all business writes.
        - Concurrent double-taps serialize via PostgreSQL unique constraint (`ON CONFLICT DO NOTHING`)
          and return `idempotent_replay=True` without duplicate writes.
        - Any domain/validation/staleness/overlap error rolls back EVERY partial business write.
    """
    recomputed_hash = compute_proposal_content_hash(
        proposal_id=proposal_id,
        revision=revision,
        org_id=org_id,
        variant=variant,
        actions=raw_actions,
    )
    idempotency_key = build_receipt_idempotency_key(
        proposal_id=proposal_id,
        revision=revision,
        variant=variant,
    )

    # Pre-check C6 access & active org BEFORE any failed-receipt persistence so unauthorized
    # callers or bogus org_ids cannot write receipts or hit FK IntegrityErrors.
    async with session_maker() as pre_session:
        if not await PermissionService.can(pre_session, caller, POWER_PERSONAL_ASSISTANT_USE):
            raise ProposalExecutionError(
                status_code=403,
                code="permission_denied",
                message="Organizer access is no longer active.",
                record_failed_receipt=False,
            )
        org_pre = await pre_session.get(Organization, org_id)
        if (
            org_pre is None
            or not org_pre.is_active
            or not await PermissionService.can(
                pre_session, caller, POWER_PERSONAL_ASSISTANT_USE, org_id=org_id
            )
        ):
            raise ProposalExecutionError(
                status_code=403,
                code="permission_denied",
                message="Caller is not authorized for this organization.",
                record_failed_receipt=False,
            )

    if not hmac.compare_digest(recomputed_hash, expected_content_hash.lower()):
        err = ProposalExecutionError(
            status_code=409,
            code="content_hash_mismatch",
            message="Proposal content hash mismatch; execution refused.",
            record_failed_receipt=True,
        )
        err.receipt = await _record_failed_receipt(
            session_maker,
            proposal_id=proposal_id,
            revision=revision,
            user_id=caller.id,
            org_id=org_id,
            variant=variant,
            content_hash=recomputed_hash,
            idempotency_key=idempotency_key,
            error_code=err.code,
            error_message=err.message,
        )
        raise err

    try:
        parsed_bundle = ValidateProposalInput.model_validate(
            {"org_id": org_id, "actions": raw_actions}
        )
    except PydanticValidationError as exc:
        msg = f"Invalid proposal actions schema: {exc.errors()[0]['msg']}"
        err = ProposalExecutionError(
            status_code=422,
            code="validation_failed",
            message=msg,
            record_failed_receipt=True,
        )
        err.receipt = await _record_failed_receipt(
            session_maker,
            proposal_id=proposal_id,
            revision=revision,
            user_id=caller.id,
            org_id=org_id,
            variant=variant,
            content_hash=recomputed_hash,
            idempotency_key=idempotency_key,
            error_code=err.code,
            error_message=err.message,
        )
        raise err from None

    actions = parsed_bundle.actions
    is_create_bundle = isinstance(actions[0], CreateActivityBundleAction)
    if is_create_bundle and variant not in ("draft", "publish"):
        raise ProposalExecutionError(
            status_code=409,
            code="invalid_variant",
            message="create_activity_bundle requires variant 'draft' or 'publish'.",
            record_failed_receipt=False,
        )
    if not is_create_bundle and variant != "execute":
        raise ProposalExecutionError(
            status_code=409,
            code="invalid_variant",
            message="Non-creation proposals require variant 'execute'.",
            record_failed_receipt=False,
        )

    async def _run_in_tx(session: AsyncSession) -> ProposalExecutionOutcome:
            db_now: datetime = (
                await session.execute(sa.select(sa.func.statement_timestamp()))
            ).scalar_one()

            # 1. C6 permission check BEFORE touching any business tables or claiming receipt.
            if not await PermissionService.can(session, caller, POWER_PERSONAL_ASSISTANT_USE):
                raise ProposalExecutionError(
                    status_code=403,
                    code="permission_denied",
                    message="Organizer access is no longer active.",
                    record_failed_receipt=False,
                )

            required_powers = {required_power_for_action(a) for a in actions}
            if is_create_bundle and variant == "publish":
                required_powers.add(POWER_ACTIVITY_PUBLISH)
            for power in sorted(required_powers):
                if not await PermissionService.can(session, caller, power, org_id=org_id):
                    raise ProposalExecutionError(
                        status_code=403,
                        code="permission_denied",
                        message=f"Missing required organizer permission: {power}.",
                        record_failed_receipt=False,
                    )

            # Verify org exists & is active (also satisfies FK cleanly).
            org = await session.get(Organization, org_id)
            if org is None or not org.is_active:
                raise ProposalExecutionError(
                    status_code=403,
                    code="permission_denied",
                    message="Organization is not active.",
                    record_failed_receipt=False,
                )

            # 2. C10 concurrency serialization point: claim unique receipt slot atomically.
            #    Concurrent callers block on the unique index until winner commits or rolls back.
            receipt_id = uuid.uuid4()
            insert_stmt = (
                pg_insert(AIApprovalReceipt)
                .values(
                    id=receipt_id,
                    proposal_id=proposal_id,
                    revision=revision,
                    user_id=caller.id,
                    org_id=org_id,
                    decision="approve",
                    variant=variant,
                    content_hash=recomputed_hash,
                    idempotency_key=idempotency_key,
                    execution_status="succeeded",
                    execution_result=None,
                    error_code=None,
                    error_message=None,
                    ai_synced_at=None,
                    decided_at=db_now,
                )
                .on_conflict_do_nothing()
                .returning(AIApprovalReceipt.id)
            )
            claimed_id = (await session.execute(insert_stmt)).scalar_one_or_none()

            if claimed_id is None:
                # Another concurrent or prior transaction already committed a receipt!
                existing = (
                    await session.exec(
                        select(AIApprovalReceipt).where(
                            AIApprovalReceipt.proposal_id == proposal_id,
                            AIApprovalReceipt.revision == revision,
                            AIApprovalReceipt.user_id == caller.id,
                        )
                    )
                ).first()
                if existing is not None:
                    session.expunge(existing)
                await session.rollback()
                if existing is None:
                    raise ProposalExecutionError(
                        status_code=409,
                        code="proposal_already_decided",
                        message="Proposal revision was already decided.",
                        record_failed_receipt=False,
                    )
                if existing.decision == "approve" and existing.variant == variant:
                    if existing.execution_status == "succeeded" and existing.execution_result:
                        res_out = ProposalExecutionResultOut.model_validate(existing.execution_result)
                        return ProposalExecutionOutcome(
                            receipt=existing,
                            execution_result=res_out,
                            idempotent_replay=True,
                            post_commit_effects=[],
                        )
                    if existing.execution_status == "failed":
                        err_code = existing.error_code or "validation_failed"
                        status_code = (
                            409
                            if err_code in ("stale_activity", "window_overlap", "content_hash_mismatch")
                            else 403
                            if err_code == "permission_denied"
                            else 422
                        )
                        raise ProposalExecutionError(
                            status_code=status_code,
                            code=err_code,
                            message=existing.error_message or "Proposal execution previously failed.",
                            record_failed_receipt=False,
                            receipt=existing,
                        )
                raise ProposalExecutionError(
                    status_code=409,
                    code="proposal_already_decided",
                    message="Proposal revision was already decided with a different action or variant.",
                    record_failed_receipt=False,
                    receipt=existing,
                )

            # 3. Lock referenced activities in ascending ID order to avoid deadlocks and check versions.
            referenced_act_ids = sorted(
                {
                    int(a.activity_id)
                    for a in actions
                    if hasattr(a, "activity_id") and a.activity_id is not None
                }
            )
            locked_activities: dict[int, Activity] = {}
            pre_bundle_versions: dict[int, str] = {}
            for aid in referenced_act_ids:
                act = (
                    await session.exec(
                        select(Activity)
                        .where(Activity.id == aid)
                        .with_for_update()
                        .execution_options(populate_existing=True)
                    )
                ).first()
                if act is None:
                    raise ProposalExecutionError(
                        status_code=422,
                        code="validation_failed",
                        message=f"Activity {aid} not found.",
                        record_failed_receipt=True,
                    )
                if act.org_id != org_id:
                    raise ProposalExecutionError(
                        status_code=403,
                        code="permission_denied",
                        message="Activity does not belong to the proposal organization.",
                        record_failed_receipt=False,
                    )
                sess_rows = await get_eligible_sessions(
                    session, aid, include_cancelled=True
                )
                pre_bundle_versions[aid] = compute_activity_version(act, sess_rows)
                locked_activities[aid] = act

            # Verify optimistic expected_version ONLY on activities touched by actions
            # that declare `expected_version` (never block attendance/volunteer ops on unrelated edits).
            versioned_act_ids = {
                int(a.activity_id)
                for a in actions
                if hasattr(a, "expected_version")
            }
            if expected_versions_map and versioned_act_ids:
                for raw_aid, expected_ver in expected_versions_map.items():
                    try:
                        aid_int = int(raw_aid)
                    except (TypeError, ValueError):
                        continue
                    if (
                        aid_int in versioned_act_ids
                        and aid_int in pre_bundle_versions
                        and pre_bundle_versions[aid_int] != expected_ver
                    ):
                        raise ProposalExecutionError(
                            status_code=409,
                            code="stale_activity",
                            message=(
                                f"Activity '{locked_activities[aid_int].title}' was modified after this proposal was drafted."
                            ),
                            record_failed_receipt=True,
                        )
            for a in actions:
                if hasattr(a, "expected_version"):
                    aid_int = int(a.activity_id)
                    if pre_bundle_versions.get(aid_int) != a.expected_version:
                        raise ProposalExecutionError(
                            status_code=409,
                            code="stale_activity",
                            message=(
                                f"Activity '{locked_activities[aid_int].title}' was modified after this proposal was drafted."
                            ),
                            record_failed_receipt=True,
                        )

            # 4. Execute all 1..10 typed actions in order (flush only, ZERO commits!).
            primary_activity_id: Optional[int] = None
            primary_activity_status: Optional[str] = None
            created_session_ids: list[int] = []
            created_window_ids: list[int] = []
            assigned_volunteer_student_ids: list[int] = []
            summary_parts: list[str] = []
            post_commit_effects: list[PostCommitActivityEffect] = []

            for action in actions:
                if isinstance(action, CreateActivityBundleAction):
                    if action.cloned_from_activity_id is not None:
                        src = await session.get(Activity, action.cloned_from_activity_id)
                        if src is None or src.org_id != org_id:
                            raise ProposalExecutionError(
                                status_code=422,
                                code="validation_failed",
                                message="Cloned source activity not found in this organization.",
                                record_failed_receipt=True,
                            )

                    seen_dates: set[date] = set()
                    for sess_spec in action.sessions:
                        if sess_spec.session_date in seen_dates:
                            raise ProposalExecutionError(
                                status_code=422,
                                code="validation_failed",
                                message=f"Duplicate session date {sess_spec.session_date.isoformat()}.",
                                record_failed_receipt=True,
                            )
                        seen_dates.add(sess_spec.session_date)

                    earliest_start = min((s.start_time for s in action.sessions), default=None)
                    latest_end = max((s.end_time for s in action.sessions), default=None)

                    new_act = Activity(
                        org_id=org_id,
                        created_by=caller.id,
                        title=action.title,
                        description=action.description,
                        category=action.category,
                        type=action.activity_type,
                        entry_mode=action.entry_mode,
                        registration_mode="INDIVIDUAL",
                        max_participants=action.max_participants,
                        has_waitlist=action.has_waitlist,
                        waitlist_max=action.waitlist_max,
                        registration_open=action.registration_open,
                        registration_close=action.registration_close,
                        start_date=earliest_start,
                        end_date=latest_end,
                        priority_departments=list(action.priority_departments),
                        priority_academic_levels=[
                            lv.value for lv in action.priority_academic_levels
                        ],
                        required_platform_for_competition=action.required_platform_for_competition,
                        requires_approval=action.requires_approval,
                        questionnaire_schema=dict(action.questionnaire_schema),
                        reviewer_emails=list(action.reviewer_emails),
                        status=ActivityStatus.DRAFT,
                        created_at=db_now,
                        updated_at=db_now,
                    )
                    try:
                        ActivityService.validate_v2_activity_invariants(
                            new_act,
                            earliest_session_start=earliest_start,
                        )
                    except ValidationError as exc:
                        raise ProposalExecutionError(
                            status_code=422,
                            code="validation_failed",
                            message=exc.message,
                            record_failed_receipt=True,
                        ) from None

                    session.add(new_act)
                    await session.flush()
                    assert new_act.id is not None

                    for idx_sess, sess_spec in enumerate(action.sessions, start=1):
                        act_sess = ActivitySession(
                            activity_id=new_act.id,
                            session_number=idx_sess,
                            session_date=sess_spec.session_date,
                            location=sess_spec.location,
                            start_time=sess_spec.start_time,
                            end_time=sess_spec.end_time,
                            status=SessionStatus.SCHEDULED,
                            created_at=db_now,
                        )
                        session.add(act_sess)
                        await session.flush()
                        assert act_sess.id is not None
                        created_session_ids.append(act_sess.id)
                        await ActivityService._assign_creator_as_volunteer(
                            session=session,
                            activity=new_act,
                            activity_session=act_sess,
                        )

                    await ActivityService._sync_activity_dates(session, new_act.id)
                    await session.flush()

                    if variant == "publish":
                        if not action.sessions:
                            raise ProposalExecutionError(
                                status_code=422,
                                code="validation_failed",
                                message="Cannot publish activity without at least one session.",
                                record_failed_receipt=True,
                            )
                        new_act.status = ActivityStatus.PUBLISHED
                        new_act.published_at = db_now
                        new_act.updated_at = db_now
                        session.add(new_act)
                        await session.flush()
                        post_commit_effects.append(
                            PostCommitActivityEffect(
                                activity_id=new_act.id,
                                kind="published",
                                reason="activity_published",
                                create_group=action.create_group,
                                title=new_act.title,
                                description=new_act.description,
                                org_id=new_act.org_id,
                                entry_mode=(
                                    new_act.entry_mode.value
                                    if hasattr(new_act.entry_mode, "value")
                                    else str(new_act.entry_mode)
                                ),
                                start_date=new_act.start_date,
                                registration_close=new_act.registration_close,
                                is_priority_activity=new_act.is_priority_activity,
                            )
                        )
                        verb = "Created and published"
                    else:
                        verb = "Saved draft"

                    primary_activity_id = new_act.id
                    primary_activity_status = new_act.status.value
                    sess_label = (
                        f"{len(created_session_ids)} session"
                        if len(created_session_ids) == 1
                        else f"{len(created_session_ids)} sessions"
                    )
                    summary_parts.append(f"{verb} {new_act.title} ({sess_label}).")

                elif isinstance(action, UpdateActivityAction):
                    act = locked_activities[action.activity_id]
                    try:
                        (
                            _,
                            is_live,
                            reg_close_changed,
                            priority_changed,
                            old_is_priority,
                        ) = await ActivityService.apply_activity_update_in_tx(
                            session,
                            activity=act,
                            request=action.patch,
                            now=db_now,
                        )
                    except ValidationError as exc:
                        raise ProposalExecutionError(
                            status_code=422,
                            code="validation_failed",
                            message=exc.message,
                            record_failed_receipt=True,
                        ) from None
                    primary_activity_id = primary_activity_id or act.id
                    primary_activity_status = act.status.value
                    if is_live:
                        post_commit_effects.append(
                            PostCommitActivityEffect(
                                activity_id=act.id,  # type: ignore[arg-type]
                                kind="live_updated",
                                reason="activity_updated",
                                reschedule_priority=(
                                    act.is_priority_activity
                                    and (reg_close_changed or priority_changed)
                                    and act.registration_close is not None
                                    and act.priority_finalized_at is None
                                ),
                                cancel_priority=(
                                    old_is_priority
                                    and (
                                        not act.is_priority_activity
                                        or act.registration_close is None
                                    )
                                ),
                                reschedule_block_consumption=(
                                    reg_close_changed
                                    and act.registration_close is not None
                                    and act.entry_mode != ActivityEntryMode.WALK_IN
                                ),
                                registration_close=act.registration_close,
                                is_priority_activity=act.is_priority_activity,
                            )
                        )
                    summary_parts.append(f"Updated {act.title}.")

                elif isinstance(action, PublishActivityAction):
                    act = locked_activities[action.activity_id]
                    if act.registration_mode == "TEAM":
                        raise ProposalExecutionError(
                            status_code=422,
                            code="validation_failed",
                            message="Team registration activities are not supported in V2.",
                            record_failed_receipt=True,
                        )
                    if act.status != ActivityStatus.DRAFT:
                        raise ProposalExecutionError(
                            status_code=422,
                            code="validation_failed",
                            message=f"Only DRAFT activities can be published (current: {act.status.value}).",
                            record_failed_receipt=True,
                        )
                    sess_rows = await get_eligible_sessions(
                        session, act.id, include_cancelled=False
                    )
                    if not sess_rows:
                        raise ProposalExecutionError(
                            status_code=422,
                            code="validation_failed",
                            message="Cannot publish activity without any sessions.",
                            record_failed_receipt=True,
                        )
                    earliest = min(ensure_timezone_aware(s.start_time) for s in sess_rows)
                    try:
                        ActivityService.validate_v2_activity_invariants(
                            act,
                            earliest_session_start=earliest,
                            validate_questionnaire=False,
                        )
                    except ValidationError as exc:
                        raise ProposalExecutionError(
                            status_code=422,
                            code="validation_failed",
                            message=exc.message,
                            record_failed_receipt=True,
                        ) from None
                    act.status = ActivityStatus.PUBLISHED
                    act.published_at = db_now
                    act.updated_at = db_now
                    session.add(act)
                    await session.flush()
                    assert act.id is not None
                    primary_activity_id = primary_activity_id or act.id
                    primary_activity_status = act.status.value
                    post_commit_effects.append(
                        PostCommitActivityEffect(
                            activity_id=act.id,
                            kind="published",
                            reason="activity_published",
                            create_group=action.create_group,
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
                    )
                    summary_parts.append(f"Published {act.title}.")

                elif isinstance(action, AddSessionAction):
                    act = locked_activities[action.activity_id]
                    if act.parent_activity_id is not None:
                        raise ProposalExecutionError(
                            status_code=422,
                            code="CHILD_SESSIONS_MANAGED_ON_HOST",
                            message="Manage sessions on the Host activity.",
                            record_failed_receipt=True,
                        )
                    if act.registration_mode == "TEAM":
                        raise ProposalExecutionError(
                            status_code=422,
                            code="validation_failed",
                            message="Team registration activities are not supported in V2.",
                            record_failed_receipt=True,
                        )
                    if act.status in (
                        ActivityStatus.COMPLETED,
                        ActivityStatus.CANCELLED,
                        ActivityStatus.ARCHIVED,
                    ):
                        raise ProposalExecutionError(
                            status_code=422,
                            code="validation_failed",
                            message=f"Cannot add session to {act.status.value} activity.",
                            record_failed_receipt=True,
                        )
                    dup = (
                        await session.exec(
                            select(ActivitySession.id).where(
                                ActivitySession.activity_id == action.activity_id,
                                ActivitySession.session_date == action.session.session_date,
                            )
                        )
                    ).first()
                    if dup is not None:
                        raise ProposalExecutionError(
                            status_code=422,
                            code="validation_failed",
                            message=f"A session already exists on {action.session.session_date.isoformat()}.",
                            record_failed_receipt=True,
                        )
                    existing_min = (
                        await session.exec(
                            select(func.min(ActivitySession.start_time)).where(
                                ActivitySession.activity_id == action.activity_id,
                                ActivitySession.status != SessionStatus.CANCELLED,
                            )
                        )
                    ).one()
                    earliest = action.session.start_time
                    if existing_min is not None:
                        em = ensure_timezone_aware(existing_min)
                        assert em is not None
                        earliest = min(earliest, em)
                    try:
                        ActivityService.validate_v2_activity_invariants(
                            act,
                            earliest_session_start=earliest,
                            validate_questionnaire=False,
                        )
                    except ValidationError as exc:
                        raise ProposalExecutionError(
                            status_code=422,
                            code="validation_failed",
                            message=exc.message,
                            record_failed_receipt=True,
                        ) from None
                    last_sess = (
                        await session.exec(
                            select(ActivitySession)
                            .where(ActivitySession.activity_id == action.activity_id)
                            .order_by(col(ActivitySession.session_number).desc())
                        )
                    ).first()
                    next_num = 1 if last_sess is None else last_sess.session_number + 1
                    new_sess = ActivitySession(
                        activity_id=action.activity_id,
                        session_number=next_num,
                        session_date=action.session.session_date,
                        location=action.session.location,
                        start_time=action.session.start_time,
                        end_time=action.session.end_time,
                        status=SessionStatus.SCHEDULED,
                        created_at=db_now,
                    )
                    session.add(new_sess)
                    await session.flush()
                    assert new_sess.id is not None
                    created_session_ids.append(new_sess.id)
                    await ActivityService._assign_creator_as_volunteer(
                        session=session,
                        activity=act,
                        activity_session=new_sess,
                    )
                    await ActivityService._sync_activity_dates(session, action.activity_id)
                    act.updated_at = db_now
                    session.add(act)
                    await session.flush()
                    primary_activity_id = primary_activity_id or act.id
                    primary_activity_status = act.status.value
                    if act.status in (ActivityStatus.PUBLISHED, ActivityStatus.ACTIVE):
                        post_commit_effects.append(
                            PostCommitActivityEffect(
                                activity_id=action.activity_id,
                                kind="live_updated",
                                reason="session_added",
                            )
                        )
                    summary_parts.append(f"Added Session {next_num} to {act.title}.")

                elif isinstance(action, UpdateSessionAction):
                    act = locked_activities[action.activity_id]
                    if act.parent_activity_id is not None:
                        raise ProposalExecutionError(
                            status_code=422,
                            code="CHILD_SESSIONS_MANAGED_ON_HOST",
                            message="Manage sessions on the Host activity.",
                            record_failed_receipt=True,
                        )
                    if act.registration_mode == "TEAM":
                        raise ProposalExecutionError(
                            status_code=422,
                            code="validation_failed",
                            message="Team registration activities are not supported in V2.",
                            record_failed_receipt=True,
                        )
                    if act.status in (
                        ActivityStatus.COMPLETED,
                        ActivityStatus.CANCELLED,
                        ActivityStatus.ARCHIVED,
                    ):
                        raise ProposalExecutionError(
                            status_code=422,
                            code="validation_failed",
                            message=f"Cannot modify sessions on {act.status.value} activity.",
                            record_failed_receipt=True,
                        )
                    act_sess = await session.get(ActivitySession, action.session_id)
                    if act_sess is None or act_sess.activity_id != action.activity_id:
                        raise ProposalExecutionError(
                            status_code=422,
                            code="validation_failed",
                            message=f"Session {action.session_id} not found on activity {action.activity_id}.",
                            record_failed_receipt=True,
                        )
                    sess_start = ensure_timezone_aware(act_sess.start_time)
                    assert sess_start is not None
                    if act_sess.status == SessionStatus.CANCELLED or sess_start <= db_now:
                        raise ProposalExecutionError(
                            status_code=422,
                            code="validation_failed",
                            message="Cannot modify a cancelled, live, or past session.",
                            record_failed_receipt=True,
                        )
                    dup = (
                        await session.exec(
                            select(ActivitySession.id).where(
                                ActivitySession.activity_id == action.activity_id,
                                ActivitySession.session_date == action.session.session_date,
                                ActivitySession.id != action.session_id,
                            )
                        )
                    ).first()
                    if dup is not None:
                        raise ProposalExecutionError(
                            status_code=422,
                            code="validation_failed",
                            message=f"A session already exists on {action.session.session_date.isoformat()}.",
                            record_failed_receipt=True,
                        )
                    other_min = (
                        await session.exec(
                            select(func.min(ActivitySession.start_time)).where(
                                ActivitySession.activity_id == action.activity_id,
                                ActivitySession.id != action.session_id,
                                ActivitySession.status != SessionStatus.CANCELLED,
                            )
                        )
                    ).one()
                    earliest = action.session.start_time
                    if other_min is not None:
                        om = ensure_timezone_aware(other_min)
                        assert om is not None
                        earliest = min(earliest, om)
                    existing_sess_windows = list(
                        (
                            await session.exec(
                                select(AttendanceWindow).where(
                                    AttendanceWindow.session_id == action.session_id
                                )
                            )
                        ).all()
                    )
                    try:
                        ActivityService.validate_v2_activity_invariants(
                            act,
                            earliest_session_start=earliest,
                            validate_questionnaire=False,
                        )
                        _validate_existing_windows_fit_session(
                            existing_sess_windows,
                            session_date=action.session.session_date,
                            session_start=action.session.start_time,
                            session_end=action.session.end_time,
                        )
                    except ValidationError as exc:
                        raise ProposalExecutionError(
                            status_code=422,
                            code="validation_failed",
                            message=exc.message,
                            record_failed_receipt=True,
                        ) from None
                    act_sess.session_date = action.session.session_date
                    act_sess.start_time = action.session.start_time
                    act_sess.end_time = action.session.end_time
                    act_sess.location = action.session.location
                    session.add(act_sess)
                    await session.flush()
                    await ActivityService._sync_activity_dates(session, action.activity_id)
                    act.updated_at = db_now
                    session.add(act)
                    await session.flush()
                    primary_activity_id = primary_activity_id or act.id
                    primary_activity_status = act.status.value
                    if act.status in (ActivityStatus.PUBLISHED, ActivityStatus.ACTIVE):
                        post_commit_effects.append(
                            PostCommitActivityEffect(
                                activity_id=action.activity_id,
                                kind="live_updated",
                                reason="session_updated",
                            )
                        )
                    summary_parts.append(f"Updated Session {act_sess.session_number} of {act.title}.")

                elif isinstance(action, DeleteSessionAction):
                    act = locked_activities[action.activity_id]
                    if act.parent_activity_id is not None:
                        raise ProposalExecutionError(
                            status_code=422,
                            code="CHILD_SESSIONS_MANAGED_ON_HOST",
                            message="Manage sessions on the Host activity.",
                            record_failed_receipt=True,
                        )
                    if act.registration_mode == "TEAM":
                        raise ProposalExecutionError(
                            status_code=422,
                            code="validation_failed",
                            message="Team registration activities are not supported in V2.",
                            record_failed_receipt=True,
                        )
                    if act.status in (
                        ActivityStatus.COMPLETED,
                        ActivityStatus.CANCELLED,
                        ActivityStatus.ARCHIVED,
                    ):
                        raise ProposalExecutionError(
                            status_code=422,
                            code="validation_failed",
                            message=f"Cannot delete sessions from {act.status.value} activity.",
                            record_failed_receipt=True,
                        )
                    act_sess = await session.get(ActivitySession, action.session_id)
                    if act_sess is None or act_sess.activity_id != action.activity_id:
                        raise ProposalExecutionError(
                            status_code=422,
                            code="validation_failed",
                            message=f"Session {action.session_id} not found on activity {action.activity_id}.",
                            record_failed_receipt=True,
                        )
                    sess_start = ensure_timezone_aware(act_sess.start_time)
                    assert sess_start is not None
                    if act_sess.status == SessionStatus.CANCELLED or sess_start <= db_now:
                        raise ProposalExecutionError(
                            status_code=422,
                            code="validation_failed",
                            message="Cannot delete a cancelled, live, or past session.",
                            record_failed_receipt=True,
                        )
                    if act.status in (ActivityStatus.PUBLISHED, ActivityStatus.ACTIVE):
                        rem_count = int(
                            (
                                await session.exec(
                                    select(func.count(ActivitySession.id)).where(
                                        ActivitySession.activity_id == action.activity_id,
                                        ActivitySession.id != action.session_id,
                                        ActivitySession.status != SessionStatus.CANCELLED,
                                    )
                                )
                            ).one()
                        )
                        if rem_count < 1:
                            raise ProposalExecutionError(
                                status_code=422,
                                code="validation_failed",
                                message="Cannot delete the last remaining session of a published or active activity.",
                                record_failed_receipt=True,
                            )
                    sess_num = act_sess.session_number
                    await session.delete(act_sess)
                    await session.flush()
                    await ActivityService._sync_activity_dates(session, action.activity_id)
                    act.updated_at = db_now
                    session.add(act)
                    await session.flush()
                    primary_activity_id = primary_activity_id or act.id
                    primary_activity_status = act.status.value
                    if act.status in (ActivityStatus.PUBLISHED, ActivityStatus.ACTIVE):
                        post_commit_effects.append(
                            PostCommitActivityEffect(
                                activity_id=action.activity_id,
                                kind="live_updated",
                                reason="session_deleted",
                            )
                        )
                    summary_parts.append(f"Deleted Session {sess_num} from {act.title}.")

                elif isinstance(action, CreateAttendanceWindowAction):
                    act = locked_activities[action.activity_id]
                    if act.status in (ActivityStatus.CANCELLED, ActivityStatus.ARCHIVED):
                        raise ProposalExecutionError(
                            status_code=422,
                            code="validation_failed",
                            message=f"Cannot create attendance window on {act.status.value} activity.",
                            record_failed_receipt=True,
                        )
                    act_sess = await session.get(ActivitySession, action.session_id)
                    if (
                        act_sess is None
                        or act_sess.activity_id != action.activity_id
                        or act_sess.status == SessionStatus.CANCELLED
                    ):
                        raise ProposalExecutionError(
                            status_code=422,
                            code="validation_failed",
                            message=f"Session {action.session_id} not found on activity {action.activity_id}.",
                            record_failed_receipt=True,
                        )
                    try:
                        eff_open, eff_close = _validate_window_times(
                            activity_entry_mode=act.entry_mode,
                            session_date=act_sess.session_date,
                            session_start=act_sess.start_time,
                            session_end=act_sess.end_time,
                            attendance_mode=action.attendance_mode,
                            is_live=action.is_live,
                            duration_minutes=action.duration_minutes,
                            opens_at=action.opens_at,
                            closes_at=action.closes_at,
                            now_utc=db_now,
                        )
                    except ValidationError as exc:
                        raise ProposalExecutionError(
                            status_code=422,
                            code="validation_failed",
                            message=exc.message,
                            record_failed_receipt=True,
                        ) from None

                    existing_windows = list(
                        (
                            await session.exec(
                                select(AttendanceWindow)
                                .where(AttendanceWindow.session_id == action.session_id)
                                .order_by(AttendanceWindow.window_number.asc())
                            )
                        ).all()
                    )
                    overlap = _check_window_overlap(
                        existing_windows, opens_at=eff_open, closes_at=eff_close
                    )
                    if overlap is not None:
                        raise ProposalExecutionError(
                            status_code=409,
                            code="window_overlap",
                            message=(
                                f"Cannot create window: overlaps with Window {overlap.window_number}."
                            ),
                            record_failed_receipt=True,
                        )
                    next_win_num = (
                        max((w.window_number for w in existing_windows), default=0) + 1
                    )
                    new_win = AttendanceWindow(
                        session_id=action.session_id,
                        window_number=next_win_num,
                        qr_token=AttendanceService.generate_qr_token(),
                        opens_at=eff_open,
                        closes_at=eff_close,
                        is_active=True,
                        attendance_mode=action.attendance_mode,
                    )
                    session.add(new_win)
                    await session.flush()
                    assert new_win.id is not None
                    created_window_ids.append(new_win.id)
                    primary_activity_id = primary_activity_id or act.id
                    primary_activity_status = act.status.value
                    summary_parts.append(
                        f"Created {action.attendance_mode.value} attendance window #{next_win_num}."
                    )

                elif isinstance(action, ExtendAttendanceWindowAction):
                    act = locked_activities[action.activity_id]
                    if act.status in (ActivityStatus.CANCELLED, ActivityStatus.ARCHIVED):
                        raise ProposalExecutionError(
                            status_code=422,
                            code="validation_failed",
                            message=f"Cannot extend attendance window on {act.status.value} activity.",
                            record_failed_receipt=True,
                        )
                    win = (
                        await session.exec(
                            select(AttendanceWindow)
                            .options(selectinload(AttendanceWindow.session))
                            .where(AttendanceWindow.id == action.window_id)
                            .with_for_update()
                        )
                    ).first()
                    if (
                        win is None
                        or win.session is None
                        or win.session.activity_id != action.activity_id
                        or win.session.status == SessionStatus.CANCELLED
                    ):
                        raise ProposalExecutionError(
                            status_code=422,
                            code="validation_failed",
                            message=f"Attendance window {action.window_id} not found on an active session of activity {action.activity_id}.",
                            record_failed_receipt=True,
                        )
                    win_open = ensure_timezone_aware(win.opens_at)
                    win_close = ensure_timezone_aware(win.closes_at)
                    assert win_open is not None and win_close is not None
                    new_close = win_close + timedelta(minutes=action.additional_minutes)
                    try:
                        _validate_extended_window_bounds(
                            session_end=win.session.end_time,
                            window_open=win_open,
                            new_close=new_close,
                        )
                    except ValidationError as exc:
                        raise ProposalExecutionError(
                            status_code=422,
                            code="validation_failed",
                            message=exc.message,
                            record_failed_receipt=True,
                        ) from None
                    sibling_windows = list(
                        (
                            await session.exec(
                                select(AttendanceWindow).where(
                                    AttendanceWindow.session_id == win.session_id
                                )
                            )
                        ).all()
                    )
                    overlap = _check_window_overlap(
                        sibling_windows,
                        opens_at=win_open,
                        closes_at=new_close,
                        exclude_window_id=action.window_id,
                    )
                    if overlap is not None:
                        raise ProposalExecutionError(
                            status_code=409,
                            code="window_overlap",
                            message=f"Extending overlaps with Window {overlap.window_number}.",
                            record_failed_receipt=True,
                        )
                    win.closes_at = new_close
                    session.add(win)
                    await session.flush()
                    primary_activity_id = primary_activity_id or act.id
                    primary_activity_status = act.status.value
                    summary_parts.append(
                        f"Extended Window #{win.window_number} by {action.additional_minutes} minutes."
                    )

                elif isinstance(action, ActivateAttendanceWindowAction):
                    act = locked_activities[action.activity_id]
                    if act.status in (ActivityStatus.CANCELLED, ActivityStatus.ARCHIVED):
                        raise ProposalExecutionError(
                            status_code=422,
                            code="validation_failed",
                            message=f"Cannot activate attendance window on {act.status.value} activity.",
                            record_failed_receipt=True,
                        )
                    win = (
                        await session.exec(
                            select(AttendanceWindow)
                            .options(selectinload(AttendanceWindow.session))
                            .where(AttendanceWindow.id == action.window_id)
                            .with_for_update()
                        )
                    ).first()
                    if (
                        win is None
                        or win.session is None
                        or win.session.activity_id != action.activity_id
                        or win.session.status == SessionStatus.CANCELLED
                    ):
                        raise ProposalExecutionError(
                            status_code=422,
                            code="validation_failed",
                            message=f"Attendance window {action.window_id} not found on an active session of activity {action.activity_id}.",
                            record_failed_receipt=True,
                        )
                    win.is_active = True
                    session.add(win)
                    await session.flush()
                    primary_activity_id = primary_activity_id or act.id
                    primary_activity_status = act.status.value
                    summary_parts.append(f"Activated Window #{win.window_number}.")

                elif isinstance(action, DeactivateAttendanceWindowAction):
                    act = locked_activities[action.activity_id]
                    if act.status in (ActivityStatus.CANCELLED, ActivityStatus.ARCHIVED):
                        raise ProposalExecutionError(
                            status_code=422,
                            code="validation_failed",
                            message=f"Cannot deactivate attendance window on {act.status.value} activity.",
                            record_failed_receipt=True,
                        )
                    win = (
                        await session.exec(
                            select(AttendanceWindow)
                            .options(selectinload(AttendanceWindow.session))
                            .where(AttendanceWindow.id == action.window_id)
                            .with_for_update()
                        )
                    ).first()
                    if (
                        win is None
                        or win.session is None
                        or win.session.activity_id != action.activity_id
                        or win.session.status == SessionStatus.CANCELLED
                    ):
                        raise ProposalExecutionError(
                            status_code=422,
                            code="validation_failed",
                            message=f"Attendance window {action.window_id} not found on an active session of activity {action.activity_id}.",
                            record_failed_receipt=True,
                        )
                    win.is_active = False
                    session.add(win)
                    await session.flush()
                    primary_activity_id = primary_activity_id or act.id
                    primary_activity_status = act.status.value
                    summary_parts.append(f"Deactivated Window #{win.window_number}.")

                elif isinstance(action, AssignSessionVolunteersAction):
                    act = locked_activities[action.activity_id]
                    if act.status in (ActivityStatus.CANCELLED, ActivityStatus.ARCHIVED):
                        raise ProposalExecutionError(
                            status_code=422,
                            code="validation_failed",
                            message=f"Cannot assign volunteers on {act.status.value} activity.",
                            record_failed_receipt=True,
                        )
                    act_sess = await session.get(ActivitySession, action.session_id)
                    if (
                        act_sess is None
                        or act_sess.activity_id != action.activity_id
                        or act_sess.status == SessionStatus.CANCELLED
                    ):
                        raise ProposalExecutionError(
                            status_code=422,
                            code="validation_failed",
                            message=f"Session {action.session_id} not found on activity {action.activity_id}.",
                            record_failed_receipt=True,
                        )
                    student_rows = list(
                        (
                            await session.exec(
                                select(Student)
                                .join(User, User.id == Student.user_id)
                                .where(
                                    Student.id.in_(action.student_ids),
                                    User.is_active == True,  # noqa: E712
                                )
                            )
                        ).all()
                    )
                    found_ids = {int(s.id) for s in student_rows if s.id is not None}
                    missing = [sid for sid in action.student_ids if sid not in found_ids]
                    if missing:
                        raise ProposalExecutionError(
                            status_code=422,
                            code="validation_failed",
                            message=f"Student(s) not found or inactive: {missing}.",
                            record_failed_receipt=True,
                        )
                    existing_vols = {
                        v.student_id: v
                        for v in (
                            await session.exec(
                                select(SessionVolunteer).where(
                                    SessionVolunteer.session_id == action.session_id,
                                    SessionVolunteer.student_id.in_(action.student_ids),
                                )
                            )
                        ).all()
                    }
                    newly_added = 0
                    for sid in action.student_ids:
                        existing_vol = existing_vols.get(sid)
                        if existing_vol is None:
                            session.add(
                                SessionVolunteer(
                                    session_id=action.session_id,
                                    student_id=sid,
                                    assigned_by_user_id=caller.id,
                                    is_active=True,
                                )
                            )
                            newly_added += 1
                        elif not existing_vol.is_active:
                            existing_vol.is_active = True
                            existing_vol.assigned_by_user_id = caller.id
                            session.add(existing_vol)
                            newly_added += 1
                        if sid not in assigned_volunteer_student_ids:
                            assigned_volunteer_student_ids.append(sid)
                    await session.flush()
                    primary_activity_id = primary_activity_id or act.id
                    primary_activity_status = act.status.value
                    summary_parts.append(
                        f"Assigned {len(action.student_ids)} volunteer(s) to Session {act_sess.session_number}"
                        + (
                            f" ({newly_added} new)."
                            if newly_added != len(action.student_ids)
                            else "."
                        )
                    )

                elif isinstance(action, RemoveSessionVolunteerAction):
                    act = locked_activities[action.activity_id]
                    if act.status in (ActivityStatus.CANCELLED, ActivityStatus.ARCHIVED):
                        raise ProposalExecutionError(
                            status_code=422,
                            code="validation_failed",
                            message=f"Cannot remove volunteers on {act.status.value} activity.",
                            record_failed_receipt=True,
                        )
                    act_sess = await session.get(ActivitySession, action.session_id)
                    if act_sess is None or act_sess.activity_id != action.activity_id:
                        raise ProposalExecutionError(
                            status_code=422,
                            code="validation_failed",
                            message=f"Session {action.session_id} not found on activity {action.activity_id}.",
                            record_failed_receipt=True,
                        )
                    vol = (
                        await session.exec(
                            select(SessionVolunteer).where(
                                SessionVolunteer.session_id == action.session_id,
                                SessionVolunteer.student_id == action.student_id,
                            )
                        )
                    ).first()
                    if vol is None:
                        raise ProposalExecutionError(
                            status_code=422,
                            code="validation_failed",
                            message=f"Student {action.student_id} is not assigned as a volunteer for Session {act_sess.session_number}.",
                            record_failed_receipt=True,
                        )
                    await session.delete(vol)
                    await session.flush()
                    primary_activity_id = primary_activity_id or act.id
                    primary_activity_status = act.status.value
                    summary_parts.append(
                        f"Removed volunteer from Session {act_sess.session_number}."
                    )

            # Refresh post-commit effect snapshots from final committed-to-be activity state
            # so bundles like `[publish_activity, update_activity]` never use stale metadata.
            final_effects: list[PostCommitActivityEffect] = []
            for eff in post_commit_effects:
                final_act = locked_activities.get(eff.activity_id)
                if final_act is not None:
                    final_effects.append(
                        replace(
                            eff,
                            title=final_act.title,
                            description=final_act.description,
                            org_id=final_act.org_id,
                            entry_mode=(
                                final_act.entry_mode.value
                                if hasattr(final_act.entry_mode, "value")
                                else str(final_act.entry_mode)
                            ),
                            start_date=final_act.start_date,
                            registration_close=final_act.registration_close,
                            is_priority_activity=final_act.is_priority_activity,
                        )
                    )
                else:
                    final_effects.append(eff)

            # 5. Finalize receipt with execution_result inside the EXACT SAME transaction, then COMMIT.
            result_out = ProposalExecutionResultOut(
                summary=" ".join(summary_parts) or "Changes applied.",
                activity_id=primary_activity_id,
                activity_status=primary_activity_status,
                created_session_ids=created_session_ids,
                created_window_ids=created_window_ids,
                assigned_volunteer_student_ids=assigned_volunteer_student_ids,
                group_conversation_id=None,
            )
            receipt_row = await session.get(AIApprovalReceipt, claimed_id)
            assert receipt_row is not None
            receipt_row.execution_result = result_out.model_dump(mode="json")
            session.add(receipt_row)
            await session.commit()
            await session.refresh(receipt_row)

            return ProposalExecutionOutcome(
                receipt=receipt_row,
                execution_result=result_out,
                idempotent_replay=False,
                post_commit_effects=final_effects,
            )

    exec_error: Optional[ProposalExecutionError] = None
    try:
        async with session_maker() as session:
            try:
                return await _run_in_tx(session)
            except BaseException:
                await session.rollback()
                raise
    except ProposalExecutionError as exc:
        exec_error = exc

    assert exec_error is not None
    if exec_error.record_failed_receipt and exec_error.receipt is None:
        exec_error.receipt = await _record_failed_receipt(
            session_maker,
            proposal_id=proposal_id,
            revision=revision,
            user_id=caller.id,
            org_id=org_id,
            variant=variant,
            content_hash=recomputed_hash,
            idempotency_key=idempotency_key,
            error_code=exec_error.code,
            error_message=exec_error.message,
        )
    raise exec_error
