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

import asyncio
from collections import defaultdict
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta, timezone
import hmac
import json
import logging
from types import SimpleNamespace
from typing import Any, Awaitable, Callable, Literal, Mapping, Optional, Sequence
import uuid

from pydantic import ValidationError as PydanticValidationError
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import selectinload
from sqlmodel import col, func, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.ai.client import AIEngineClient, AIEngineUnavailableError
from app.core.config import settings
from app.core.constants import ATTENDANCE_EARLY_OPENING_MINUTES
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
from app.models.activity import Activity
from app.models.activity_registration import ActivityRegistration
from app.models.activity_session import ActivitySession
from app.models.attendance_window import AttendanceWindow
from app.models.enums import (
    ActivityEntryMode,
    ActivityStatus,
    AttendanceMode,
    OrgRole,
    RegistrationStatus,
    SessionStatus,
    UserType,
    WaitlistStatus,
)
from app.models.messaging import (
    AIApprovalReceipt,
    MessagingGroup,
    MessagingGroupActivity,
)
from app.models.organization import Organization
from app.models.organization_power_grant import OrganizationPowerGrant
from app.models.organization_role import OrganizationRole
from app.models.registration_waitlist import RegistrationWaitlist
from app.models.scheduled_action import ScheduledAction, ScheduledActionEvent
from app.models.session_volunteer import SessionVolunteer
from app.models.student import Student
from app.models.user import User
from app.schemas.ai_tools_v2 import (
    EXTERNAL_EXECUTION_ACTION_TYPES,
    SCHEDULE_CREATION_ACTION_TYPES,
    SCHEDULE_MANAGEMENT_ACTION_TYPES,
    SCHEDULER_ACTION_TYPES,
    VERSIONED_SCHEDULE_ACTION_TYPES,
    ActivateAttendanceWindowAction,
    AddGroupKnowledgeAction,
    AddOrgGroupLeaderAction,
    AddOrgMemberAction,
    AddSessionAction,
    AfterScheduleTrigger,
    AnswerGroupEscalationAction,
    AssignActingPresidentAction,
    AssignSessionVolunteersAction,
    AtTimeTrigger,
    CancelScheduledActionAction,
    CreateActivityBundleAction,
    CreateAttendanceWindowAction,
    CreatedRoleActivityOut,
    DeactivateAttendanceWindowAction,
    DeleteSessionAction,
    DismissGroupEscalationAction,
    ExtendAttendanceWindowAction,
    GrantPowerRequestPayload,
    GroupDeliveryErrorOut,
    GroupDeliveryItemOut,
    GroupLeaderRequestPayload,
    HydratedActivityOut,
    HydratedEntitiesOut,
    HydratedEscalationOut,
    HydratedGroupOut,
    HydratedKnowledgeOut,
    HydratedOrgMemberOut,
    HydratedPowerPresetOut,
    HydratedScheduledActionOut,
    HydratedSessionOut,
    LaunchNoticeSpec,
    PostGroupNoticeAction,
    PostNoticeRequestPayload,
    ProposalDecisionOverrides,
    ProposalExecutionResultOut,
    ProposalValidationErrorItem,
    ProposalVariant,
    PublishActivityAction,
    PublishActivityRequestPayload,
    RelatedRoleSpec,
    RelativeToEventTrigger,
    RemoveGroupKnowledgeAction,
    RemoveOrgMemberAction,
    RemoveSessionVolunteerAction,
    RescheduleScheduledActionAction,
    ResolveGroupConflictAction,
    ResumeScheduledActionAction,
    RevokeActingPresidentAction,
    SchedulableAction,
    SchedulablePostGroupNoticeAction,
    SchedulablePostNoticeRequestPayload,
    ScheduleActionAction,
    ScheduleActionRequestPayload,
    StudentSearchItemOut,
    SubmitPresidentRequestAction,
    UpdateActivityAction,
    UpdateGroupKnowledgeAction,
    UpdateOrgMemberPowersAction,
    UpdateOrgMemberTitleAction,
    UpdateSessionAction,
    V2Action,
    ValidateProposalInput,
    ValidateProposalOut,
    build_receipt_idempotency_key,
    compute_activity_facts_version,
    compute_activity_version,
    compute_proposal_content_hash,
    compute_scheduled_payload_hash,
    format_campus_local_label,
    format_notice_wire_text,
    is_activity_recent_for_group,
    normalize_decision_overrides,
    serialize_v2_action,
    validate_questionnaire_schema,
)
from app.services.activity_service import ActivityService
from app.services.activity_cluster_service import (
    create_role_in_tx,
    get_cluster_members,
    get_eligible_sessions,
    lock_cluster_activities_root_first,
    resolve_host_id,
    sync_cluster_dates_in_tx,
    sync_cluster_redis_caches,
    validate_host_session_change_for_cluster,
)
from app.services.attendance_service import AttendanceService
from app.services import org_member_service
from app.services.permission_service import (
    POWER_ACTIVITY_CREATE,
    POWER_ACTIVITY_EDIT,
    POWER_ACTIVITY_PUBLISH,
    POWER_ATTENDANCE_MANAGE,
    POWER_GROUP_ASSISTANT_MANAGE,
    POWER_GROUP_NOTICE_SEND,
    POWER_PERSONAL_ASSISTANT_USE,
    POWER_VOLUNTEER_MANAGE,
    PermissionService,
)
from app.services.power_catalog import (
    POWER_PRESETS,
    expand_implied_powers,
)
from app.utils.datetime_utils import ensure_timezone_aware

logger = logging.getLogger(__name__)

AUTH_ORG_MANAGE_MEMBERS = "org.manage_members"
AUTH_ORG_REAL_PRESIDENT = "org.real_president"
_LINKABLE_EXCLUDED_STATUSES = (ActivityStatus.CANCELLED, ActivityStatus.ARCHIVED)
_EXPIRES_AT_MIN_LEAD_SECONDS = 60
_MESSAGING_CONCURRENCY = 5
_MESSAGING_PER_GROUP_TIMEOUT = 3.0
_MESSAGING_OVERALL_TIMEOUT = 10.0
_MAX_METADATA_BYTES = 4096

_PROPOSAL_CONFLICT_409_CODES: frozenset[str] = frozenset(
    {
        "stale_activity",
        "window_overlap",
        "content_hash_mismatch",
        "request_limit_reached",
        "acting_president_active",
        "stale_schedule_time",
        "schedule_time_passed",
        "schedule_limit_reached",
        "stale_scheduled_action",
        "schedule_paused_stale",
        "delivery_already_started",
        "activity_cancelled",
        "feature_disabled",
        "schedule_terminal",
        "schedule_not_paused",
        "already_running",
        "waiting_parent",
    }
)
_PROPOSAL_FORBIDDEN_403_CODES: frozenset[str] = frozenset(
    {"permission_denied", "not_group_leader", "not_group_member"}
)


def proposal_error_status_code(err_code: str) -> int:
    """Centralized HTTP status mapping for proposal & receipt replay error codes."""
    if err_code in _PROPOSAL_CONFLICT_409_CODES:
        return 409
    if err_code in _PROPOSAL_FORBIDDEN_403_CODES:
        return 403
    return 422


def is_external_execution_bundle(actions: Sequence[V2Action]) -> bool:
    """Return True iff the proposal executes via two-phase external Messaging/AI HTTP."""
    return any(a.type in EXTERNAL_EXECUTION_ACTION_TYPES for a in actions)


def required_power_for_action(action: V2Action | SchedulableAction) -> str:
    """Map any typed V2 / V3-M2 / V3-S1 action to its C6 power or governance sentinel."""
    if isinstance(action, ScheduleActionAction):
        return required_power_for_action(action.action)
    if isinstance(
        action,
        (
            RescheduleScheduledActionAction,
            CancelScheduledActionAction,
            ResumeScheduledActionAction,
        ),
    ):
        return POWER_PERSONAL_ASSISTANT_USE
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
    if isinstance(action, (PostGroupNoticeAction, SchedulablePostGroupNoticeAction)):
        return POWER_GROUP_NOTICE_SEND
    if isinstance(
        action,
        (
            AnswerGroupEscalationAction,
            ResolveGroupConflictAction,
            DismissGroupEscalationAction,
            AddGroupKnowledgeAction,
            UpdateGroupKnowledgeAction,
            RemoveGroupKnowledgeAction,
        ),
    ):
        return POWER_GROUP_ASSISTANT_MANAGE
    if isinstance(
        action,
        (
            AddOrgMemberAction,
            UpdateOrgMemberPowersAction,
            UpdateOrgMemberTitleAction,
            RemoveOrgMemberAction,
            AddOrgGroupLeaderAction,
        ),
    ):
        return AUTH_ORG_MANAGE_MEMBERS
    if isinstance(action, (AssignActingPresidentAction, RevokeActingPresidentAction)):
        return AUTH_ORG_REAL_PRESIDENT
    if isinstance(action, SubmitPresidentRequestAction):
        return POWER_PERSONAL_ASSISTANT_USE
    raise ValueError(f"Unsupported action type: {type(action).__name__}")


async def check_action_authorization(
    session: AsyncSession,
    actor: User,
    org_id: int,
    action: V2Action | SchedulableAction,
) -> Optional[str]:
    """Return missing power/governance sentinel if `actor` lacks authority, else None."""
    req = required_power_for_action(action)
    if req == AUTH_ORG_MANAGE_MEMBERS:
        if not await PermissionService.can_manage_org_members(session, actor, org_id):
            return AUTH_ORG_MANAGE_MEMBERS
        return None
    if req == AUTH_ORG_REAL_PRESIDENT:
        if not await PermissionService.is_real_president(session, actor, org_id):
            return AUTH_ORG_REAL_PRESIDENT
        return None
    if not await PermissionService.can(session, actor, req, org_id=org_id):
        return req
    return None


def _normalize_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _truncate_utf8(text: str, max_bytes: int) -> str:
    if max_bytes <= 0:
        return ""
    encoded = text.encode("utf-8")
    if len(encoded) <= max_bytes:
        return text
    ellipsis = "…"
    ellipsis_bytes = ellipsis.encode("utf-8")
    if max_bytes <= len(ellipsis_bytes):
        return encoded[:max_bytes].decode("utf-8", errors="ignore")
    cut = encoded[: max_bytes - len(ellipsis_bytes)].decode("utf-8", errors="ignore")
    return f"{cut}{ellipsis}"


def _build_org_notice_metadata(
    *,
    org_id: int,
    org_name: str,
    title: Optional[str],
    proposal_id: Optional[uuid.UUID] = None,
    scheduled_action_id: Optional[uuid.UUID] = None,
) -> dict[str, Any]:
    """Build Schema-v6 compliant `org_notice` metadata (<= 4096 UTF-8 B, depth <= 6, no floats)."""
    clean_org = _truncate_utf8((org_name or "").strip(), 256)
    meta: dict[str, Any] = {
        "v": 1,
        "kind": "org_notice",
        "skipKnowledgeExtraction": True,
        "orgId": int(org_id),
        "orgName": clean_org,
    }
    if proposal_id is not None:
        meta["proposalId"] = str(proposal_id)
    if scheduled_action_id is not None:
        meta["scheduledActionId"] = str(scheduled_action_id)
    if title is not None and title.strip():
        meta["title"] = _truncate_utf8(title.strip(), 360)

    def _byte_len(payload: dict[str, Any]) -> int:
        return len(
            json.dumps(payload, separators=(",", ":"), ensure_ascii=False, sort_keys=True).encode(
                "utf-8"
            )
        )

    if _byte_len(meta) > _MAX_METADATA_BYTES:
        if "title" in meta:
            meta["title"] = _truncate_utf8(str(meta["title"]), 120)
        if _byte_len(meta) > _MAX_METADATA_BYTES:
            meta["orgName"] = _truncate_utf8(clean_org, 120)
    return meta


def _build_group_reply_metadata(
    *,
    kind: Literal["escalation_reply", "conflict_clarification"],
    org_id: int,
    proposal_id: uuid.UUID,
) -> dict[str, Any]:
    return {
        "v": 1,
        "kind": kind,
        "skipKnowledgeExtraction": True,
        "orgId": int(org_id),
        "proposalId": str(proposal_id),
    }


def _derive_notice_knowledge(
    action: (
        PostGroupNoticeAction
        | PostNoticeRequestPayload
        | SchedulablePostGroupNoticeAction
        | SchedulablePostNoticeRequestPayload
        | LaunchNoticeSpec
    ),
    *,
    default_topic: Optional[str] = None,
) -> tuple[str, str, bool]:
    """Return `(topic, statement, was_truncated)` for notice knowledge sync."""
    topic = (action.knowledge_topic or action.title or default_topic or "Announcement").strip()[:120]
    if action.knowledge_statement is not None:
        return topic, action.knowledge_statement.strip(), False
    raw = action.text.strip()
    if len(raw) > 1000:
        return topic, raw[:999] + "…", True
    return topic, raw, False


async def _resolve_real_president(
    session: AsyncSession,
    org_id: int,
) -> Optional[tuple[OrganizationRole, Student, User]]:
    """Deterministically resolve the active Real President (`is_acting=False`) of `org_id`."""
    row = (
        await session.exec(
            select(OrganizationRole, Student, User)
            .join(Student, Student.id == OrganizationRole.student_id)
            .join(User, User.id == Student.user_id)
            .where(
                OrganizationRole.org_id == org_id,
                OrganizationRole.role == OrgRole.PRESIDENT,
                OrganizationRole.is_acting == False,  # noqa: E712
                OrganizationRole.is_active == True,  # noqa: E712
                User.is_active == True,  # noqa: E712
            )
            .order_by(
                OrganizationRole.assigned_at.desc().nulls_last(),
                OrganizationRole.id.desc(),
            )
            .limit(1)
        )
    ).first()
    if row is None:
        return None
    return row[0], row[1], row[2]


async def _load_group_primary_activity_ids(
    session: AsyncSession,
    group_ids: Sequence[uuid.UUID],
) -> dict[uuid.UUID, list[int]]:
    if not group_ids:
        return {}
    rows = (
        await session.exec(
            select(MessagingGroupActivity.group_id, MessagingGroupActivity.activity_id)
            .where(MessagingGroupActivity.group_id.in_(list(group_ids)))
            .order_by(MessagingGroupActivity.created_at.asc(), MessagingGroupActivity.activity_id.asc())
        )
    ).all()
    out: dict[uuid.UUID, list[int]] = defaultdict(list)
    for gid, aid in rows:
        out[gid].append(int(aid))
    return out


def _parse_json_error(body: bytes, default_code: str) -> tuple[str, str]:
    try:
        parsed = json.loads(body.decode("utf-8"))
        if isinstance(parsed, dict):
            code = str(parsed.get("error") or default_code)[:64]
            msg = str(parsed.get("message") or code.replace("_", " "))[:500]
            return code, msg
    except Exception:
        pass
    return default_code, default_code.replace("_", " ")


@dataclass(frozen=True)
class _PhaseBMessagingCheck:
    action_index: int
    target_user_id: str
    group_id: str
    conversation_id: str
    group_name: str
    check_kind: Literal[
        "notice_manager",
        "assistant_member",
        "president_notice_manager",
        "already_group_leader_check",
        "requester_notice_already_leader_check",
        "hydrate_member_count",
    ]
    field_name: str


@dataclass(frozen=True)
class _PhaseBAIEscalationCheck:
    action_index: int
    group_id: str
    conversation_id: str
    escalation_id: int
    expected_kind: Literal["question", "conflict", "any"]
    resolution_action: Optional[Literal["choose_item", "confirm_core"]] = None
    winning_item_id: Optional[int] = None


@dataclass(frozen=True)
class _PhaseBAIKnowledgeCheck:
    action_index: int
    group_id: str
    conversation_id: str
    item_id: int


@dataclass(frozen=True)
class _PhaseBMemberRequestCapCheck:
    action_index: int
    org_id: int
    requested_by_user_id: str


@dataclass
class DryRunPhaseAResult:
    """Intermediate output of Phase A (`READ ONLY` DB TX) passed to Phase B HTTP checks."""

    out: ValidateProposalOut
    is_create_bundle: bool
    actor_id: str
    messaging_checks: list[_PhaseBMessagingCheck] = field(default_factory=list)
    ai_escalation_checks: list[_PhaseBAIEscalationCheck] = field(default_factory=list)
    ai_knowledge_checks: list[_PhaseBAIKnowledgeCheck] = field(default_factory=list)
    member_request_cap_checks: list[_PhaseBMemberRequestCapCheck] = field(default_factory=list)
    # Optional metadata for `submit_president_request` inner dry-run execution:
    president_user_id: Optional[str] = None
    president_name: Optional[str] = None
    concrete_inner_action: Optional[V2Action] = None
    inner_expected_versions: dict[str, str] = field(default_factory=dict)
    inner_warnings: list[str] = field(default_factory=list)
    already_leader_group_cids: list[str] = field(default_factory=list)
    requester_already_notice_cids: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class PostCommitNoticeGroupSnap:
    group_id: str
    conversation_id: str
    name: str
    assistant_enabled: bool


@dataclass(frozen=True)
class PostCommitNoticeEffect:
    """Deferred Phase 2 Official Notice delivery after a committed launch/publish TX."""

    proposal_id: uuid.UUID
    revision: int
    org_id: int
    org_name: str
    activity_id: Optional[int]
    activity_title: str
    title: Optional[str]
    text: str
    save_as_knowledge: bool
    knowledge_topic: Optional[str]
    knowledge_statement: Optional[str]
    include_created_group: bool
    target_groups: tuple[PostCommitNoticeGroupSnap, ...]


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
    registration_mode: str = "INDIVIDUAL"
    notify_students: bool = True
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
    post_commit_notice: Optional[PostCommitNoticeEffect] = None


def _normalize_override_comparable(
    ov: Optional[ProposalDecisionOverrides],
) -> Optional[
    tuple[
        Optional[bool],
        Optional[frozenset[str]],
        Optional[bool],
        Optional[bool],
        Optional[bool],
    ]
]:
    norm = normalize_decision_overrides(ov)
    if norm is None:
        return None
    cids = (
        frozenset(norm.selected_notice_conversation_ids)
        if norm.selected_notice_conversation_ids is not None
        else None
    )
    return (
        norm.send_notice,
        cids,
        norm.save_as_knowledge,
        norm.create_group,
        norm.publish_children,
    )


def decision_overrides_match(
    existing_execution_result: Optional[Mapping[str, Any]],
    requested_overrides: Optional[ProposalDecisionOverrides],
) -> bool:
    """Return True iff `requested_overrides` matches the receipt's persisted `applied_overrides`."""
    existing_ov: Optional[ProposalDecisionOverrides] = None
    if isinstance(existing_execution_result, Mapping):
        raw_ov = existing_execution_result.get("applied_overrides")
        if raw_ov is not None:
            existing_ov = ProposalDecisionOverrides.model_validate(raw_ov)
    return _normalize_override_comparable(existing_ov) == _normalize_override_comparable(
        requested_overrides
    )


@dataclass(frozen=True)
class _ResolvedDecisionOverrides:
    applied_overrides: Optional[ProposalDecisionOverrides] = None
    send_notice: Optional[bool] = None
    selected_notice_cids: Optional[list[str]] = None
    save_as_knowledge: Optional[bool] = None
    create_group: Optional[bool] = None
    publish_children: Optional[bool] = None


def _resolve_and_validate_decision_overrides(
    *,
    actions: Sequence[V2Action],
    variant: ProposalVariant,
    overrides: Optional[ProposalDecisionOverrides],
) -> _ResolvedDecisionOverrides:
    """Strictly validate contextual narrowing `ProposalDecisionOverrides` before execution."""
    norm = normalize_decision_overrides(overrides)
    if norm is None:
        return _ResolvedDecisionOverrides()

    def _bad(msg: str) -> ProposalExecutionError:
        return ProposalExecutionError(
            status_code=422,
            code="invalid_override",
            message=msg,
            record_failed_receipt=False,
        )

    launch_actions = [
        a
        for a in actions
        if isinstance(a, (CreateActivityBundleAction, PublishActivityAction))
    ]
    notice_launch_actions = [
        a for a in launch_actions if a.post_publish_notice is not None
    ]
    standalone_notice = (
        actions[0]
        if len(actions) == 1 and isinstance(actions[0], PostGroupNoticeAction)
        else None
    )

    if norm.create_group is not None:
        if not launch_actions:
            raise _bad("'create_group' override is only supported for activity creation or publish proposals.")
        if variant == "draft" and norm.create_group is True:
            raise _bad("Cannot enable 'create_group' when saving an activity as draft.")

    if norm.publish_children is not None:
        if not launch_actions:
            raise _bad("'publish_children' override is only supported for activity creation or publish proposals.")
        if variant == "draft" and norm.publish_children is True:
            raise _bad("Cannot enable 'publish_children' when saving an activity as draft.")

    canonical_selected_cids: Optional[list[str]] = None

    if standalone_notice is not None:
        if norm.send_notice is False:
            raise _bad("Use decision='cancel' instead of send_notice=false on a standalone notice proposal.")
        if norm.selected_notice_conversation_ids is not None:
            proposed_set = set(standalone_notice.conversation_ids)
            unknown = [
                c for c in norm.selected_notice_conversation_ids if c not in proposed_set
            ]
            if unknown:
                raise _bad(
                    "selected_notice_conversation_ids contains group(s) not present in the proposed notice."
                )
            selected_set = set(norm.selected_notice_conversation_ids)
            canonical_selected_cids = [
                c for c in standalone_notice.conversation_ids if c in selected_set
            ]
            if not canonical_selected_cids:
                raise _bad("At least one recipient group must remain selected for a group notice.")
    elif notice_launch_actions:
        launch_act = notice_launch_actions[0]
        assert launch_act.post_publish_notice is not None
        notice = launch_act.post_publish_notice
        proposed_set = set(notice.conversation_ids)

        if norm.selected_notice_conversation_ids is not None:
            unknown = [
                c for c in norm.selected_notice_conversation_ids if c not in proposed_set
            ]
            if unknown:
                raise _bad(
                    "selected_notice_conversation_ids contains group(s) not present in the proposed notice."
                )
            selected_set = set(norm.selected_notice_conversation_ids)
            canonical_selected_cids = [
                c for c in notice.conversation_ids if c in selected_set
            ]

        if variant == "draft":
            if norm.send_notice is True:
                raise _bad("Cannot enable 'send_notice' when saving an activity as draft.")
            if norm.save_as_knowledge is True:
                raise _bad("Cannot enable 'save_as_knowledge' when saving an activity as draft.")
            if norm.selected_notice_conversation_ids is not None:
                raise _bad("Cannot set 'selected_notice_conversation_ids' when saving an activity as draft.")
        else:
            effective_send = True if norm.send_notice is None else norm.send_notice
            effective_create_grp = (
                launch_act.create_group if norm.create_group is None else norm.create_group
            )
            if (
                effective_send
                and canonical_selected_cids is not None
                and len(canonical_selected_cids) == 0
                and not (effective_create_grp and notice.include_created_group)
            ):
                raise _bad(
                    "Select at least one notice recipient group or set send_notice=false to skip announcing."
                )
            if norm.save_as_knowledge is True and not effective_send:
                raise _bad("Cannot enable 'save_as_knowledge' when 'send_notice' is false.")
    else:
        if norm.send_notice is True:
            raise _bad("Cannot enable 'send_notice' when no post_publish_notice was proposed.")
        if norm.selected_notice_conversation_ids is not None:
            raise _bad("Cannot set 'selected_notice_conversation_ids' when no notice was proposed.")
        if norm.save_as_knowledge is True:
            raise _bad("Cannot enable 'save_as_knowledge' when no notice was proposed.")

    canonical_ov = ProposalDecisionOverrides(
        send_notice=norm.send_notice,
        selected_notice_conversation_ids=canonical_selected_cids,
        save_as_knowledge=norm.save_as_knowledge,
        create_group=norm.create_group,
        publish_children=norm.publish_children,
    )
    return _ResolvedDecisionOverrides(
        applied_overrides=normalize_decision_overrides(canonical_ov),
        send_notice=canonical_ov.send_notice,
        selected_notice_cids=canonical_selected_cids,
        save_as_knowledge=canonical_ov.save_as_knowledge,
        create_group=canonical_ov.create_group,
        publish_children=canonical_ov.publish_children,
    )


def _resolve_team_grace_seconds(
    registration_mode: str, explicit_grace: Optional[int]
) -> Optional[int]:
    if registration_mode != "TEAM":
        return explicit_grace
    if explicit_grace is not None:
        return explicit_grace
    if settings.TEAM_MEMBERSHIP_GRACE_MINUTES:
        return settings.TEAM_MEMBERSHIP_GRACE_MINUTES * 60
    return None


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


async def validate_proposal_phase_a_in_readonly_tx(
    session: AsyncSession,
    *,
    actor: User,
    request: ValidateProposalInput,
    now_utc: Optional[datetime] = None,
) -> DryRunPhaseAResult:
    """Phase A of two-phase dry-run validation (strictly PostgreSQL `READ ONLY`, zero HTTP)."""
    if not await PermissionService.can(session, actor, POWER_PERSONAL_ASSISTANT_USE):
        raise AuthorizationError("Actor does not hold personal_assistant.use permission")
    if not await PermissionService.can(
        session, actor, POWER_PERSONAL_ASSISTANT_USE, org_id=request.org_id
    ):
        raise AuthorizationError(
            f"Actor is not authorized for organization {request.org_id}"
        )

    for action in request.actions:
        if isinstance(action, PostGroupNoticeAction) or (
            isinstance(action, ScheduleActionAction)
            and isinstance(action.action, SchedulablePostGroupNoticeAction)
        ):
            # Missing `group_notice.send` returns structured `missing_power` error so AI Engine
            # can pivot to `submit_president_request`, while cross-org access stays 403.
            continue
        missing_auth = await check_action_authorization(
            session, actor, request.org_id, action
        )
        if missing_auth is not None:
            raise AuthorizationError(
                f"Actor lacks '{missing_auth}' for organization {request.org_id}"
            )

    now_utc = _normalize_utc(now_utc) or datetime.now(timezone.utc)
    errors: list[ProposalValidationErrorItem] = []
    warnings: list[str] = []
    publish_blockers: list[str] = []
    expected_versions: dict[str, str] = {}
    expected_facts_versions: dict[str, str] = {}
    hydrated_activities: dict[int, HydratedActivityOut] = {}
    hydrated_sessions: dict[int, HydratedSessionOut] = {}
    hydrated_students: dict[int, StudentSearchItemOut] = {}
    hydrated_groups: dict[str, HydratedGroupOut] = {}
    hydrated_org_members: dict[int, HydratedOrgMemberOut] = {}
    hydrated_presets: dict[str, HydratedPowerPresetOut] = {}
    hydrated_scheduled_actions: dict[str, HydratedScheduledActionOut] = {}

    messaging_checks: list[_PhaseBMessagingCheck] = []
    ai_escalation_checks: list[_PhaseBAIEscalationCheck] = []
    ai_knowledge_checks: list[_PhaseBAIKnowledgeCheck] = []
    member_request_cap_checks: list[_PhaseBMemberRequestCapCheck] = []
    president_user_id: Optional[str] = None
    president_name: Optional[str] = None
    concrete_inner_action: Optional[V2Action] = None
    inner_expected_versions: dict[str, str] = {}
    inner_warnings: list[str] = []
    already_leader_group_cids: list[str] = []
    requester_already_notice_cids: list[str] = []

    # Feature-flag gate for Slice 1 scheduler actions & member-requested schedules
    uses_scheduler = any(
        (a.type in SCHEDULER_ACTION_TYPES)
        or (
            isinstance(a, SubmitPresidentRequestAction)
            and isinstance(a.requested_action, ScheduleActionRequestPayload)
        )
        for a in request.actions
    )
    if uses_scheduler and not settings.AI_SCHEDULER_SLICE1_ENABLED:
        out_disabled = ValidateProposalOut(
            valid=False,
            allowed_variants=[],
            errors=[
                ProposalValidationErrorItem(
                    action_index=0,
                    field="type",
                    code="feature_disabled",
                    message="Scheduled actions are not enabled.",
                )
            ],
        )
        return DryRunPhaseAResult(
            out=out_disabled,
            is_create_bundle=False,
            actor_id=actor.id,
        )

    # In-memory virtual state for multi-action bundle simulation
    virtual_activities: dict[int, SimpleNamespace] = {}
    virtual_sessions_by_act: dict[int, list[SimpleNamespace]] = {}
    virtual_windows_by_session: dict[int, list[SimpleNamespace]] = {}
    virtual_volunteers_by_session: dict[int, set[int]] = {}
    initial_version_by_act: dict[int, str] = {}
    initial_facts_version_by_act: dict[int, str] = {}
    virtual_org_members: dict[int, SimpleNamespace] = {}
    loaded_students_by_id: dict[int, Optional[Student]] = {}

    async def _load_student(student_id: int) -> Optional[Student]:
        if student_id not in loaded_students_by_id:
            stu = (
                await session.exec(
                    select(Student)
                    .options(selectinload(Student.user))  # pyright: ignore[reportArgumentType]
                    .where(Student.id == student_id)
                )
            ).first()
            loaded_students_by_id[student_id] = stu
            if stu is not None and stu.id is not None and stu.user is not None:
                hydrated_students[int(stu.id)] = StudentSearchItemOut(
                    student_id=int(stu.id),
                    university_id=stu.student_id,
                    name=stu.user.name,
                    department=(
                        stu.department.value
                        if hasattr(stu.department, "value")
                        else str(stu.department)
                    ),
                    year=stu.year,
                )
        return loaded_students_by_id[student_id]

    async def _load_org_member_state(student_id: int) -> SimpleNamespace:
        if student_id in virtual_org_members:
            return virtual_org_members[student_id]
        role_rows = list(
            (
                await session.exec(
                    select(OrganizationRole).where(
                        OrganizationRole.org_id == request.org_id,
                        OrganizationRole.student_id == student_id,
                        OrganizationRole.is_active == True,  # noqa: E712
                    )
                )
            ).all()
        )
        member_row = next((r for r in role_rows if r.role == OrgRole.MEMBER), None)
        is_real_pres = any(
            r.role == OrgRole.PRESIDENT and not r.is_acting for r in role_rows
        )
        is_acting_pres = any(
            r.role == OrgRole.PRESIDENT and r.is_acting for r in role_rows
        )
        grant_rows = list(
            (
                await session.exec(
                    select(OrganizationPowerGrant.power).where(
                        OrganizationPowerGrant.org_id == request.org_id,
                        OrganizationPowerGrant.student_id == student_id,
                        OrganizationPowerGrant.revoked_at.is_(None),
                        sa.or_(
                            OrganizationPowerGrant.expires_at.is_(None),
                            OrganizationPowerGrant.expires_at > now_utc,
                        ),
                    )
                )
            ).all()
        )
        direct_powers = sorted(set(grant_rows))
        effective_powers = sorted(expand_implied_powers(direct_powers))
        if member_row is not None or is_acting_pres or is_real_pres:
            hydrated_org_members[student_id] = HydratedOrgMemberOut(
                student_id=student_id,
                display_title=member_row.display_title if member_row is not None else None,
                is_acting_president=is_acting_pres,
                direct_powers=direct_powers,
                effective_powers=effective_powers,
            )
        state = SimpleNamespace(
            is_real_president=is_real_pres,
            is_acting_president=is_acting_pres,
            is_member=(member_row is not None),
            display_title=member_row.display_title if member_row is not None else None,
            direct_powers=set(direct_powers),
        )
        virtual_org_members[student_id] = state
        return state

    def _hydrate_preset(preset_id: Optional[str]) -> None:
        if preset_id and preset_id in POWER_PRESETS and preset_id not in hydrated_presets:
            p = POWER_PRESETS[preset_id]
            hydrated_presets[preset_id] = HydratedPowerPresetOut(
                id=p.id,
                label=p.label,
                direct_powers=list(p.direct_powers),
                effective_powers=list(p.effective_powers),
            )

    def _validate_expires_at(
        idx_num: int, field_name: str, expires_at: Optional[datetime]
    ) -> bool:
        if expires_at is None:
            return True
        norm = _normalize_utc(expires_at)
        assert norm is not None
        if norm <= now_utc + timedelta(seconds=_EXPIRES_AT_MIN_LEAD_SECONDS):
            errors.append(
                ProposalValidationErrorItem(
                    action_index=idx_num,
                    field=field_name,
                    code="expires_at_too_soon",
                    message="Expiration time must be at least 60 seconds in the future.",
                )
            )
            return False
        return True

    async def _validate_linkable_activity(
        idx_num: int, field_name: str, activity_id: int
    ) -> None:
        act = await session.get(Activity, activity_id)
        if act is None:
            errors.append(
                ProposalValidationErrorItem(
                    action_index=idx_num,
                    field=field_name,
                    code="invalid_activity_id",
                    message=f"Activity {activity_id} not found.",
                )
            )
            return
        if act.org_id != request.org_id:
            raise AuthorizationError("Referenced activity belongs to another organization")
        if act.status in _LINKABLE_EXCLUDED_STATUSES:
            errors.append(
                ProposalValidationErrorItem(
                    action_index=idx_num,
                    field=field_name,
                    code="invalid_activity_id",
                    message=f"Activity {activity_id} ({act.status.value}) cannot be linked.",
                )
            )
            return
        sess_rows = await get_eligible_sessions(
            session, activity_id, include_cancelled=True
        )
        facts_ver = compute_activity_facts_version(act, sess_rows)
        initial_facts_version_by_act[activity_id] = facts_ver
        hydrated_activities[activity_id] = HydratedActivityOut(
            id=activity_id,
            title=act.title,
            status=act.status.value,
            facts_version=facts_ver,
        )

    async def _hydrate_group_entries(
        groups: Sequence[MessagingGroup],
        linked: Mapping[uuid.UUID, list[int]],
    ) -> None:
        all_aids: set[int] = set()
        for g in groups:
            all_aids.update(linked.get(g.id, []))
        act_meta: dict[int, tuple[str, Any, Optional[datetime], Optional[datetime]]] = {}
        if all_aids:
            meta_rows = (
                await session.exec(
                    select(
                        Activity.id,
                        Activity.title,
                        Activity.status,
                        Activity.end_date,
                        Activity.updated_at,
                    ).where(Activity.id.in_(list(all_aids)))
                )
            ).all()
            for a_id, a_title, a_status, a_end, a_upd in meta_rows:
                if a_id is not None:
                    act_meta[int(a_id)] = (a_title, a_status, a_end, a_upd)

        for g in groups:
            gid_str = str(g.id)
            assert g.conversation_id is not None
            act_ids = linked.get(g.id, [])
            primary_aid = act_ids[0] if act_ids else None
            group_kind: Literal["org", "activity"] = (
                "activity" if primary_aid is not None else "org"
            )
            act_title = (
                act_meta[primary_aid][0]
                if primary_aid is not None and primary_aid in act_meta
                else None
            )
            is_recent = False
            if group_kind == "activity":
                for aid_item in act_ids:
                    meta = act_meta.get(aid_item)
                    if meta is not None and is_activity_recent_for_group(
                        status=meta[1],
                        end_date=meta[2],
                        updated_at=meta[3],
                        now_utc=now_utc,
                    ):
                        is_recent = True
                        break
            if gid_str not in hydrated_groups:
                hydrated_groups[gid_str] = HydratedGroupOut(
                    group_id=gid_str,
                    conversation_id=str(g.conversation_id),
                    name=g.name,
                    activity_id=primary_aid,
                    assistant_enabled=g.assistant_enabled,
                    member_count=None,
                    group_kind=group_kind,
                    activity_title=act_title,
                    is_recent_activity_group=is_recent,
                    created_at=ensure_timezone_aware(g.created_at),
                )

    async def _load_groups_by_cids(
        cids: Sequence[str],
    ) -> tuple[dict[str, MessagingGroup], dict[uuid.UUID, list[int]]]:
        cid_uuids = [uuid.UUID(c) for c in cids]
        rows = list(
            (
                await session.exec(
                    select(MessagingGroup).where(
                        MessagingGroup.conversation_id.in_(cid_uuids),
                        MessagingGroup.status == "active",
                    )
                )
            ).all()
        )
        by_cid: dict[str, MessagingGroup] = {}
        for g in rows:
            if g.org_id != request.org_id:
                raise AuthorizationError(
                    "Referenced group belongs to another organization"
                )
            assert g.conversation_id is not None
            by_cid[str(g.conversation_id)] = g
        linked = await _load_group_primary_activity_ids(
            session, [g.id for g in by_cid.values()]
        )
        await _hydrate_group_entries(list(by_cid.values()), linked)
        return by_cid, linked

    async def _load_groups_by_gids(
        gids: Sequence[str],
    ) -> tuple[dict[str, MessagingGroup], dict[uuid.UUID, list[int]]]:
        gid_uuids = [uuid.UUID(g) for g in gids]
        rows = list(
            (
                await session.exec(
                    select(MessagingGroup).where(
                        MessagingGroup.id.in_(gid_uuids),
                        MessagingGroup.status == "active",
                        MessagingGroup.conversation_id.is_not(None),
                    )
                )
            ).all()
        )
        by_gid: dict[str, MessagingGroup] = {}
        for g in rows:
            if g.org_id != request.org_id:
                raise AuthorizationError(
                    "Referenced group belongs to another organization"
                )
            by_gid[str(g.id)] = g
        linked = await _load_group_primary_activity_ids(
            session, [g.id for g in by_gid.values()]
        )
        await _hydrate_group_entries(list(by_gid.values()), linked)
        return by_gid, linked

    async def _load_activity_state(
        act_id: int,
        *,
        track_expected_version: bool = False,
        track_expected_facts_version: bool = False,
    ) -> Optional[SimpleNamespace]:
        if act_id in virtual_activities:
            if track_expected_version:
                expected_versions[str(act_id)] = initial_version_by_act[act_id]
            if track_expected_facts_version and act_id in initial_facts_version_by_act:
                expected_facts_versions[str(act_id)] = initial_facts_version_by_act[act_id]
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
        facts_ver = compute_activity_facts_version(act, sess_rows)
        initial_version_by_act[act_id] = ver
        initial_facts_version_by_act[act_id] = facts_ver
        if track_expected_version:
            expected_versions[str(act_id)] = ver
        if track_expected_facts_version:
            expected_facts_versions[str(act_id)] = facts_ver
        hydrated_activities[act_id] = HydratedActivityOut(
            id=act_id,
            title=act.title,
            status=act.status.value,
            facts_version=facts_ver,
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

    async def _validate_launch_notice_phase_a(
        action_idx: int,
        notice: LaunchNoticeSpec,
        *,
        default_topic: Optional[str],
    ) -> None:
        has_notice_power = await PermissionService.can(
            session, actor, POWER_GROUP_NOTICE_SEND, org_id=request.org_id
        )
        if not has_notice_power:
            errors.append(
                ProposalValidationErrorItem(
                    action_index=action_idx,
                    field="post_publish_notice",
                    code="missing_power",
                    message=(
                        f"Missing required power '{POWER_GROUP_NOTICE_SEND}' "
                        f"for organization {request.org_id}."
                    ),
                )
            )
        by_cid, _ = await _load_groups_by_cids(notice.conversation_ids)
        missing_cids = [c for c in notice.conversation_ids if c not in by_cid]
        if missing_cids:
            errors.append(
                ProposalValidationErrorItem(
                    action_index=action_idx,
                    field="post_publish_notice.conversation_ids",
                    code="group_not_found",
                    message=f"Active organization group(s) not found: {', '.join(missing_cids)}.",
                )
            )
        else:
            disabled_names: list[str] = []
            for cid in notice.conversation_ids:
                grp = by_cid[cid]
                if notice.save_as_knowledge and not grp.assistant_enabled:
                    disabled_names.append(grp.name)
                if has_notice_power:
                    messaging_checks.append(
                        _PhaseBMessagingCheck(
                            action_index=action_idx,
                            target_user_id=actor.id,
                            group_id=str(grp.id),
                            conversation_id=cid,
                            group_name=grp.name,
                            check_kind="notice_manager",
                            field_name="post_publish_notice.conversation_ids",
                        )
                    )
            if disabled_names:
                warnings.append(
                    f"Group assistant is disabled in {', '.join(disabled_names)}; "
                    "launch notice will be posted without saving group knowledge there."
                )
        if notice.save_as_knowledge:
            _, _, was_truncated = _derive_notice_knowledge(
                notice, default_topic=default_topic
            )
            if was_truncated:
                warnings.append(
                    "Launch notice text exceeds 1000 characters; saved group knowledge will "
                    "be shortened to 1000 characters unless knowledge_statement is provided."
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
                    assert src.id is not None
                    src_sessions = await get_eligible_sessions(
                        session, src.id, include_cancelled=True
                    )
                    hydrated_activities[action.cloned_from_activity_id] = HydratedActivityOut(
                        id=action.cloned_from_activity_id,
                        title=src.title,
                        status=src.status.value,
                        facts_version=compute_activity_facts_version(src, src_sessions),
                    )
                    if src.registration_mode == "TEAM" and action.registration_mode != "TEAM":
                        warnings.append(
                            f"Source activity '{src.title}' used TEAM mode; this draft uses INDIVIDUAL mode."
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
            host_grace = _resolve_team_grace_seconds(
                action.registration_mode, action.team_grace_seconds
            )
            temp_act = Activity(
                org_id=request.org_id,
                created_by=actor.id,
                title=action.title,
                description=action.description,
                category=action.category,
                type=action.activity_type,
                entry_mode=action.entry_mode,
                registration_mode=action.registration_mode,
                role_label=action.role_label,
                team_size_min=action.team_size_min,
                team_size_max=action.team_size_max,
                max_teams=action.max_teams,
                max_waitlisted_teams=action.max_waitlisted_teams,
                team_grace_seconds=host_grace,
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
            host_draft_ok = True
            try:
                if action.registration_mode == "TEAM":
                    ActivityService.validate_walk_in_settings(temp_act)
                    ActivityService.validate_team_settings(
                        temp_act,
                        first_session_start=earliest_start,
                        publishing=False,
                        enabling=True,
                    )
                else:
                    ActivityService.validate_v2_activity_invariants(
                        temp_act,
                        earliest_session_start=earliest_start,
                    )
            except ValidationError as exc:
                host_draft_ok = False
                _add_val_err(idx, exc)

            if len(action.sessions) == 0:
                publish_blockers.append("Add at least one session to publish.")
            elif host_draft_ok and action.registration_mode == "TEAM":
                try:
                    ActivityService.validate_team_settings(
                        temp_act,
                        first_session_start=earliest_start,
                        publishing=True,
                        enabling=True,
                    )
                except ValidationError as exc:
                    publish_blockers.append(exc.message)

            if not await PermissionService.can(
                session, actor, POWER_ACTIVITY_PUBLISH, org_id=request.org_id
            ):
                publish_blockers.append("Missing activity.publish permission.")
            if (
                action.registration_close is not None
                and action.registration_close <= now_utc
            ):
                warnings.append("Registration close time is in the past.")

            # Validate every linked child role in `related_roles`
            for r_idx, role_spec in enumerate(action.related_roles):
                role_sessions = (
                    list(action.sessions)
                    if role_spec.eligible_session_numbers is None
                    else [action.sessions[n - 1] for n in role_spec.eligible_session_numbers]
                )
                role_earliest = min((s.start_time for s in role_sessions), default=None)
                role_latest = max((s.end_time for s in role_sessions), default=None)
                child_grace = _resolve_team_grace_seconds(
                    role_spec.registration_mode, role_spec.team_grace_seconds
                )
                temp_child = Activity(
                    org_id=request.org_id,
                    created_by=actor.id,
                    role_label=role_spec.role_label,
                    title=role_spec.title or action.title,
                    description=role_spec.description,
                    category=action.category,
                    type=action.activity_type,
                    entry_mode=role_spec.entry_mode,
                    registration_mode=role_spec.registration_mode,
                    team_size_min=role_spec.team_size_min,
                    team_size_max=role_spec.team_size_max,
                    max_teams=role_spec.max_teams,
                    max_waitlisted_teams=role_spec.max_waitlisted_teams,
                    team_grace_seconds=child_grace,
                    max_participants=role_spec.max_participants,
                    has_waitlist=role_spec.has_waitlist,
                    waitlist_max=role_spec.waitlist_max,
                    registration_open=role_spec.registration_open,
                    registration_close=role_spec.registration_close,
                    start_date=role_earliest,
                    end_date=role_latest,
                    priority_departments=list(role_spec.priority_departments),
                    priority_academic_levels=[
                        lv.value for lv in role_spec.priority_academic_levels
                    ],
                    required_platform_for_competition=role_spec.required_platform_for_competition,
                    requires_approval=role_spec.requires_approval,
                    questionnaire_schema=dict(role_spec.questionnaire_schema),
                    reviewer_emails=list(role_spec.reviewer_emails),
                    status=ActivityStatus.DRAFT,
                )
                child_draft_ok = True
                try:
                    if role_spec.registration_mode == "TEAM":
                        ActivityService.validate_walk_in_settings(temp_child)
                        ActivityService.validate_team_settings(
                            temp_child,
                            first_session_start=role_earliest,
                            publishing=False,
                            enabling=True,
                        )
                    else:
                        ActivityService.validate_v2_activity_invariants(
                            temp_child,
                            earliest_session_start=role_earliest,
                        )
                except ValidationError as exc:
                    child_draft_ok = False
                    code = str((exc.details or {}).get("code") or "validation_failed")
                    errors.append(
                        ProposalValidationErrorItem(
                            action_index=idx,
                            field=f"related_roles[{r_idx}]",
                            code=code,
                            message=f"Role '{role_spec.role_label}': {exc.message}",
                        )
                    )
                if action.publish_children and child_draft_ok:
                    if not role_sessions:
                        publish_blockers.append(
                            f"Role '{role_spec.role_label}' needs at least one eligible session to publish."
                        )
                    elif role_spec.registration_mode == "TEAM":
                        try:
                            ActivityService.validate_team_settings(
                                temp_child,
                                first_session_start=role_earliest,
                                publishing=True,
                                enabling=True,
                            )
                        except ValidationError as exc:
                            publish_blockers.append(
                                f"Role '{role_spec.role_label}': {exc.message}"
                            )
                if (
                    role_spec.registration_close is not None
                    and role_spec.registration_close <= now_utc
                ):
                    warnings.append(
                        f"Role '{role_spec.role_label}' registration close time is in the past."
                    )

            if action.post_publish_notice is not None:
                await _validate_launch_notice_phase_a(
                    idx, action.post_publish_notice, default_topic=action.title
                )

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
            if action.post_publish_notice is not None:
                await _validate_launch_notice_phase_a(
                    idx,
                    action.post_publish_notice,
                    default_topic=(v_act.title if v_act is not None else None),
                )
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
            if v_act.parent_activity_id is not None:
                if action.publish_children:
                    errors.append(
                        ProposalValidationErrorItem(
                            action_index=idx,
                            field="publish_children",
                            code="child_cannot_publish_children",
                            message="Cannot set publish_children=true when publishing a child role activity.",
                        )
                    )
                    continue
                v_host = virtual_activities.get(v_act.parent_activity_id)
                if v_host is None:
                    v_host = await session.get(Activity, v_act.parent_activity_id)
                if v_host is None or v_host.status not in (
                    ActivityStatus.PUBLISHED,
                    ActivityStatus.ACTIVE,
                ):
                    errors.append(
                        ProposalValidationErrorItem(
                            action_index=idx,
                            field="activity_id",
                            code="host_not_published",
                            message="Host activity must be published before publishing a linked role.",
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
                if v_act.registration_mode == "TEAM":
                    ActivityService.validate_walk_in_settings(v_act)  # type: ignore[arg-type]
                    ActivityService.validate_team_settings(
                        v_act,
                        first_session_start=earliest,
                        publishing=True,
                        enabling=True,
                    )
                    ActivityService.validate_priority_settings(v_act, earliest)  # type: ignore[arg-type]
                else:
                    ActivityService.validate_v2_activity_invariants(
                        v_act,  # type: ignore[arg-type]
                        earliest_session_start=earliest,
                        validate_questionnaire=False,
                    )
            except ValidationError as exc:
                _add_val_err(idx, exc)
                continue
            v_act.status = ActivityStatus.PUBLISHED

            if action.publish_children and v_act.parent_activity_id is None:
                draft_children = list(
                    (
                        await session.exec(
                            select(Activity)
                            .where(
                                Activity.parent_activity_id == action.activity_id,
                                Activity.status == ActivityStatus.DRAFT,
                            )
                            .order_by(Activity.id.asc())
                        )
                    ).all()
                )
                for ch in draft_children:
                    assert ch.id is not None
                    v_child = await _load_activity_state(
                        ch.id, track_expected_version=False
                    )
                    if v_child is None or v_child.status != ActivityStatus.DRAFT:
                        continue
                    ch_sessions = [
                        s
                        for s in virtual_sessions_by_act[ch.id]
                        if s.status != SessionStatus.CANCELLED
                    ]
                    if not ch_sessions:
                        errors.append(
                            ProposalValidationErrorItem(
                                action_index=idx,
                                field="publish_children",
                                code="no_sessions",
                                message=f"Cannot publish child role '{v_child.role_label}' without any eligible sessions.",
                            )
                        )
                        continue
                    ch_earliest = min(s.start_time for s in ch_sessions)
                    try:
                        if v_child.registration_mode == "TEAM":
                            ActivityService.validate_walk_in_settings(v_child)  # type: ignore[arg-type]
                            ActivityService.validate_team_settings(
                                v_child,
                                first_session_start=ch_earliest,
                                publishing=True,
                                enabling=True,
                            )
                            ActivityService.validate_priority_settings(v_child, ch_earliest)  # type: ignore[arg-type]
                        else:
                            ActivityService.validate_v2_activity_invariants(
                                v_child,  # type: ignore[arg-type]
                                earliest_session_start=ch_earliest,
                                validate_questionnaire=False,
                            )
                    except ValidationError as exc:
                        code = str((exc.details or {}).get("code") or "validation_failed")
                        errors.append(
                            ProposalValidationErrorItem(
                                action_index=idx,
                                field="publish_children",
                                code=code,
                                message=f"Role '{v_child.role_label}': {exc.message}",
                            )
                        )
                        continue
                    v_child.status = ActivityStatus.PUBLISHED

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
            if v_act.parent_activity_id is not None:
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="activity_id",
                        code="CHILD_SESSIONS_MANAGED_ON_HOST",
                        message="Manage sessions and attendance windows on the Host activity.",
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
            if v_act.parent_activity_id is not None:
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="activity_id",
                        code="CHILD_SESSIONS_MANAGED_ON_HOST",
                        message="Manage sessions and attendance windows on the Host activity.",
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
            if v_act.parent_activity_id is not None:
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="activity_id",
                        code="CHILD_SESSIONS_MANAGED_ON_HOST",
                        message="Manage sessions and volunteers on the Host activity.",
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
            if v_act.parent_activity_id is not None:
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="activity_id",
                        code="CHILD_SESSIONS_MANAGED_ON_HOST",
                        message="Manage sessions and volunteers on the Host activity.",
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

        # --------------------------------------------------------------
        # V3-M2 Pillar 1: Multi-Group Approved Notices
        # --------------------------------------------------------------

        elif isinstance(action, PostGroupNoticeAction):
            has_notice_power = await PermissionService.can(
                session, actor, POWER_GROUP_NOTICE_SEND, org_id=request.org_id
            )
            if not has_notice_power:
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="type",
                        code="missing_power",
                        message=(
                            f"Missing required power '{POWER_GROUP_NOTICE_SEND}' "
                            f"for organization {request.org_id}."
                        ),
                    )
                )
            by_cid, _ = await _load_groups_by_cids(action.conversation_ids)
            missing_cids = [c for c in action.conversation_ids if c not in by_cid]
            if missing_cids:
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="conversation_ids",
                        code="group_not_found",
                        message=f"Active organization group(s) not found: {', '.join(missing_cids)}.",
                    )
                )
            else:
                disabled_names: list[str] = []
                for cid in action.conversation_ids:
                    grp = by_cid[cid]
                    if action.save_as_knowledge and not grp.assistant_enabled:
                        disabled_names.append(grp.name)
                    if has_notice_power:
                        messaging_checks.append(
                            _PhaseBMessagingCheck(
                                action_index=idx,
                                target_user_id=actor.id,
                                group_id=str(grp.id),
                                conversation_id=cid,
                                group_name=grp.name,
                                check_kind="notice_manager",
                                field_name="conversation_ids",
                            )
                        )
                if disabled_names:
                    warnings.append(
                        f"Group assistant is disabled in {', '.join(disabled_names)}; "
                        "notice will be posted without saving group knowledge there."
                    )
            if action.save_as_knowledge:
                _, _, was_truncated = _derive_notice_knowledge(action)
                if was_truncated:
                    warnings.append(
                        "Notice text exceeds 1000 characters; saved group knowledge will "
                        "be shortened to 1000 characters unless knowledge_statement is provided."
                    )
                if action.knowledge_activity_id is not None:
                    await _validate_linkable_activity(
                        idx, "knowledge_activity_id", action.knowledge_activity_id
                    )

        # --------------------------------------------------------------
        # V3-M2 Pillar 2: Zero-Hop Group Escalations, Conflicts & Knowledge
        # --------------------------------------------------------------

        elif isinstance(action, AnswerGroupEscalationAction):
            by_gid, _ = await _load_groups_by_gids([action.group_id])
            grp = by_gid.get(action.group_id)
            if grp is None or grp.conversation_id is None:
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="group_id",
                        code="group_not_found",
                        message=f"Active organization group {action.group_id} not found.",
                    )
                )
                continue
            if not grp.assistant_enabled:
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="group_id",
                        code="assistant_disabled",
                        message=f"Group assistant is disabled in {grp.name}.",
                    )
                )
                continue
            if action.save_to_knowledge:
                if action.knowledge_statement is None and len(action.reply_text.strip()) > 1000:
                    warnings.append(
                        "Reply text exceeds 1000 characters; saved group knowledge will "
                        "be shortened to 1000 characters unless knowledge_statement is provided."
                    )
                if action.knowledge_activity_id is not None:
                    await _validate_linkable_activity(
                        idx, "knowledge_activity_id", action.knowledge_activity_id
                    )
            messaging_checks.append(
                _PhaseBMessagingCheck(
                    action_index=idx,
                    target_user_id=actor.id,
                    group_id=str(grp.id),
                    conversation_id=str(grp.conversation_id),
                    group_name=grp.name,
                    check_kind="assistant_member",
                    field_name="group_id",
                )
            )
            ai_escalation_checks.append(
                _PhaseBAIEscalationCheck(
                    action_index=idx,
                    group_id=str(grp.id),
                    conversation_id=str(grp.conversation_id),
                    escalation_id=action.escalation_id,
                    expected_kind="question",
                )
            )

        elif isinstance(action, ResolveGroupConflictAction):
            by_gid, _ = await _load_groups_by_gids([action.group_id])
            grp = by_gid.get(action.group_id)
            if grp is None or grp.conversation_id is None:
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="group_id",
                        code="group_not_found",
                        message=f"Active organization group {action.group_id} not found.",
                    )
                )
                continue
            if not grp.assistant_enabled:
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="group_id",
                        code="assistant_disabled",
                        message=f"Group assistant is disabled in {grp.name}.",
                    )
                )
                continue
            messaging_checks.append(
                _PhaseBMessagingCheck(
                    action_index=idx,
                    target_user_id=actor.id,
                    group_id=str(grp.id),
                    conversation_id=str(grp.conversation_id),
                    group_name=grp.name,
                    check_kind="assistant_member",
                    field_name="group_id",
                )
            )
            ai_escalation_checks.append(
                _PhaseBAIEscalationCheck(
                    action_index=idx,
                    group_id=str(grp.id),
                    conversation_id=str(grp.conversation_id),
                    escalation_id=action.conflict_id,
                    expected_kind="conflict",
                    resolution_action=action.resolution_action,
                    winning_item_id=action.winning_item_id,
                )
            )

        elif isinstance(action, DismissGroupEscalationAction):
            by_gid, _ = await _load_groups_by_gids([action.group_id])
            grp = by_gid.get(action.group_id)
            if grp is None or grp.conversation_id is None:
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="group_id",
                        code="group_not_found",
                        message=f"Active organization group {action.group_id} not found.",
                    )
                )
                continue
            if not grp.assistant_enabled:
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="group_id",
                        code="assistant_disabled",
                        message=f"Group assistant is disabled in {grp.name}.",
                    )
                )
                continue
            messaging_checks.append(
                _PhaseBMessagingCheck(
                    action_index=idx,
                    target_user_id=actor.id,
                    group_id=str(grp.id),
                    conversation_id=str(grp.conversation_id),
                    group_name=grp.name,
                    check_kind="assistant_member",
                    field_name="group_id",
                )
            )
            ai_escalation_checks.append(
                _PhaseBAIEscalationCheck(
                    action_index=idx,
                    group_id=str(grp.id),
                    conversation_id=str(grp.conversation_id),
                    escalation_id=action.escalation_id,
                    expected_kind="any",
                )
            )

        elif isinstance(action, AddGroupKnowledgeAction):
            by_gid, _ = await _load_groups_by_gids(action.group_ids)
            missing_gids = [g for g in action.group_ids if g not in by_gid]
            if missing_gids:
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="group_ids",
                        code="group_not_found",
                        message=f"Active organization group(s) not found: {', '.join(missing_gids)}.",
                    )
                )
            else:
                for gid in action.group_ids:
                    grp = by_gid[gid]
                    assert grp.conversation_id is not None
                    if not grp.assistant_enabled:
                        errors.append(
                            ProposalValidationErrorItem(
                                action_index=idx,
                                field="group_ids",
                                code="assistant_disabled",
                                message=f"Group assistant is disabled in {grp.name}.",
                            )
                        )
                    else:
                        messaging_checks.append(
                            _PhaseBMessagingCheck(
                                action_index=idx,
                                target_user_id=actor.id,
                                group_id=str(grp.id),
                                conversation_id=str(grp.conversation_id),
                                group_name=grp.name,
                                check_kind="assistant_member",
                                field_name="group_ids",
                            )
                        )
            if action.activity_id is not None:
                await _validate_linkable_activity(idx, "activity_id", action.activity_id)

        elif isinstance(action, UpdateGroupKnowledgeAction):
            by_gid, _ = await _load_groups_by_gids([action.group_id])
            grp = by_gid.get(action.group_id)
            if grp is None or grp.conversation_id is None:
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="group_id",
                        code="group_not_found",
                        message=f"Active organization group {action.group_id} not found.",
                    )
                )
                continue
            if not grp.assistant_enabled:
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="group_id",
                        code="assistant_disabled",
                        message=f"Group assistant is disabled in {grp.name}.",
                    )
                )
                continue
            if "activity_id" in action.model_fields_set and action.activity_id is not None:
                await _validate_linkable_activity(idx, "activity_id", action.activity_id)
            messaging_checks.append(
                _PhaseBMessagingCheck(
                    action_index=idx,
                    target_user_id=actor.id,
                    group_id=str(grp.id),
                    conversation_id=str(grp.conversation_id),
                    group_name=grp.name,
                    check_kind="assistant_member",
                    field_name="group_id",
                )
            )
            ai_knowledge_checks.append(
                _PhaseBAIKnowledgeCheck(
                    action_index=idx,
                    group_id=str(grp.id),
                    conversation_id=str(grp.conversation_id),
                    item_id=action.item_id,
                )
            )

        elif isinstance(action, RemoveGroupKnowledgeAction):
            by_gid, _ = await _load_groups_by_gids([action.group_id])
            grp = by_gid.get(action.group_id)
            if grp is None or grp.conversation_id is None:
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="group_id",
                        code="group_not_found",
                        message=f"Active organization group {action.group_id} not found.",
                    )
                )
                continue
            if not grp.assistant_enabled:
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="group_id",
                        code="assistant_disabled",
                        message=f"Group assistant is disabled in {grp.name}.",
                    )
                )
                continue
            messaging_checks.append(
                _PhaseBMessagingCheck(
                    action_index=idx,
                    target_user_id=actor.id,
                    group_id=str(grp.id),
                    conversation_id=str(grp.conversation_id),
                    group_name=grp.name,
                    check_kind="assistant_member",
                    field_name="group_id",
                )
            )
            ai_knowledge_checks.append(
                _PhaseBAIKnowledgeCheck(
                    action_index=idx,
                    group_id=str(grp.id),
                    conversation_id=str(grp.conversation_id),
                    item_id=action.item_id,
                )
            )

        # --------------------------------------------------------------
        # V3-M2 Pillar 3: Conversational Org Delegation
        # --------------------------------------------------------------

        elif isinstance(action, AddOrgMemberAction):
            stu = await _load_student(action.student_id)
            if stu is None or stu.user is None or not stu.user.is_active:
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="student_id",
                        code="student_not_found",
                        message=f"Active student {action.student_id} not found.",
                    )
                )
                continue
            _hydrate_preset(action.preset_id)
            state = await _load_org_member_state(action.student_id)
            if not _validate_expires_at(idx, "expires_at", action.expires_at):
                continue
            if state.is_real_president:
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="student_id",
                        code="already_president",
                        message="This student is already the organization's Real President.",
                    )
                )
                continue
            if state.is_member:
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="student_id",
                        code="already_org_member",
                        message="This student is already an active organization member.",
                    )
                )
                continue
            initial_powers = (
                set(POWER_PRESETS[action.preset_id].direct_powers)
                if action.preset_id is not None
                else set(action.powers or [])
            )
            state.is_member = True
            state.display_title = action.display_title
            state.direct_powers = initial_powers

        elif isinstance(action, UpdateOrgMemberPowersAction):
            stu = await _load_student(action.student_id)
            if stu is None or stu.user is None:
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="student_id",
                        code="student_not_found",
                        message=f"Student {action.student_id} not found.",
                    )
                )
                continue
            _hydrate_preset(action.preset_id)
            state = await _load_org_member_state(action.student_id)
            if not state.is_member:
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="student_id",
                        code="member_not_found",
                        message=f"Student {action.student_id} is not an active member of this organization.",
                    )
                )
                continue
            if not _validate_expires_at(idx, "expires_at", action.expires_at):
                continue
            if action.mode == "revoke":
                assert action.powers is not None
                remaining_direct = state.direct_powers - set(action.powers)
                remaining_effective = expand_implied_powers(remaining_direct)
                for p in action.powers:
                    if p in remaining_effective:
                        warnings.append(
                            f"Revoking '{p}' still leaves it effectively granted because "
                            "another retained power implies it."
                        )
                state.direct_powers = remaining_direct
            elif action.mode == "add":
                to_add = (
                    set(POWER_PRESETS[action.preset_id].direct_powers)
                    if action.preset_id is not None
                    else set(action.powers or [])
                )
                state.direct_powers = state.direct_powers | to_add
            else:
                new_set = (
                    set(POWER_PRESETS[action.preset_id].direct_powers)
                    if action.preset_id is not None
                    else set(action.powers or [])
                )
                state.direct_powers = new_set

        elif isinstance(action, UpdateOrgMemberTitleAction):
            stu = await _load_student(action.student_id)
            if stu is None or stu.user is None:
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="student_id",
                        code="student_not_found",
                        message=f"Student {action.student_id} not found.",
                    )
                )
                continue
            state = await _load_org_member_state(action.student_id)
            if not state.is_member:
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="student_id",
                        code="member_not_found",
                        message=f"Student {action.student_id} is not an active member of this organization.",
                    )
                )
                continue
            state.display_title = action.display_title

        elif isinstance(action, RemoveOrgMemberAction):
            stu = await _load_student(action.student_id)
            if stu is None:
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="student_id",
                        code="student_not_found",
                        message=f"Student {action.student_id} not found.",
                    )
                )
                continue
            state = await _load_org_member_state(action.student_id)
            if state.is_real_president:
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="student_id",
                        code="cannot_remove_president",
                        message="Cannot remove the organization's Real President.",
                    )
                )
                continue
            if state.is_acting_president:
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="student_id",
                        code="acting_president_active",
                        message="Revoke acting president status before removing this member.",
                    )
                )
                continue
            if not state.is_member:
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="student_id",
                        code="member_not_found",
                        message=f"Student {action.student_id} is not an active member of this organization.",
                    )
                )
                continue
            state.is_member = False
            state.direct_powers.clear()

        elif isinstance(action, AssignActingPresidentAction):
            stu = await _load_student(action.student_id)
            if stu is None or stu.user is None or not stu.user.is_active:
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="student_id",
                        code="student_not_found",
                        message=f"Active student {action.student_id} not found.",
                    )
                )
                continue
            state = await _load_org_member_state(action.student_id)
            if stu.user_id == actor.id or state.is_real_president:
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="student_id",
                        code="cannot_assign_self_acting",
                        message="The organization's Real President cannot be assigned as acting president.",
                    )
                )
                continue
            if state.is_acting_president:
                warnings.append(
                    f"{stu.user.name} is already an active Acting President."
                )
            state.is_acting_president = True

        elif isinstance(action, RevokeActingPresidentAction):
            stu = await _load_student(action.student_id)
            if stu is None:
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="student_id",
                        code="student_not_found",
                        message=f"Student {action.student_id} not found.",
                    )
                )
                continue
            state = await _load_org_member_state(action.student_id)
            if not state.is_acting_president:
                stu_label = stu.user.name if stu.user is not None else f"Student {action.student_id}"
                warnings.append(
                    f"{stu_label} is not currently an active Acting President (no-op)."
                )
            state.is_acting_president = False

        elif isinstance(action, AddOrgGroupLeaderAction):
            stu = await _load_student(action.student_id)
            if stu is None or stu.user is None or not stu.user.is_active:
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="student_id",
                        code="student_not_found",
                        message=f"Active student {action.student_id} not found.",
                    )
                )
                continue
            state = await _load_org_member_state(action.student_id)
            if not (
                state.is_member
                or state.is_acting_president
                or state.is_real_president
                or stu.user.user_type == UserType.ADMIN
            ):
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="student_id",
                        code="not_org_member",
                        message="Target student must be an active member or president of this organization.",
                    )
                )
                continue
            by_cid, _ = await _load_groups_by_cids(action.conversation_ids)
            missing_cids = [c for c in action.conversation_ids if c not in by_cid]
            if missing_cids:
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="conversation_ids",
                        code="group_not_found",
                        message=f"Active organization group(s) not found: {', '.join(missing_cids)}.",
                    )
                )
            else:
                for cid in action.conversation_ids:
                    grp = by_cid[cid]
                    messaging_checks.append(
                        _PhaseBMessagingCheck(
                            action_index=idx,
                            target_user_id=actor.id,
                            group_id=str(grp.id),
                            conversation_id=cid,
                            group_name=grp.name,
                            check_kind="hydrate_member_count",
                            field_name="conversation_ids",
                        )
                    )

        # --------------------------------------------------------------
        # V3-M2 Pillar 4: Unified Member -> President Approval Handoff
        # --------------------------------------------------------------

        elif isinstance(action, SubmitPresidentRequestAction):
            inner_req = action.requested_action
            if await PermissionService.is_real_president(session, actor, request.org_id):
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="type",
                        code="already_org_president",
                        message="You are already the Real President of this organization and can execute this directly.",
                    )
                )
                continue

            requester_student: Optional[Student] = (
                await session.exec(
                    select(Student)
                    .options(selectinload(Student.user))  # pyright: ignore[reportArgumentType]
                    .where(Student.user_id == actor.id)
                )
            ).first()

            org_row = await session.get(Organization, request.org_id)
            if actor.user_type == UserType.ADMIN:
                if org_row is not None and org_row.created_by == actor.id:
                    errors.append(
                        ProposalValidationErrorItem(
                            action_index=idx,
                            field="type",
                            code="already_authorized",
                            message="Organization-owning admins already have full authority to execute this directly.",
                        )
                    )
                    continue
                if inner_req.type != "add_org_group_leader":
                    errors.append(
                        ProposalValidationErrorItem(
                            action_index=idx,
                            field="requested_action",
                            code="already_authorized",
                            message="Platform admins already hold this operational power and can execute it directly.",
                        )
                    )
                    continue
                if requester_student is None or requester_student.id is None:
                    errors.append(
                        ProposalValidationErrorItem(
                            action_index=idx,
                            field="requested_action",
                            code="student_profile_required",
                            message="A linked student profile is required to request group leadership.",
                        )
                    )
                    continue
            else:
                if requester_student is None or requester_student.id is None:
                    errors.append(
                        ProposalValidationErrorItem(
                            action_index=idx,
                            field="requested_action",
                            code="student_profile_required",
                            message="A linked student profile is required for this request.",
                        )
                    )
                    continue
                req_state = await _load_org_member_state(int(requester_student.id))
                if req_state.is_acting_president:
                    if inner_req.type != "add_org_group_leader":
                        errors.append(
                            ProposalValidationErrorItem(
                                action_index=idx,
                                field="requested_action",
                                code="already_authorized",
                                message="Acting Presidents already hold all operational powers and can execute this directly.",
                            )
                        )
                        continue
                else:
                    # Delegated MEMBER eligibility checks
                    if inner_req.type == "publish_activity":
                        if await PermissionService.can(
                            session, actor, POWER_ACTIVITY_PUBLISH, org_id=request.org_id
                        ):
                            errors.append(
                                ProposalValidationErrorItem(
                                    action_index=idx,
                                    field="requested_action",
                                    code="already_authorized",
                                    message="You already hold activity.publish permission and can publish directly.",
                                )
                            )
                            continue
                    elif isinstance(inner_req, ScheduleActionRequestPayload):
                        if inner_req.action.type == "publish_activity":
                            if await PermissionService.can(
                                session, actor, POWER_ACTIVITY_PUBLISH, org_id=request.org_id
                            ):
                                errors.append(
                                    ProposalValidationErrorItem(
                                        action_index=idx,
                                        field="requested_action",
                                        code="already_authorized",
                                        message="You already hold activity.publish permission and can schedule publishing directly.",
                                    )
                                )
                                continue
                    elif isinstance(inner_req, GrantPowerRequestPayload):
                        if not req_state.is_member:
                            errors.append(
                                ProposalValidationErrorItem(
                                    action_index=idx,
                                    field="requested_action",
                                    code="member_not_found",
                                    message="You must be an active organization member to request additional powers.",
                                )
                            )
                            continue
                        target_powers = (
                            set(POWER_PRESETS[inner_req.preset_id].direct_powers)
                            if inner_req.preset_id is not None
                            else set(inner_req.powers or [])
                        )
                        current_eff = expand_implied_powers(req_state.direct_powers)
                        if target_powers and target_powers.issubset(current_eff):
                            errors.append(
                                ProposalValidationErrorItem(
                                    action_index=idx,
                                    field="requested_action",
                                    code="already_authorized",
                                    message="You already hold all requested permissions.",
                                )
                            )
                            continue

            real_pres = await _resolve_real_president(session, request.org_id)
            if real_pres is None:
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="requested_action",
                        code="no_real_president",
                        message="This organization does not have an active Real President to approve requests.",
                    )
                )
                continue

            _, _, pres_user = real_pres
            president_user_id = pres_user.id
            president_name = pres_user.name

            # Translate requested_action into the concrete V2Action for Real President.
            if isinstance(inner_req, PublishActivityRequestPayload):
                translated: V2Action = PublishActivityAction(
                    type="publish_activity",
                    activity_id=inner_req.activity_id,
                    expected_version=inner_req.expected_version,
                    create_group=inner_req.create_group,
                )
            elif isinstance(inner_req, GrantPowerRequestPayload):
                assert requester_student is not None and requester_student.id is not None
                translated = UpdateOrgMemberPowersAction(
                    type="update_org_member_powers",
                    student_id=int(requester_student.id),
                    mode="add",
                    preset_id=inner_req.preset_id,
                    powers=inner_req.powers,
                    expires_at=inner_req.expires_at,
                )
            elif isinstance(inner_req, GroupLeaderRequestPayload):
                assert requester_student is not None and requester_student.id is not None
                translated = AddOrgGroupLeaderAction(
                    type="add_org_group_leader",
                    student_id=int(requester_student.id),
                    conversation_ids=list(inner_req.conversation_ids),
                )
            elif isinstance(inner_req, ScheduleActionRequestPayload):
                if isinstance(inner_req.action, PublishActivityRequestPayload):
                    sched_inner: SchedulableAction = PublishActivityAction(
                        type="publish_activity",
                        activity_id=inner_req.action.activity_id,
                        expected_version=inner_req.action.expected_version,
                        create_group=inner_req.action.create_group,
                    )
                else:
                    assert isinstance(inner_req.action, SchedulablePostNoticeRequestPayload)
                    sched_inner = SchedulablePostGroupNoticeAction(
                        type="post_group_notice",
                        conversation_ids=list(inner_req.action.conversation_ids),
                        title=inner_req.action.title,
                        text=inner_req.action.text,
                        save_as_knowledge=inner_req.action.save_as_knowledge,
                        knowledge_topic=inner_req.action.knowledge_topic,
                        knowledge_statement=inner_req.action.knowledge_statement,
                        knowledge_activity_id=inner_req.action.knowledge_activity_id,
                        linked_activity_id=inner_req.action.linked_activity_id,
                        expected_facts_version=inner_req.action.expected_facts_version,
                        include_parent_created_group=False,
                    )
                translated = ScheduleActionAction(
                    type="schedule_action",
                    title=inner_req.title,
                    trigger=inner_req.trigger,
                    action=sched_inner,
                )
            else:
                assert isinstance(inner_req, PostNoticeRequestPayload)
                translated = PostGroupNoticeAction(
                    type="post_group_notice",
                    conversation_ids=list(inner_req.conversation_ids),
                    title=inner_req.title,
                    text=inner_req.text,
                    save_as_knowledge=inner_req.save_as_knowledge,
                    knowledge_topic=inner_req.knowledge_topic,
                    knowledge_statement=inner_req.knowledge_statement,
                    knowledge_activity_id=inner_req.knowledge_activity_id,
                )

            concrete_inner_action = translated
            inner_phase_a = await validate_proposal_phase_a_in_readonly_tx(
                session,
                actor=pres_user,
                request=ValidateProposalInput(
                    org_id=request.org_id,
                    actions=[translated],
                ),
                now_utc=now_utc,
            )

            # Merge hydrated entities & inner expected_versions (outer p1 keeps expected_versions={}).
            inner_expected_versions = dict(inner_phase_a.out.expected_versions)
            expected_facts_versions.update(inner_phase_a.out.expected_facts_versions)
            inner_warnings = list(inner_phase_a.out.warnings)
            warnings.extend(inner_phase_a.out.warnings)
            for a_ent in inner_phase_a.out.hydrated_entities.activities:
                hydrated_activities[a_ent.id] = a_ent
            for s_ent in inner_phase_a.out.hydrated_entities.sessions:
                hydrated_sessions[s_ent.id] = s_ent
            for stu_ent in inner_phase_a.out.hydrated_entities.students:
                hydrated_students[stu_ent.student_id] = stu_ent
            for g_ent in inner_phase_a.out.hydrated_entities.groups:
                hydrated_groups[g_ent.group_id] = g_ent
            for m_ent in inner_phase_a.out.hydrated_entities.org_members:
                hydrated_org_members[m_ent.student_id] = m_ent
            for p_ent in inner_phase_a.out.hydrated_entities.presets:
                hydrated_presets[p_ent.id] = p_ent

            for inner_err in inner_phase_a.out.errors:
                remapped_field = (
                    f"requested_action.{inner_err.field}"
                    if inner_err.field
                    else "requested_action"
                )
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field=remapped_field,
                        code=inner_err.code,
                        message=inner_err.message,
                    )
                )

            # Remap Phase B checks for the inner action.
            is_notice_handoff = isinstance(translated, PostGroupNoticeAction) or (
                isinstance(translated, ScheduleActionAction)
                and isinstance(translated.action, SchedulablePostGroupNoticeAction)
            )
            if is_notice_handoff:
                requester_has_notice_power = await PermissionService.can(
                    session, actor, POWER_GROUP_NOTICE_SEND, org_id=request.org_id
                )
                notice_field_name = (
                    "requested_action.action.conversation_ids"
                    if isinstance(translated, ScheduleActionAction)
                    else "requested_action.conversation_ids"
                )
                for chk in inner_phase_a.messaging_checks:
                    if chk.check_kind == "notice_manager":
                        messaging_checks.append(
                            _PhaseBMessagingCheck(
                                action_index=idx,
                                target_user_id=pres_user.id,
                                group_id=chk.group_id,
                                conversation_id=chk.conversation_id,
                                group_name=chk.group_name,
                                check_kind="president_notice_manager",
                                field_name=notice_field_name,
                            )
                        )
                        if requester_has_notice_power:
                            requester_already_notice_cids.append(chk.conversation_id)
                            messaging_checks.append(
                                _PhaseBMessagingCheck(
                                    action_index=idx,
                                    target_user_id=actor.id,
                                    group_id=chk.group_id,
                                    conversation_id=chk.conversation_id,
                                    group_name=chk.group_name,
                                    check_kind="requester_notice_already_leader_check",
                                    field_name=notice_field_name,
                                )
                            )
            elif isinstance(translated, AddOrgGroupLeaderAction):
                for chk in inner_phase_a.messaging_checks:
                    already_leader_group_cids.append(chk.conversation_id)
                    messaging_checks.append(
                        _PhaseBMessagingCheck(
                            action_index=idx,
                            target_user_id=actor.id,
                            group_id=chk.group_id,
                            conversation_id=chk.conversation_id,
                            group_name=chk.group_name,
                            check_kind="already_group_leader_check",
                            field_name="requested_action.conversation_ids",
                        )
                    )

            member_request_cap_checks.append(
                _PhaseBMemberRequestCapCheck(
                    action_index=idx,
                    org_id=request.org_id,
                    requested_by_user_id=actor.id,
                )
            )

        # --------------------------------------------------------------
        # V3 Slice 1: Composable Scheduler Creation & Management Bundles
        # --------------------------------------------------------------

        elif isinstance(action, ScheduleActionAction):
            from app.services.scheduled_action_service import (
                ACTIVE_SCHEDULE_CAP,
                ACTIVE_SCHEDULE_STATUSES,
                RELATIVE_RESOLVE_TOLERANCE_SECONDS,
                resolve_relative_anchor_timestamp,
                validate_schedule_time_window,
            )

            # Check inclusive active-schedule cap once per creation bundle (on idx == 0)
            if idx == 0:
                existing_active = int(
                    (
                        await session.exec(
                            select(func.count(ScheduledAction.id)).where(
                                ScheduledAction.owner_user_id == actor.id,
                                ScheduledAction.org_id == request.org_id,
                                ScheduledAction.status.in_(ACTIVE_SCHEDULE_STATUSES),
                            )
                        )
                    ).one()
                )
                if existing_active + len(request.actions) > ACTIVE_SCHEDULE_CAP:
                    errors.append(
                        ProposalValidationErrorItem(
                            action_index=0,
                            field="actions",
                            code="schedule_limit_reached",
                            message=(
                                f"You already have {existing_active} active scheduled action(s) in "
                                f"this organization; adding {len(request.actions)} exceeds the "
                                f"limit of {ACTIVE_SCHEDULE_CAP}."
                            ),
                        )
                    )

            # Track resolved run_at per step_ref for depth-1 chained children
            if idx == 0:
                resolved_run_at_by_ref: dict[str, datetime] = {}

            resolved_run_at: Optional[datetime] = None
            trig = action.trigger
            if isinstance(trig, AtTimeTrigger):
                bounds_err = validate_schedule_time_window(trig.run_at, now_utc)
                if bounds_err is not None:
                    errors.append(
                        ProposalValidationErrorItem(
                            action_index=idx,
                            field="trigger.run_at",
                            code=bounds_err[0],
                            message=bounds_err[1],
                        )
                    )
                else:
                    resolved_run_at = trig.run_at
            elif isinstance(trig, RelativeToEventTrigger):
                trig_act = await _load_activity_state(
                    trig.activity_id,
                    track_expected_facts_version=isinstance(
                        action.action, SchedulablePostGroupNoticeAction
                    ),
                )
                if trig_act is None:
                    errors.append(
                        ProposalValidationErrorItem(
                            action_index=idx,
                            field="trigger.activity_id",
                            code="activity_not_found",
                            message=f"Activity {trig.activity_id} not found.",
                        )
                    )
                elif trig_act.registration_mode == "TEAM":
                    errors.append(
                        ProposalValidationErrorItem(
                            action_index=idx,
                            field="trigger.activity_id",
                            code="team_mode_unsupported",
                            message="Scheduled actions are not supported for TEAM registration activities.",
                        )
                    )
                elif trig_act.status in (ActivityStatus.CANCELLED, ActivityStatus.ARCHIVED):
                    errors.append(
                        ProposalValidationErrorItem(
                            action_index=idx,
                            field="trigger.activity_id",
                            code="activity_cancelled",
                            message=f"Activity '{trig_act.title}' is {trig_act.status.value}.",
                        )
                    )
                else:
                    sess_map = {
                        int(s.id): s
                        for s in virtual_sessions_by_act.get(trig.activity_id, [])
                        if s.id is not None
                    }
                    if trig.session_id is not None and trig.session_id in sess_map:
                        s_obj = sess_map[trig.session_id]
                        hydrated_sessions[int(s_obj.id)] = HydratedSessionOut(
                            id=int(s_obj.id),
                            activity_id=trig.activity_id,
                            session_number=s_obj.session_number,
                            session_date=s_obj.session_date,
                            start_time=s_obj.start_time,
                            end_time=s_obj.end_time,
                            location=s_obj.location,
                        )
                    anchor_ts = resolve_relative_anchor_timestamp(
                        trig_act,  # type: ignore[arg-type]
                        sess_map,  # type: ignore[arg-type]
                        anchor=trig.anchor,
                        session_id=trig.session_id,
                    )
                    if anchor_ts is None:
                        errors.append(
                            ProposalValidationErrorItem(
                                action_index=idx,
                                field="trigger.anchor",
                                code="anchor_timestamp_unset",
                                message=f"Anchor '{trig.anchor}' is not set or session was not found.",
                            )
                        )
                    else:
                        cand_run = anchor_ts + timedelta(minutes=trig.offset_minutes)
                        bounds_err = validate_schedule_time_window(cand_run, now_utc)
                        if bounds_err is not None:
                            errors.append(
                                ProposalValidationErrorItem(
                                    action_index=idx,
                                    field="trigger.offset_minutes",
                                    code=bounds_err[0],
                                    message=bounds_err[1],
                                )
                            )
                        elif (
                            abs((cand_run - trig.expected_resolved_run_at).total_seconds())
                            > RELATIVE_RESOLVE_TOLERANCE_SECONDS
                        ):
                            errors.append(
                                ProposalValidationErrorItem(
                                    action_index=idx,
                                    field="trigger.expected_resolved_run_at",
                                    code="stale_schedule_time",
                                    message="Resolved trigger time drifted from expected_resolved_run_at.",
                                )
                            )
                        else:
                            resolved_run_at = cand_run
            else:
                assert isinstance(trig, AfterScheduleTrigger)
                parent_run = resolved_run_at_by_ref.get(trig.depends_on_ref)
                if parent_run is not None:
                    resolved_run_at = parent_run + timedelta(minutes=trig.delay_minutes)

            if action.step_ref is not None and resolved_run_at is not None:
                resolved_run_at_by_ref[action.step_ref] = resolved_run_at

            # Validate inner action
            inner_act = action.action
            if isinstance(inner_act, SchedulablePostGroupNoticeAction):
                has_notice_power = await PermissionService.can(
                    session, actor, POWER_GROUP_NOTICE_SEND, org_id=request.org_id
                )
                if not has_notice_power:
                    errors.append(
                        ProposalValidationErrorItem(
                            action_index=idx,
                            field="action.type",
                            code="missing_power",
                            message=(
                                f"Missing required power '{POWER_GROUP_NOTICE_SEND}' "
                                f"for organization {request.org_id}."
                            ),
                        )
                    )
                if inner_act.include_parent_created_group and not settings.MESSAGING_ENABLED:
                    errors.append(
                        ProposalValidationErrorItem(
                            action_index=idx,
                            field="action.include_parent_created_group",
                            code="messaging_disabled",
                            message="Messaging must be enabled to target a parent-created activity group.",
                        )
                    )
                if inner_act.linked_activity_id is not None:
                    l_act = await _load_activity_state(
                        inner_act.linked_activity_id,
                        track_expected_facts_version=True,
                    )
                    if l_act is None:
                        errors.append(
                            ProposalValidationErrorItem(
                                action_index=idx,
                                field="action.linked_activity_id",
                                code="activity_not_found",
                                message=f"Activity {inner_act.linked_activity_id} not found.",
                            )
                        )
                    elif l_act.registration_mode == "TEAM":
                        errors.append(
                            ProposalValidationErrorItem(
                                action_index=idx,
                                field="action.linked_activity_id",
                                code="team_mode_unsupported",
                                message="Scheduled actions are not supported for TEAM registration activities.",
                            )
                        )
                    elif l_act.status in (ActivityStatus.CANCELLED, ActivityStatus.ARCHIVED):
                        errors.append(
                            ProposalValidationErrorItem(
                                action_index=idx,
                                field="action.linked_activity_id",
                                code="activity_cancelled",
                                message=f"Activity '{l_act.title}' is {l_act.status.value}.",
                            )
                        )
                    else:
                        live_facts = initial_facts_version_by_act.get(inner_act.linked_activity_id)
                        if (
                            inner_act.expected_facts_version is not None
                            and live_facts is not None
                            and inner_act.expected_facts_version != live_facts
                        ):
                            errors.append(
                                ProposalValidationErrorItem(
                                    action_index=idx,
                                    field="action.expected_facts_version",
                                    code="stale_activity",
                                    message=(
                                        f"Activity '{l_act.title}' facts changed; refresh before scheduling."
                                    ),
                                )
                            )

                if inner_act.conversation_ids:
                    by_cid, _ = await _load_groups_by_cids(inner_act.conversation_ids)
                    missing_cids = [c for c in inner_act.conversation_ids if c not in by_cid]
                    if missing_cids:
                        errors.append(
                            ProposalValidationErrorItem(
                                action_index=idx,
                                field="action.conversation_ids",
                                code="group_not_found",
                                message=f"Active organization group(s) not found: {', '.join(missing_cids)}.",
                            )
                        )
                    else:
                        disabled_names: list[str] = []
                        for cid in inner_act.conversation_ids:
                            grp = by_cid[cid]
                            if inner_act.save_as_knowledge and not grp.assistant_enabled:
                                disabled_names.append(grp.name)
                            if has_notice_power:
                                messaging_checks.append(
                                    _PhaseBMessagingCheck(
                                        action_index=idx,
                                        target_user_id=actor.id,
                                        group_id=str(grp.id),
                                        conversation_id=cid,
                                        group_name=grp.name,
                                        check_kind="notice_manager",
                                        field_name="action.conversation_ids",
                                    )
                                )
                        if disabled_names:
                            warnings.append(
                                f"Group assistant is disabled in {', '.join(disabled_names)}; "
                                "notice will be posted without saving group knowledge there."
                            )
                if inner_act.save_as_knowledge:
                    _, _, was_truncated = _derive_notice_knowledge(inner_act)
                    if was_truncated:
                        warnings.append(
                            "Notice text exceeds 1000 characters; saved group knowledge will "
                            "be shortened to 1000 characters unless knowledge_statement is provided."
                        )
                    if inner_act.knowledge_activity_id is not None:
                        await _validate_linkable_activity(
                            idx, "action.knowledge_activity_id", inner_act.knowledge_activity_id
                        )
            else:
                # One of the other 13 SchedulableAction V2Actions
                inner_aid = getattr(inner_act, "activity_id", None)
                team_blocked = False
                if isinstance(inner_aid, int):
                    a_state = await _load_activity_state(
                        inner_aid,
                        track_expected_version=(inner_act.type in VERSIONED_SCHEDULE_ACTION_TYPES),
                        track_expected_facts_version=True,
                    )
                    if a_state is not None and a_state.registration_mode == "TEAM":
                        errors.append(
                            ProposalValidationErrorItem(
                                action_index=idx,
                                field="action.activity_id",
                                code="team_mode_unsupported",
                                message="Scheduled actions are not supported for TEAM registration activities.",
                            )
                        )
                        team_blocked = True

                if not team_blocked:
                    eval_now = resolved_run_at or now_utc
                    inner_phase = await validate_proposal_phase_a_in_readonly_tx(
                        session,
                        actor=actor,
                        request=ValidateProposalInput(
                            org_id=request.org_id,
                            actions=[inner_act],  # type: ignore[list-item]
                        ),
                        now_utc=eval_now,
                    )
                    expected_versions.update(inner_phase.out.expected_versions)
                    expected_facts_versions.update(inner_phase.out.expected_facts_versions)
                    warnings.extend(inner_phase.out.warnings)
                    for a_ent in inner_phase.out.hydrated_entities.activities:
                        hydrated_activities[a_ent.id] = a_ent
                    for s_ent in inner_phase.out.hydrated_entities.sessions:
                        hydrated_sessions[s_ent.id] = s_ent
                    for stu_ent in inner_phase.out.hydrated_entities.students:
                        hydrated_students[stu_ent.student_id] = stu_ent
                    for g_ent in inner_phase.out.hydrated_entities.groups:
                        hydrated_groups[g_ent.group_id] = g_ent
                    for i_err in inner_phase.out.errors:
                        errors.append(
                            ProposalValidationErrorItem(
                                action_index=idx,
                                field=(
                                    f"action.{i_err.field}" if i_err.field else "action"
                                ),
                                code=i_err.code,
                                message=i_err.message,
                            )
                        )
                    for m_chk in inner_phase.messaging_checks:
                        messaging_checks.append(
                            _PhaseBMessagingCheck(
                                action_index=idx,
                                target_user_id=m_chk.target_user_id,
                                group_id=m_chk.group_id,
                                conversation_id=m_chk.conversation_id,
                                group_name=m_chk.group_name,
                                check_kind=m_chk.check_kind,
                                field_name=f"action.{m_chk.field_name}",
                            )
                        )
                    for k_chk in inner_phase.ai_knowledge_checks:
                        ai_knowledge_checks.append(
                            _PhaseBAIKnowledgeCheck(
                                action_index=idx,
                                group_id=k_chk.group_id,
                                conversation_id=k_chk.conversation_id,
                                item_id=k_chk.item_id,
                            )
                        )

        elif isinstance(
            action,
            (
                RescheduleScheduledActionAction,
                CancelScheduledActionAction,
                ResumeScheduledActionAction,
            ),
        ):
            from app.services.scheduled_action_service import (
                MIN_SCHEDULE_LEAD_SECONDS,
                RELATIVE_RESOLVE_TOLERANCE_SECONDS,
                _has_started_delivery,
                _parse_inner_schedulable_action,
                resolve_relative_anchor_timestamp,
                validate_schedule_time_window,
            )

            # Load all targeted scheduled actions once (on idx == 0) for conflict detection
            if idx == 0:
                mgmt_ids = [
                    uuid.UUID(a.scheduled_action_id)
                    for a in request.actions
                    if isinstance(
                        a,
                        (
                            RescheduleScheduledActionAction,
                            CancelScheduledActionAction,
                            ResumeScheduledActionAction,
                        ),
                    )
                ]
                loaded_mgmt_rows = {
                    str(r.id): r
                    for r in (
                        await session.exec(
                            select(ScheduledAction).where(
                                ScheduledAction.id.in_(mgmt_ids),
                                ScheduledAction.org_id == request.org_id,
                                ScheduledAction.owner_user_id == actor.id,
                            )
                        )
                    ).all()
                }
                cancelled_target_ids = {
                    a.scheduled_action_id
                    for a in request.actions
                    if isinstance(a, CancelScheduledActionAction)
                }

            row = loaded_mgmt_rows.get(action.scheduled_action_id)
            if row is None:
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="scheduled_action_id",
                        code="scheduled_action_not_found",
                        message=f"Scheduled action {action.scheduled_action_id} not found.",
                    )
                )
                continue

            hydrated_scheduled_actions[str(row.id)] = HydratedScheduledActionOut(
                id=str(row.id),
                title=row.title,
                edit_rev=row.edit_rev,
                action_type=row.action_type,
                status=row.status,  # type: ignore[arg-type]
                trigger_type=row.trigger_type,  # type: ignore[arg-type]
                run_at=row.run_at,
                run_at_local_label=format_campus_local_label(row.run_at, row.display_timezone),
                linked_activity_id=row.linked_activity_id,
                pause_reason=row.pause_reason,
            )

            if row.linked_activity_id is not None:
                await _load_activity_state(
                    row.linked_activity_id,
                    track_expected_facts_version=(row.expected_facts_version is not None),
                )

            if isinstance(action, CancelScheduledActionAction):
                if row.status == "running":
                    errors.append(
                        ProposalValidationErrorItem(
                            action_index=idx,
                            field="scheduled_action_id",
                            code="already_running",
                            message="Scheduled action is currently executing.",
                        )
                    )
                elif row.status in ("succeeded", "failed"):
                    errors.append(
                        ProposalValidationErrorItem(
                            action_index=idx,
                            field="scheduled_action_id",
                            code="schedule_terminal",
                            message=f"Scheduled action is already '{row.status}'.",
                        )
                    )
                elif row.status != "cancelled" and row.edit_rev != action.expected_edit_rev:
                    errors.append(
                        ProposalValidationErrorItem(
                            action_index=idx,
                            field="expected_edit_rev",
                            code="stale_scheduled_action",
                            message="Scheduled action was updated elsewhere; refresh and retry.",
                        )
                    )
                continue

            # Reschedule or Resume
            if (
                row.depends_on_schedule_id is not None
                and str(row.depends_on_schedule_id) in cancelled_target_ids
            ):
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="scheduled_action_id",
                        code="conflicting_schedule_bundle",
                        message="Cannot cancel parent scheduled action while modifying its child in the same bundle.",
                    )
                )
                continue

            inner_parsed = _parse_inner_schedulable_action(row)
            missing_inner_auth = await check_action_authorization(
                session, actor, request.org_id, inner_parsed
            )
            if missing_inner_auth is not None:
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="type",
                        code="permission_denied",
                        message=f"Missing required permission: {missing_inner_auth}.",
                    )
                )
                continue

            if row.edit_rev != action.expected_edit_rev:
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="expected_edit_rev",
                        code="stale_scheduled_action",
                        message="Scheduled action was updated elsewhere; refresh and retry.",
                    )
                )
                continue

            if isinstance(action, RescheduleScheduledActionAction):
                if row.status == "paused_stale":
                    errors.append(
                        ProposalValidationErrorItem(
                            action_index=idx,
                            field="scheduled_action_id",
                            code="schedule_paused_stale",
                            message="Scheduled action is paused for review; use resume_scheduled_action instead.",
                        )
                    )
                    continue
                if row.status == "running":
                    errors.append(
                        ProposalValidationErrorItem(
                            action_index=idx,
                            field="scheduled_action_id",
                            code="already_running",
                            message="Scheduled action is currently executing.",
                        )
                    )
                    continue
                if row.status not in ("waiting_parent", "pending"):
                    errors.append(
                        ProposalValidationErrorItem(
                            action_index=idx,
                            field="scheduled_action_id",
                            code="schedule_terminal",
                            message=f"Cannot modify scheduled action in status '{row.status}'.",
                        )
                    )
                    continue
            else:
                assert isinstance(action, ResumeScheduledActionAction)
                if row.status != "paused_stale":
                    errors.append(
                        ProposalValidationErrorItem(
                            action_index=idx,
                            field="scheduled_action_id",
                            code="schedule_not_paused",
                            message=f"Only paused_stale actions can be resumed (current: {row.status}).",
                        )
                    )
                    continue
                needs_trig = (
                    row.pause_reason in ("trigger_time_passed", "anchor_session_deleted")
                    or row.run_at is None
                    or ensure_timezone_aware(row.run_at) <= now_utc + timedelta(seconds=MIN_SCHEDULE_LEAD_SECONDS)  # type: ignore[operator]
                )
                if needs_trig and action.trigger is None:
                    errors.append(
                        ProposalValidationErrorItem(
                            action_index=idx,
                            field="trigger",
                            code="trigger_required_to_resume",
                            message="A new future trigger time is required to resume this scheduled action.",
                        )
                    )
                    continue

            # Notice edit checks
            notice_edit = bool(
                action.model_fields_set & {"updated_notice_title", "updated_notice_text"}
            )
            if notice_edit:
                if row.action_type != "post_group_notice":
                    errors.append(
                        ProposalValidationErrorItem(
                            action_index=idx,
                            field="updated_notice_text",
                            code="invalid_patch_for_action",
                            message="Notice title/text edits are only valid for post_group_notice.",
                        )
                    )
                elif _has_started_delivery(row.delivery_progress):
                    errors.append(
                        ProposalValidationErrorItem(
                            action_index=idx,
                            field="updated_notice_text",
                            code="delivery_already_started",
                            message="Cannot edit notice text after delivery has started.",
                        )
                    )
                else:
                    eff_title = (
                        action.updated_notice_title
                        if "updated_notice_title" in action.model_fields_set
                        else row.action_payload.get("title")
                    )
                    eff_text = (
                        action.updated_notice_text
                        if "updated_notice_text" in action.model_fields_set
                        and action.updated_notice_text is not None
                        else str(row.action_payload.get("text") or "")
                    )
                    if len(format_notice_wire_text(eff_title, eff_text).encode("utf-8")) > 7600:
                        errors.append(
                            ProposalValidationErrorItem(
                                action_index=idx,
                                field="updated_notice_text",
                                code="notice_too_long",
                                message="Formatted notice text exceeds 7600 UTF-8 bytes.",
                            )
                        )

            # Trigger / delay validation by chain_depth
            req_delay = (
                action.delay_minutes
                if isinstance(action, RescheduleScheduledActionAction)
                else None
            )
            if row.chain_depth == 1:
                if row.status == "waiting_parent" and action.trigger is not None:
                    errors.append(
                        ProposalValidationErrorItem(
                            action_index=idx,
                            field="trigger",
                            code="invalid_trigger_for_chained_action",
                            message="Waiting chained actions only support delay_minutes updates.",
                        )
                    )
                elif row.status != "waiting_parent":
                    if req_delay is not None:
                        errors.append(
                            ProposalValidationErrorItem(
                                action_index=idx,
                                field="delay_minutes",
                                code="invalid_delay_for_armed_action",
                                message="Cannot update delay_minutes after parent completed.",
                            )
                        )
                    if action.trigger is not None and not isinstance(action.trigger, AtTimeTrigger):
                        errors.append(
                            ProposalValidationErrorItem(
                                action_index=idx,
                                field="trigger",
                                code="invalid_trigger_for_chained_action",
                                message="Armed chained actions only accept at_time triggers.",
                            )
                        )
            elif req_delay is not None:
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=idx,
                        field="delay_minutes",
                        code="invalid_delay_for_root_action",
                        message="delay_minutes is only valid for chained after_schedule actions.",
                    )
                )

            if action.trigger is not None:
                if isinstance(action.trigger, AtTimeTrigger):
                    b_err = validate_schedule_time_window(action.trigger.run_at, now_utc)
                    if b_err is not None:
                        errors.append(
                            ProposalValidationErrorItem(
                                action_index=idx,
                                field="trigger.run_at",
                                code=b_err[0],
                                message=b_err[1],
                            )
                        )
                elif isinstance(action.trigger, RelativeToEventTrigger):
                    if (
                        row.linked_activity_id is not None
                        and action.trigger.activity_id != row.linked_activity_id
                    ):
                        errors.append(
                            ProposalValidationErrorItem(
                                action_index=idx,
                                field="trigger.activity_id",
                                code="activity_mismatch",
                                message="trigger.activity_id must match linked_activity_id.",
                            )
                        )
                    else:
                        t_act = await _load_activity_state(action.trigger.activity_id)
                        if t_act is None:
                            errors.append(
                                ProposalValidationErrorItem(
                                    action_index=idx,
                                    field="trigger.activity_id",
                                    code="activity_not_found",
                                    message=f"Activity {action.trigger.activity_id} not found.",
                                )
                            )
                        elif t_act.registration_mode == "TEAM":
                            errors.append(
                                ProposalValidationErrorItem(
                                    action_index=idx,
                                    field="trigger.activity_id",
                                    code="team_mode_unsupported",
                                    message="TEAM activities are not supported for scheduled actions.",
                                )
                            )
                        else:
                            s_map = {
                                int(s.id): s
                                for s in virtual_sessions_by_act.get(
                                    action.trigger.activity_id, []
                                )
                                if s.id is not None
                            }
                            a_ts = resolve_relative_anchor_timestamp(
                                t_act,  # type: ignore[arg-type]
                                s_map,  # type: ignore[arg-type]
                                anchor=action.trigger.anchor,
                                session_id=action.trigger.session_id,
                            )
                            if a_ts is None:
                                errors.append(
                                    ProposalValidationErrorItem(
                                        action_index=idx,
                                        field="trigger.anchor",
                                        code="anchor_timestamp_unset",
                                        message=f"Anchor '{action.trigger.anchor}' is not set.",
                                    )
                                )
                            else:
                                c_run = a_ts + timedelta(minutes=action.trigger.offset_minutes)
                                b_err = validate_schedule_time_window(c_run, now_utc)
                                if b_err is not None:
                                    errors.append(
                                        ProposalValidationErrorItem(
                                            action_index=idx,
                                            field="trigger.offset_minutes",
                                            code=b_err[0],
                                            message=b_err[1],
                                        )
                                    )
                                elif (
                                    abs(
                                        (
                                            c_run - action.trigger.expected_resolved_run_at
                                        ).total_seconds()
                                    )
                                    > RELATIVE_RESOLVE_TOLERANCE_SECONDS
                                ):
                                    errors.append(
                                        ProposalValidationErrorItem(
                                            action_index=idx,
                                            field="trigger.expected_resolved_run_at",
                                            code="stale_schedule_time",
                                            message="Resolved schedule time drifted from expected_resolved_run_at.",
                                        )
                                    )

    valid = len(errors) == 0
    allowed_variants: list[ProposalVariant]
    if not valid:
        allowed_variants = []
    elif is_create_bundle:
        allowed_variants = ["publish", "draft"] if not publish_blockers else ["draft"]
    else:
        allowed_variants = ["execute"]

    out = ValidateProposalOut(
        valid=valid,
        allowed_variants=allowed_variants,
        publish_blockers=publish_blockers,
        errors=errors,
        warnings=warnings,
        expected_versions=expected_versions,
        expected_facts_versions=expected_facts_versions,
        hydrated_entities=HydratedEntitiesOut(
            activities=list(hydrated_activities.values()),
            sessions=list(hydrated_sessions.values()),
            students=list(hydrated_students.values()),
            groups=list(hydrated_groups.values()),
            org_members=list(hydrated_org_members.values()),
            presets=list(hydrated_presets.values()),
            scheduled_actions=list(hydrated_scheduled_actions.values()),
        ),
    )
    return DryRunPhaseAResult(
        out=out,
        is_create_bundle=is_create_bundle,
        actor_id=actor.id,
        messaging_checks=messaging_checks,
        ai_escalation_checks=ai_escalation_checks,
        ai_knowledge_checks=ai_knowledge_checks,
        member_request_cap_checks=member_request_cap_checks,
        president_user_id=president_user_id,
        president_name=president_name,
        concrete_inner_action=concrete_inner_action,
        inner_expected_versions=inner_expected_versions,
        inner_warnings=inner_warnings,
        already_leader_group_cids=already_leader_group_cids,
        requester_already_notice_cids=requester_already_notice_cids,
    )


async def validate_proposal_in_readonly_tx(
    session: AsyncSession,
    *,
    actor: User,
    request: ValidateProposalInput,
) -> ValidateProposalOut:
    """Backward-compatible single-phase read-only dry-run helper (Phase A only)."""
    phase_a = await validate_proposal_phase_a_in_readonly_tx(
        session,
        actor=actor,
        request=request,
    )
    return phase_a.out


async def _fetch_conversation_members_bounded(
    engine_client: MessagingEngineClient,
    conversation_ids: Sequence[str],
) -> dict[str, tuple[Optional[list[Any]], Optional[str]]]:
    """Fetch Messaging members for unique conversations with Semaphore(5), 3s/group, 10s total.

    Returns `{cid: (members_list, None)}` on success, `{cid: (None, "not_found")}` on 404,
    or `{cid: (None, "unavailable")}` on timeout/5xx/transport error.
    """
    unique_cids = list(dict.fromkeys(conversation_ids))
    if not unique_cids:
        return {}

    sem = asyncio.Semaphore(_MESSAGING_CONCURRENCY)
    results: dict[str, tuple[Optional[list[Any]], Optional[str]]] = {}

    async def _one(cid: str) -> None:
        async with sem:
            try:
                members = await asyncio.wait_for(
                    engine_client.list_all_members_as_service(cid),
                    timeout=_MESSAGING_PER_GROUP_TIMEOUT,
                )
                results[cid] = (list(members), None)
            except EngineHTTPStatusError as exc:
                if exc.status_code == 404:
                    results[cid] = (None, "not_found")
                else:
                    results[cid] = (None, "unavailable")
            except (EngineError, asyncio.TimeoutError):
                results[cid] = (None, "unavailable")

    tasks = [asyncio.create_task(_one(cid)) for cid in unique_cids]
    _, pending = await asyncio.wait(tasks, timeout=_MESSAGING_OVERALL_TIMEOUT)
    for task in pending:
        task.cancel()
    if pending:
        await asyncio.gather(*pending, return_exceptions=True)
    for cid in unique_cids:
        if cid not in results:
            results[cid] = (None, "unavailable")
    return results


async def run_validate_proposal_phase_b(
    *,
    phase_a: DryRunPhaseAResult,
    engine_client: Optional[MessagingEngineClient],
    ai_client: Optional[AIEngineClient],
    skip_member_request_cap: bool = False,
    viewer_user_id: Optional[str] = None,
) -> ValidateProposalOut:
    """Phase B of two-phase dry-run validation: Messaging & AI Engine HTTP outside any DB TX."""
    has_external = bool(
        phase_a.messaging_checks
        or phase_a.ai_escalation_checks
        or phase_a.ai_knowledge_checks
        or (phase_a.member_request_cap_checks and not skip_member_request_cap)
    )
    if not has_external:
        return phase_a.out

    errors = list(phase_a.out.errors)
    warnings = list(phase_a.out.warnings)
    groups_by_gid = {g.group_id: g for g in phase_a.out.hydrated_entities.groups}
    hydrated_escalations: dict[tuple[str, int], HydratedEscalationOut] = {
        (e.group_id, e.id): e for e in phase_a.out.hydrated_entities.escalations
    }
    hydrated_knowledge: dict[tuple[str, int], HydratedKnowledgeOut] = {
        (k.group_id, k.id): k for k in phase_a.out.hydrated_entities.knowledge_items
    }

    # 1. Messaging membership / role checks
    if phase_a.messaging_checks:
        need_required_messaging = any(
            c.check_kind != "hydrate_member_count" for c in phase_a.messaging_checks
        )
        if engine_client is None:
            if need_required_messaging:
                raise ServiceUnavailableError(
                    "Messaging service temporarily unavailable",
                    details={"code": "messaging_unavailable"},
                )
        else:
            all_cids = [c.conversation_id for c in phase_a.messaging_checks]
            member_map = await _fetch_conversation_members_bounded(engine_client, all_cids)

            # Enrich HydratedGroupOut.member_count (human-only, nulled when viewer is non-member!)
            effective_viewer_id = viewer_user_id or phase_a.actor_id
            for cid, (members, err_kind) in member_map.items():
                if err_kind is not None or members is None:
                    continue
                viewer_is_member = any(
                    m.kind == "human" and m.sub == effective_viewer_id for m in members
                )
                human_count = sum(1 for m in members if m.kind == "human")
                for gid, g_ent in list(groups_by_gid.items()):
                    if g_ent.conversation_id == cid:
                        groups_by_gid[gid] = g_ent.model_copy(
                            update={"member_count": human_count if viewer_is_member else None}
                        )

            not_leader_by_idx: dict[tuple[int, str], list[str]] = defaultdict(list)
            pres_not_leader_by_idx: dict[tuple[int, str], list[str]] = defaultdict(list)
            not_member_by_idx: dict[tuple[int, str], list[str]] = defaultdict(list)
            already_leader_hits: dict[int, set[str]] = defaultdict(set)
            requester_notice_leader_hits: dict[int, set[str]] = defaultdict(set)

            for chk in phase_a.messaging_checks:
                members, err_kind = member_map.get(chk.conversation_id, (None, "unavailable"))
                if chk.check_kind == "hydrate_member_count":
                    continue
                if err_kind == "not_found":
                    errors.append(
                        ProposalValidationErrorItem(
                            action_index=chk.action_index,
                            field=chk.field_name,
                            code="group_not_found",
                            message=f"Group '{chk.group_name}' ({chk.conversation_id}) was not found in Messaging.",
                        )
                    )
                    continue
                if err_kind is not None or members is None:
                    raise ServiceUnavailableError(
                        "Messaging service temporarily unavailable",
                        details={"code": "messaging_unavailable"},
                    )
                target_member = next(
                    (m for m in members if m.kind == "human" and m.sub == chk.target_user_id),
                    None,
                )
                if chk.check_kind == "notice_manager":
                    if target_member is None or target_member.role != "manager":
                        not_leader_by_idx[(chk.action_index, chk.field_name)].append(
                            f"{chk.group_name} ({chk.conversation_id})"
                        )
                elif chk.check_kind == "president_notice_manager":
                    if target_member is None or target_member.role != "manager":
                        pres_not_leader_by_idx[(chk.action_index, chk.field_name)].append(
                            f"{chk.group_name} ({chk.conversation_id})"
                        )
                elif chk.check_kind == "assistant_member":
                    if target_member is None:
                        not_member_by_idx[(chk.action_index, chk.field_name)].append(
                            f"{chk.group_name} ({chk.group_id})"
                        )
                elif chk.check_kind == "already_group_leader_check":
                    if target_member is not None and target_member.role == "manager":
                        already_leader_hits[chk.action_index].add(chk.conversation_id)
                elif chk.check_kind == "requester_notice_already_leader_check":
                    if target_member is not None and target_member.role == "manager":
                        requester_notice_leader_hits[chk.action_index].add(chk.conversation_id)

            for (a_idx, f_name), labels in not_leader_by_idx.items():
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=a_idx,
                        field=f_name,
                        code="not_group_leader",
                        message=(
                            "You must be a Messaging group leader (manager) to post notices "
                            f"in: {', '.join(labels)}."
                        ),
                    )
                )
            for (a_idx, f_name), labels in pres_not_leader_by_idx.items():
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=a_idx,
                        field=f_name,
                        code="president_not_group_leader",
                        message=(
                            "The organization's Real President is not a group leader (manager) "
                            f"of: {', '.join(labels)}."
                        ),
                    )
                )
            for (a_idx, f_name), labels in not_member_by_idx.items():
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=a_idx,
                        field=f_name,
                        code="not_group_member",
                        message=(
                            "You must be a member of the group to manage its assistant: "
                            f"{', '.join(labels)}."
                        ),
                    )
                )
            if phase_a.already_leader_group_cids:
                all_req_cids = set(phase_a.already_leader_group_cids)
                for a_idx, hit_cids in already_leader_hits.items():
                    if all_req_cids.issubset(hit_cids):
                        errors.append(
                            ProposalValidationErrorItem(
                                action_index=a_idx,
                                field="requested_action.conversation_ids",
                                code="already_group_leader",
                                message="You are already a group leader (manager) of all requested groups.",
                            )
                        )
                    elif hit_cids:
                        warnings.append(
                            "You are already a group leader in some of the requested groups."
                        )
            if phase_a.requester_already_notice_cids:
                all_req_notice = set(phase_a.requester_already_notice_cids)
                for a_idx, hit_cids in requester_notice_leader_hits.items():
                    if all_req_notice.issubset(hit_cids):
                        errors.append(
                            ProposalValidationErrorItem(
                                action_index=a_idx,
                                field="requested_action",
                                code="already_authorized",
                                message="You already hold group_notice.send and lead all target groups, so you can post directly.",
                            )
                        )

    # 2. AI Engine escalation / conflict checks
    if phase_a.ai_escalation_checks:
        if ai_client is None:
            raise ServiceUnavailableError(
                "Assistant service temporarily unavailable",
                details={"code": "assistant_unavailable"},
            )
        for esc_chk in phase_a.ai_escalation_checks:
            try:
                res = await ai_client.get_group_escalation(
                    group_id=esc_chk.group_id,
                    escalation_id=esc_chk.escalation_id,
                    actor_id=phase_a.actor_id,
                )
            except AIEngineUnavailableError:
                raise ServiceUnavailableError(
                    "Assistant service temporarily unavailable",
                    details={"code": "assistant_unavailable"},
                ) from None

            if res.status_code == 404:
                code = (
                    "conflict_not_found"
                    if esc_chk.expected_kind == "conflict"
                    else "escalation_not_found"
                )
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=esc_chk.action_index,
                        field="conflict_id" if esc_chk.expected_kind == "conflict" else "escalation_id",
                        code=code,
                        message=f"Escalation {esc_chk.escalation_id} was not found in group {esc_chk.group_id}.",
                    )
                )
                continue
            if res.status_code != 200:
                raise ServiceUnavailableError(
                    "Assistant service temporarily unavailable",
                    details={"code": "assistant_unavailable"},
                )
            esc_data = json.loads(res.body.decode("utf-8"))
            esc_kind = str(esc_data.get("kind") or "question")
            esc_status = str(esc_data.get("status") or "")
            if esc_status != "open":
                code = (
                    "conflict_not_open"
                    if esc_chk.expected_kind == "conflict"
                    else "escalation_not_open"
                )
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=esc_chk.action_index,
                        field="conflict_id" if esc_chk.expected_kind == "conflict" else "escalation_id",
                        code=code,
                        message=f"Escalation {esc_chk.escalation_id} is already {esc_status}.",
                    )
                )
                continue
            if esc_chk.expected_kind == "question" and esc_kind != "question":
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=esc_chk.action_index,
                        field="escalation_id",
                        code="escalation_not_question",
                        message=f"Escalation {esc_chk.escalation_id} is a conflict, not a question.",
                    )
                )
                continue
            if esc_chk.expected_kind == "conflict" and esc_kind != "conflict":
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=esc_chk.action_index,
                        field="conflict_id",
                        code="escalation_not_conflict",
                        message=f"Escalation {esc_chk.escalation_id} is a question, not a conflict.",
                    )
                )
                continue
            if esc_chk.expected_kind == "conflict":
                item_ids = list(esc_data.get("knowledge_item_ids") or [])
                if esc_chk.resolution_action == "choose_item":
                    if esc_chk.winning_item_id not in item_ids:
                        errors.append(
                            ProposalValidationErrorItem(
                                action_index=esc_chk.action_index,
                                field="winning_item_id",
                                code="invalid_winning_item",
                                message=(
                                    f"winning_item_id {esc_chk.winning_item_id} is not one "
                                    f"of the conflicting items ({item_ids})."
                                ),
                            )
                        )
                        continue
                elif esc_chk.resolution_action == "confirm_core":
                    if esc_data.get("conflict_type") != "leader_vs_core":
                        errors.append(
                            ProposalValidationErrorItem(
                                action_index=esc_chk.action_index,
                                field="resolution_action",
                                code="conflict_not_core_type",
                                message="confirm_core is only valid for leader_vs_core conflicts.",
                            )
                        )
                        continue
                # Hydrate conflict knowledge items
                for k_item in esc_data.get("items") or []:
                    if isinstance(k_item, dict) and isinstance(k_item.get("id"), int):
                        hydrated_knowledge[(esc_chk.group_id, int(k_item["id"]))] = (
                            HydratedKnowledgeOut(
                                id=int(k_item["id"]),
                                group_id=str(k_item.get("group_id") or esc_chk.group_id),
                                conversation_id=esc_chk.conversation_id,
                                topic=str(k_item.get("topic") or ""),
                                statement=str(k_item.get("statement") or ""),
                            )
                        )

            summary_text = str(esc_data.get("topic") or "")
            if esc_kind == "conflict" and isinstance(esc_data.get("conflict_details"), dict):
                detail_summary = esc_data["conflict_details"].get("summary")
                if isinstance(detail_summary, str) and detail_summary.strip():
                    summary_text = detail_summary.strip()
            hydrated_escalations[(esc_chk.group_id, esc_chk.escalation_id)] = (
                HydratedEscalationOut(
                    id=esc_chk.escalation_id,
                    group_id=esc_chk.group_id,
                    conversation_id=esc_chk.conversation_id,
                    kind="conflict" if esc_kind == "conflict" else "question",
                    topic=str(esc_data.get("topic") or ""),
                    summary=summary_text,
                    message_seq=(
                        int(esc_data["message_seq"])
                        if isinstance(esc_data.get("message_seq"), int)
                        else None
                    ),
                )
            )

    # 3. AI Engine active knowledge checks (deduplicated per group_id)
    if phase_a.ai_knowledge_checks:
        if ai_client is None:
            raise ServiceUnavailableError(
                "Assistant service temporarily unavailable",
                details={"code": "assistant_unavailable"},
            )
        items_by_group: dict[str, dict[int, dict[str, Any]]] = {}
        unique_gids = list(dict.fromkeys(c.group_id for c in phase_a.ai_knowledge_checks))
        for gid in unique_gids:
            found_map: dict[int, dict[str, Any]] = {}
            cursor: Optional[int] = None
            for _ in range(10):
                try:
                    res = await ai_client.list_group_knowledge(
                        group_id=gid,
                        actor_id=phase_a.actor_id,
                        limit=200,
                        cursor=cursor,
                    )
                except AIEngineUnavailableError:
                    raise ServiceUnavailableError(
                        "Assistant service temporarily unavailable",
                        details={"code": "assistant_unavailable"},
                    ) from None
                if res.status_code == 404:
                    break
                if res.status_code != 200:
                    raise ServiceUnavailableError(
                        "Assistant service temporarily unavailable",
                        details={"code": "assistant_unavailable"},
                    )
                payload = json.loads(res.body.decode("utf-8"))
                for item in payload.get("items") or []:
                    if isinstance(item, dict) and isinstance(item.get("id"), int):
                        found_map[int(item["id"])] = item
                next_cur = payload.get("next_cursor")
                if not isinstance(next_cur, int):
                    break
                cursor = next_cur
            items_by_group[gid] = found_map

        for k_chk in phase_a.ai_knowledge_checks:
            k_item = items_by_group.get(k_chk.group_id, {}).get(k_chk.item_id)
            if k_item is None:
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=k_chk.action_index,
                        field="item_id",
                        code="knowledge_not_found",
                        message=f"Active knowledge item {k_chk.item_id} was not found in group {k_chk.group_id}.",
                    )
                )
                continue
            hydrated_knowledge[(k_chk.group_id, k_chk.item_id)] = HydratedKnowledgeOut(
                id=k_chk.item_id,
                group_id=k_chk.group_id,
                conversation_id=k_chk.conversation_id,
                topic=str(k_item.get("topic") or ""),
                statement=str(k_item.get("statement") or ""),
            )

    # 4. AI Engine open member-request anti-spam cap check
    if phase_a.member_request_cap_checks and not skip_member_request_cap:
        if ai_client is None:
            raise ServiceUnavailableError(
                "Assistant service temporarily unavailable",
                details={"code": "assistant_unavailable"},
            )
        for cap_chk in phase_a.member_request_cap_checks:
            try:
                res = await ai_client.get_open_member_request_count(
                    org_id=cap_chk.org_id,
                    requested_by_user_id=cap_chk.requested_by_user_id,
                    actor_id=phase_a.actor_id,
                )
            except AIEngineUnavailableError:
                raise ServiceUnavailableError(
                    "Assistant service temporarily unavailable",
                    details={"code": "assistant_unavailable"},
                ) from None
            if res.status_code != 200:
                raise ServiceUnavailableError(
                    "Assistant service temporarily unavailable",
                    details={"code": "assistant_unavailable"},
                )
            cap_data = json.loads(res.body.decode("utf-8"))
            open_count = int(cap_data.get("open_count") or 0)
            limit = int(cap_data.get("limit") or 5)
            if open_count >= limit:
                errors.append(
                    ProposalValidationErrorItem(
                        action_index=cap_chk.action_index,
                        field="requested_action",
                        code="request_limit_reached",
                        message=(
                            f"You already have {open_count} open approval requests (limit {limit}) "
                            "for this organization. Wait for the President to review existing requests first."
                        ),
                    )
                )

    valid = len(errors) == 0
    allowed_variants: list[ProposalVariant]
    if not valid:
        allowed_variants = []
    elif phase_a.is_create_bundle:
        allowed_variants = (
            ["publish", "draft"] if not phase_a.out.publish_blockers else ["draft"]
        )
    else:
        allowed_variants = ["execute"]

    return ValidateProposalOut(
        valid=valid,
        allowed_variants=allowed_variants,
        publish_blockers=list(phase_a.out.publish_blockers),
        errors=errors,
        warnings=warnings,
        expected_versions=dict(phase_a.out.expected_versions),
        expected_facts_versions=dict(phase_a.out.expected_facts_versions),
        hydrated_entities=HydratedEntitiesOut(
            activities=list(phase_a.out.hydrated_entities.activities),
            sessions=list(phase_a.out.hydrated_entities.sessions),
            students=list(phase_a.out.hydrated_entities.students),
            groups=list(groups_by_gid.values()),
            escalations=list(hydrated_escalations.values()),
            knowledge_items=list(hydrated_knowledge.values()),
            org_members=list(phase_a.out.hydrated_entities.org_members),
            presets=list(phase_a.out.hydrated_entities.presets),
            scheduled_actions=list(phase_a.out.hydrated_entities.scheduled_actions),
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
    execution_result: Optional[dict[str, Any]] = None,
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
                execution_result=execution_result,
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


# ------------------------------------------------------------------
# Single-Action Core-DB Flush-Only Executor (Shared by Immediate & Scheduled)
# ------------------------------------------------------------------


async def execute_single_core_db_action_in_tx(
    session: AsyncSession,
    *,
    caller: User,
    org_id: int,
    action: V2Action | SchedulableAction,
    locked_activities: Mapping[int, Activity],
    db_now: datetime,
    exclude_schedule_id: Optional[uuid.UUID] = None,
    create_group_override: Optional[bool] = None,
    publish_children_override: Optional[bool] = None,
) -> tuple[ProposalExecutionResultOut, list[PostCommitActivityEffect]]:
    """Execute ONE flush-only Core-DB action inside an already-locked TX (ZERO commits/HTTP).

    Shared verbatim by immediate `execute_approved_proposal` bundles and scheduled
    `sweep_due_scheduled_actions` TX 2 execution to guarantee 100% parity.
    """
    from app.services.scheduled_action_service import (
        reconcile_scheduled_actions_for_activities_tx,
        reconcile_scheduled_actions_for_activity_tx,
    )

    primary_activity_id: Optional[int] = None
    primary_activity_status: Optional[str] = None
    created_session_ids: list[int] = []
    created_window_ids: list[int] = []
    assigned_volunteer_student_ids: list[int] = []
    post_commit_effects: list[PostCommitActivityEffect] = []
    summary = "Changes applied."

    if isinstance(action, UpdateActivityAction):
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
                exclude_schedule_id=exclude_schedule_id,
            )
        except ValidationError as exc:
            raise ProposalExecutionError(
                status_code=422,
                code="validation_failed",
                message=exc.message,
                record_failed_receipt=True,
            ) from None
        primary_activity_id = act.id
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
        summary = f"Updated {act.title}."

    elif isinstance(action, PublishActivityAction):
        act = locked_activities[action.activity_id]
        if act.status != ActivityStatus.DRAFT:
            raise ProposalExecutionError(
                status_code=422,
                code="validation_failed",
                message=f"Only DRAFT activities can be published (current: {act.status.value}).",
                record_failed_receipt=True,
            )
        assert act.id is not None
        effective_publish_children = (
            action.publish_children
            if publish_children_override is None
            else publish_children_override
        )
        effective_create_group = (
            action.create_group
            if create_group_override is None
            else create_group_override
        )
        if act.parent_activity_id is not None:
            if effective_publish_children:
                raise ProposalExecutionError(
                    status_code=422,
                    code="invalid_override" if publish_children_override else "validation_failed",
                    message="Cannot set publish_children=true when publishing a child role activity.",
                    record_failed_receipt=(publish_children_override is None),
                )
            host_act = locked_activities.get(act.parent_activity_id) or await session.get(
                Activity, act.parent_activity_id
            )
            if host_act is None or host_act.status not in (
                ActivityStatus.PUBLISHED,
                ActivityStatus.ACTIVE,
            ):
                raise ProposalExecutionError(
                    status_code=422,
                    code="validation_failed",
                    message="Host activity must be published before publishing a linked role.",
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
        act.start_date = earliest
        act.end_date = max(ensure_timezone_aware(s.end_time) for s in sess_rows)
        try:
            if act.registration_mode == "TEAM":
                ActivityService.validate_walk_in_settings(act)
                ActivityService.validate_team_settings(
                    act,
                    first_session_start=earliest,
                    publishing=True,
                    enabling=True,
                )
                ActivityService.validate_priority_settings(act, earliest)
            else:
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

        published_acts: list[Activity] = [act]
        published_child_count = 0
        if effective_publish_children and act.parent_activity_id is None:
            # Host `act` is already locked FOR UPDATE root-first; lock children ascending.
            draft_children = list(
                (
                    await session.exec(
                        select(Activity)
                        .where(
                            Activity.parent_activity_id == act.id,
                            Activity.status == ActivityStatus.DRAFT,
                        )
                        .order_by(Activity.id.asc())
                        .with_for_update()
                    )
                ).all()
            )
            for child in draft_children:
                assert child.id is not None
                ch_sessions = await get_eligible_sessions(
                    session, child.id, include_cancelled=False
                )
                if not ch_sessions:
                    raise ProposalExecutionError(
                        status_code=422,
                        code="validation_failed",
                        message=f"Cannot publish child role '{child.role_label}' without any eligible sessions.",
                        record_failed_receipt=True,
                    )
                ch_earliest = min(ensure_timezone_aware(s.start_time) for s in ch_sessions)
                child.start_date = ch_earliest
                child.end_date = max(ensure_timezone_aware(s.end_time) for s in ch_sessions)
                try:
                    if child.registration_mode == "TEAM":
                        ActivityService.validate_walk_in_settings(child)
                        ActivityService.validate_team_settings(
                            child,
                            first_session_start=ch_earliest,
                            publishing=True,
                            enabling=True,
                        )
                        ActivityService.validate_priority_settings(child, ch_earliest)
                    else:
                        ActivityService.validate_v2_activity_invariants(
                            child,
                            earliest_session_start=ch_earliest,
                            validate_questionnaire=False,
                        )
                except ValidationError as exc:
                    raise ProposalExecutionError(
                        status_code=422,
                        code="validation_failed",
                        message=f"Role '{child.role_label}': {exc.message}",
                        record_failed_receipt=True,
                    ) from None
                child.status = ActivityStatus.PUBLISHED
                child.published_at = db_now
                child.updated_at = db_now
                session.add(child)
                published_acts.append(child)
                published_child_count += 1

        await session.flush()
        await reconcile_scheduled_actions_for_activities_tx(
            session,
            [p.id for p in published_acts if p.id is not None],
            event_kind="activity_published",
            exclude_schedule_id=exclude_schedule_id,
            now_utc=db_now,
        )
        primary_activity_id = act.id
        primary_activity_status = act.status.value
        for pub_idx, pub_act in enumerate(published_acts):
            assert pub_act.id is not None
            is_primary = pub_idx == 0
            post_commit_effects.append(
                PostCommitActivityEffect(
                    activity_id=pub_act.id,
                    kind="published",
                    reason="activity_published",
                    create_group=(effective_create_group if is_primary else False),
                    title=pub_act.title,
                    description=pub_act.description,
                    org_id=pub_act.org_id,
                    entry_mode=(
                        pub_act.entry_mode.value
                        if hasattr(pub_act.entry_mode, "value")
                        else str(pub_act.entry_mode)
                    ),
                    registration_mode=pub_act.registration_mode,
                    notify_students=(pub_act.parent_activity_id is None),
                    start_date=pub_act.start_date,
                    registration_close=pub_act.registration_close,
                    is_priority_activity=pub_act.is_priority_activity,
                )
            )
        if published_child_count > 0:
            role_word = "role" if published_child_count == 1 else "roles"
            summary = f"Published {act.title} (+ {published_child_count} linked {role_word})."
        else:
            summary = f"Published {act.title}."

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
        locked_children = list(
            (
                await session.exec(
                    select(Activity)
                    .where(Activity.parent_activity_id == action.activity_id)
                    .order_by(Activity.id.asc())
                    .with_for_update()
                    .execution_options(populate_existing=True)
                )
            ).all()
        )
        await sync_cluster_dates_in_tx(session, action.activity_id)
        act.updated_at = db_now
        session.add(act)
        await session.flush()
        from app.services.scheduled_action_service import (
            reconcile_scheduled_actions_for_activities_tx,
        )
        await reconcile_scheduled_actions_for_activities_tx(
            session,
            [action.activity_id, *(c.id for c in locked_children if c.id is not None)],
            event_kind="session_added",
            exclude_schedule_id=exclude_schedule_id,
            now_utc=db_now,
        )
        primary_activity_id = act.id
        primary_activity_status = act.status.value
        if act.status in (ActivityStatus.PUBLISHED, ActivityStatus.ACTIVE):
            post_commit_effects.append(
                PostCommitActivityEffect(
                    activity_id=action.activity_id,
                    kind="live_updated",
                    reason="session_added",
                )
            )
        summary = f"Added Session {next_num} to {act.title}."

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
        locked_children = list(
            (
                await session.exec(
                    select(Activity)
                    .where(Activity.parent_activity_id == action.activity_id)
                    .order_by(Activity.id.asc())
                    .with_for_update()
                    .execution_options(populate_existing=True)
                )
            ).all()
        )
        await sync_cluster_dates_in_tx(session, action.activity_id)
        act.updated_at = db_now
        session.add(act)
        await session.flush()
        from app.services.scheduled_action_service import (
            reconcile_scheduled_actions_for_activities_tx,
        )
        await reconcile_scheduled_actions_for_activities_tx(
            session,
            [action.activity_id, *(c.id for c in locked_children if c.id is not None)],
            event_kind="session_updated",
            exclude_schedule_id=exclude_schedule_id,
            now_utc=db_now,
        )
        primary_activity_id = act.id
        primary_activity_status = act.status.value
        if act.status in (ActivityStatus.PUBLISHED, ActivityStatus.ACTIVE):
            post_commit_effects.append(
                PostCommitActivityEffect(
                    activity_id=action.activity_id,
                    kind="live_updated",
                    reason="session_updated",
                )
            )
        summary = f"Updated Session {act_sess.session_number} of {act.title}."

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
        cluster_children = list(
            (
                await session.exec(
                    select(Activity)
                    .where(Activity.parent_activity_id == act.id)
                    .order_by(Activity.id.asc())
                    .with_for_update()
                    .execution_options(populate_existing=True)
                )
            ).all()
        )
        try:
            await validate_host_session_change_for_cluster(
                session, act, cluster_children, deleting_session_id=action.session_id
            )
        except ValidationError as exc:
            raise ProposalExecutionError(
                status_code=422,
                code="validation_failed",
                message=exc.message,
                record_failed_receipt=True,
            ) from None
        sess_num = act_sess.session_number
        await session.delete(act_sess)
        await session.flush()
        await sync_cluster_dates_in_tx(session, action.activity_id)
        act.updated_at = db_now
        session.add(act)
        await session.flush()
        from app.services.scheduled_action_service import (
            reconcile_scheduled_actions_for_activities_tx,
        )
        await reconcile_scheduled_actions_for_activities_tx(
            session,
            [action.activity_id, *(c.id for c in cluster_children if c.id is not None)],
            event_kind="session_deleted",
            deleted_session_id=action.session_id,
            exclude_schedule_id=exclude_schedule_id,
            now_utc=db_now,
        )
        primary_activity_id = act.id
        primary_activity_status = act.status.value
        if act.status in (ActivityStatus.PUBLISHED, ActivityStatus.ACTIVE):
            post_commit_effects.append(
                PostCommitActivityEffect(
                    activity_id=action.activity_id,
                    kind="live_updated",
                    reason="session_deleted",
                )
            )
        summary = f"Deleted Session {sess_num} from {act.title}."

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
        next_win_num = max((w.window_number for w in existing_windows), default=0) + 1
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
        primary_activity_id = act.id
        primary_activity_status = act.status.value
        summary = f"Created {action.attendance_mode.value} attendance window #{next_win_num}."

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
        primary_activity_id = act.id
        primary_activity_status = act.status.value
        summary = f"Extended Window #{win.window_number} by {action.additional_minutes} minutes."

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
        primary_activity_id = act.id
        primary_activity_status = act.status.value
        summary = f"Activated Window #{win.window_number}."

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
        primary_activity_id = act.id
        primary_activity_status = act.status.value
        summary = f"Deactivated Window #{win.window_number}."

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
        primary_activity_id = act.id
        primary_activity_status = act.status.value
        summary = (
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
        primary_activity_id = act.id
        primary_activity_status = act.status.value
        summary = f"Removed volunteer from Session {act_sess.session_number}."

    else:
        raise ValueError(f"Unsupported single Core-DB action: {type(action).__name__}")

    result_out = ProposalExecutionResultOut(
        summary=summary,
        activity_id=primary_activity_id,
        activity_status=primary_activity_status,
        created_session_ids=created_session_ids,
        created_window_ids=created_window_ids,
        assigned_volunteer_student_ids=assigned_volunteer_student_ids,
    )
    return result_out, post_commit_effects


async def _run_schedule_creation_preflight_outside_tx(
    *,
    session_maker: Callable[[], AsyncSession],
    engine_client: Optional[MessagingEngineClient],
    ai_client: Optional[AIEngineClient],
    caller: User,
    org_id: int,
    actions: Sequence[ScheduleActionAction],
) -> None:
    """Step 1.5: Live Messaging/AI pre-flight OUTSIDE DB TX for schedule creation bundles."""
    notice_cids: list[str] = []
    member_gids: list[str] = []
    kb_item_checks: list[tuple[str, int]] = []
    for item in actions:
        inner = item.action
        if isinstance(inner, SchedulablePostGroupNoticeAction):
            notice_cids.extend(inner.conversation_ids)
        elif isinstance(inner, AddGroupKnowledgeAction):
            member_gids.extend(inner.group_ids)
        elif isinstance(inner, (UpdateGroupKnowledgeAction, RemoveGroupKnowledgeAction)):
            member_gids.append(inner.group_id)
            kb_item_checks.append((inner.group_id, inner.item_id))

    if not notice_cids and not member_gids:
        return

    groups_by_cid: dict[str, SimpleNamespace] = {}
    groups_by_gid: dict[str, SimpleNamespace] = {}
    async with session_maker() as read_session:
        if notice_cids:
            cid_uuids = [uuid.UUID(c) for c in dict.fromkeys(notice_cids)]
            rows = list(
                (
                    await read_session.exec(
                        select(MessagingGroup).where(
                            MessagingGroup.org_id == org_id,
                            MessagingGroup.status == "active",
                            MessagingGroup.conversation_id.in_(cid_uuids),
                        )
                    )
                ).all()
            )
            for g in rows:
                assert g.conversation_id is not None
                groups_by_cid[str(g.conversation_id)] = SimpleNamespace(
                    id=str(g.id),
                    conversation_id=str(g.conversation_id),
                    name=g.name,
                    assistant_enabled=bool(g.assistant_enabled),
                )
            missing_cids = [c for c in dict.fromkeys(notice_cids) if c not in groups_by_cid]
            if missing_cids:
                raise ProposalExecutionError(
                    status_code=422,
                    code="group_not_found",
                    message=f"Active organization group(s) not found: {', '.join(missing_cids)}.",
                    record_failed_receipt=True,
                )
        if member_gids:
            gid_uuids = [uuid.UUID(g) for g in dict.fromkeys(member_gids)]
            rows = list(
                (
                    await read_session.exec(
                        select(MessagingGroup).where(
                            MessagingGroup.org_id == org_id,
                            MessagingGroup.status == "active",
                            MessagingGroup.conversation_id.is_not(None),
                            MessagingGroup.id.in_(gid_uuids),
                        )
                    )
                ).all()
            )
            for g in rows:
                assert g.conversation_id is not None
                groups_by_gid[str(g.id)] = SimpleNamespace(
                    id=str(g.id),
                    conversation_id=str(g.conversation_id),
                    name=g.name,
                    assistant_enabled=bool(g.assistant_enabled),
                )
            for gid in dict.fromkeys(member_gids):
                grp = groups_by_gid.get(gid)
                if grp is None:
                    raise ProposalExecutionError(
                        status_code=422,
                        code="group_not_found",
                        message=f"Active organization group {gid} not found.",
                        record_failed_receipt=True,
                    )
                if not grp.assistant_enabled:
                    raise ProposalExecutionError(
                        status_code=422,
                        code="assistant_disabled",
                        message=f"Group assistant is disabled in {grp.name}.",
                        record_failed_receipt=True,
                    )

    if engine_client is None:
        raise ProposalExecutionError(
            status_code=503,
            code="transient_upstream_unavailable",
            message="Messaging service temporarily unavailable; please retry.",
            record_failed_receipt=False,
        )

    all_cids = list(
        dict.fromkeys(
            notice_cids + [groups_by_gid[g].conversation_id for g in member_gids]
        )
    )
    member_map = await _fetch_conversation_members_bounded(engine_client, all_cids)
    for cid in all_cids:
        members, err_kind = member_map.get(cid, (None, "unavailable"))
        if err_kind == "not_found":
            raise ProposalExecutionError(
                status_code=422,
                code="group_not_found",
                message=f"Group {cid} was not found in Messaging.",
                record_failed_receipt=True,
            )
        if err_kind is not None or members is None:
            raise ProposalExecutionError(
                status_code=503,
                code="transient_upstream_unavailable",
                message="Messaging service temporarily unavailable; please retry.",
                record_failed_receipt=False,
            )

    not_leader: list[str] = []
    for cid in dict.fromkeys(notice_cids):
        members = member_map[cid][0]
        assert members is not None
        mem = next((m for m in members if m.kind == "human" and m.sub == caller.id), None)
        if mem is None or mem.role != "manager":
            not_leader.append(f"{groups_by_cid[cid].name} ({cid})")
    if not_leader:
        raise ProposalExecutionError(
            status_code=403,
            code="not_group_leader",
            message=f"You are no longer a group leader (manager) of: {', '.join(not_leader)}.",
            record_failed_receipt=False,
        )

    not_member: list[str] = []
    for gid in dict.fromkeys(member_gids):
        cid = groups_by_gid[gid].conversation_id
        members = member_map[cid][0]
        assert members is not None
        mem = next((m for m in members if m.kind == "human" and m.sub == caller.id), None)
        if mem is None:
            not_member.append(f"{groups_by_gid[gid].name} ({gid})")
    if not_member:
        raise ProposalExecutionError(
            status_code=403,
            code="not_group_member",
            message=f"You are no longer a member of the group(s): {', '.join(not_member)}.",
            record_failed_receipt=False,
        )

    if kb_item_checks:
        if ai_client is None:
            raise ProposalExecutionError(
                status_code=503,
                code="transient_upstream_unavailable",
                message="Assistant service temporarily unavailable; please retry.",
                record_failed_receipt=False,
            )
        items_by_group: dict[str, set[int]] = {}
        for gid in dict.fromkeys(g for g, _ in kb_item_checks):
            found: set[int] = set()
            cursor: Optional[int] = None
            for _ in range(10):
                try:
                    res = await ai_client.list_group_knowledge(
                        group_id=gid, actor_id=caller.id, limit=200, cursor=cursor
                    )
                except AIEngineUnavailableError:
                    raise ProposalExecutionError(
                        status_code=503,
                        code="transient_upstream_unavailable",
                        message="Assistant service temporarily unavailable; please retry.",
                        record_failed_receipt=False,
                    ) from None
                if res.status_code == 404:
                    break
                if res.status_code != 200:
                    raise ProposalExecutionError(
                        status_code=503,
                        code="transient_upstream_unavailable",
                        message="Assistant service temporarily unavailable; please retry.",
                        record_failed_receipt=False,
                    )
                payload = json.loads(res.body.decode("utf-8"))
                for it in payload.get("items") or []:
                    if isinstance(it, dict) and isinstance(it.get("id"), int):
                        found.add(int(it["id"]))
                nxt = payload.get("next_cursor")
                if not isinstance(nxt, int):
                    break
                cursor = nxt
            items_by_group[gid] = found
        for gid, item_id in kb_item_checks:
            if item_id not in items_by_group.get(gid, set()):
                raise ProposalExecutionError(
                    status_code=422,
                    code="knowledge_not_found",
                    message=f"Active knowledge item {item_id} was not found in group {gid}.",
                    record_failed_receipt=True,
                )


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
    requested_by_user_id: Optional[str] = None,
    engine_client: Optional[MessagingEngineClient] = None,
    ai_client: Optional[AIEngineClient] = None,
    overrides: Optional[ProposalDecisionOverrides] = None,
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
    if is_external_execution_bundle(actions):
        raise ValueError(
            "External execution bundles must run via execute_external_proposal, not execute_approved_proposal"
        )
    is_schedule_creation_bundle = all(
        a.type in SCHEDULE_CREATION_ACTION_TYPES for a in actions
    )
    is_schedule_management_bundle = all(
        a.type in SCHEDULE_MANAGEMENT_ACTION_TYPES for a in actions
    )
    if (is_schedule_creation_bundle or is_schedule_management_bundle) and (
        not settings.AI_SCHEDULER_SLICE1_ENABLED
    ):
        raise ProposalExecutionError(
            status_code=409,
            code="feature_disabled",
            message="Scheduled actions are not enabled.",
            record_failed_receipt=False,
        )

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

    resolved_ov = _resolve_and_validate_decision_overrides(
        actions=actions,
        variant=variant,
        overrides=overrides,
    )

    launch_notice_action: Optional[CreateActivityBundleAction | PublishActivityAction] = None
    for act_cand in actions:
        if (
            isinstance(act_cand, (CreateActivityBundleAction, PublishActivityAction))
            and act_cand.post_publish_notice is not None
        ):
            launch_notice_action = act_cand
            break

    will_run_launch_notice = False
    effective_launch_notice_cids: list[str] = []
    effective_launch_notice_save_kb = False
    if launch_notice_action is not None and (
        (isinstance(launch_notice_action, CreateActivityBundleAction) and variant == "publish")
        or isinstance(launch_notice_action, PublishActivityAction)
    ):
        assert launch_notice_action.post_publish_notice is not None
        notice_spec = launch_notice_action.post_publish_notice
        will_run_launch_notice = (
            True if resolved_ov.send_notice is None else resolved_ov.send_notice
        )
        if will_run_launch_notice:
            effective_launch_notice_cids = (
                list(resolved_ov.selected_notice_cids)
                if resolved_ov.selected_notice_cids is not None
                else list(notice_spec.conversation_ids)
            )
            effective_launch_notice_save_kb = (
                notice_spec.save_as_knowledge
                if resolved_ov.save_as_knowledge is None
                else resolved_ov.save_as_knowledge
            )

    # Step 1.5 (Schedule Creation Bundle): live Messaging/AI pre-flight OUTSIDE any DB TX!
    if is_schedule_creation_bundle:
        sched_items_pre = [a for a in actions if isinstance(a, ScheduleActionAction)]
        try:
            await _run_schedule_creation_preflight_outside_tx(
                session_maker=session_maker,
                engine_client=engine_client,
                ai_client=ai_client,
                caller=caller,
                org_id=org_id,
                actions=sched_items_pre,
            )
        except ProposalExecutionError as pre_exc:
            if pre_exc.record_failed_receipt and pre_exc.receipt is None:
                pre_exc.receipt = await _record_failed_receipt(
                    session_maker,
                    proposal_id=proposal_id,
                    revision=revision,
                    user_id=caller.id,
                    org_id=org_id,
                    variant=variant,
                    content_hash=recomputed_hash,
                    idempotency_key=idempotency_key,
                    error_code=pre_exc.code,
                    error_message=pre_exc.message,
                )
            raise pre_exc

    async def _run_in_tx(session: AsyncSession) -> ProposalExecutionOutcome:
            db_now: datetime = (
                await session.execute(sa.select(sa.func.statement_timestamp()))
            ).scalar_one()

            # 1. C6 permission & governance check BEFORE touching business tables or claiming receipt.
            if not await PermissionService.can(session, caller, POWER_PERSONAL_ASSISTANT_USE):
                raise ProposalExecutionError(
                    status_code=403,
                    code="permission_denied",
                    message="Organizer access is no longer active.",
                    record_failed_receipt=False,
                )

            for action_item in actions:
                missing_auth = await check_action_authorization(
                    session, caller, org_id, action_item
                )
                if missing_auth is not None:
                    raise ProposalExecutionError(
                        status_code=403,
                        code="permission_denied",
                        message=f"Missing required organizer permission: {missing_auth}.",
                        record_failed_receipt=False,
                    )
            if is_create_bundle and variant == "publish":
                if not await PermissionService.can(
                    session, caller, POWER_ACTIVITY_PUBLISH, org_id=org_id
                ):
                    raise ProposalExecutionError(
                        status_code=403,
                        code="permission_denied",
                        message=f"Missing required organizer permission: {POWER_ACTIVITY_PUBLISH}.",
                        record_failed_receipt=False,
                    )
            if will_run_launch_notice:
                if not await PermissionService.can(
                    session, caller, POWER_GROUP_NOTICE_SEND, org_id=org_id
                ):
                    raise ProposalExecutionError(
                        status_code=403,
                        code="permission_denied",
                        message=f"Missing required organizer permission: {POWER_GROUP_NOTICE_SEND}.",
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

            # Pre-validate & snapshot active same-org target groups for Phase 2 launch notice
            # BEFORE claiming receipt or mutating business tables.
            launch_notice_group_snaps: list[PostCommitNoticeGroupSnap] = []
            if will_run_launch_notice and effective_launch_notice_cids:
                cid_uuids = [uuid.UUID(c) for c in effective_launch_notice_cids]
                g_rows = list(
                    (
                        await session.exec(
                            select(MessagingGroup).where(
                                MessagingGroup.conversation_id.in_(cid_uuids),
                                MessagingGroup.status == "active",
                            )
                        )
                    ).all()
                )
                g_by_cid: dict[str, MessagingGroup] = {}
                for g_row in g_rows:
                    if g_row.org_id != org_id:
                        raise ProposalExecutionError(
                            status_code=403,
                            code="permission_denied",
                            message="Referenced notice group does not belong to this organization.",
                            record_failed_receipt=False,
                        )
                    assert g_row.conversation_id is not None
                    g_by_cid[str(g_row.conversation_id)] = g_row
                missing_cids = [
                    c for c in effective_launch_notice_cids if c not in g_by_cid
                ]
                if missing_cids:
                    raise ProposalExecutionError(
                        status_code=422,
                        code="group_not_found",
                        message=f"Active organization group(s) not found: {', '.join(missing_cids)}.",
                        record_failed_receipt=True,
                    )
                for cid in effective_launch_notice_cids:
                    g_row = g_by_cid[cid]
                    launch_notice_group_snaps.append(
                        PostCommitNoticeGroupSnap(
                            group_id=str(g_row.id),
                            conversation_id=cid,
                            name=g_row.name,
                            assistant_enabled=bool(g_row.assistant_enabled),
                        )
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
                        if not decision_overrides_match(
                            existing.execution_result, resolved_ov.applied_overrides
                        ):
                            raise ProposalExecutionError(
                                status_code=409,
                                code="proposal_already_decided",
                                message="Proposal revision was already decided with different overrides.",
                                record_failed_receipt=False,
                                receipt=existing,
                            )
                        res_out = ProposalExecutionResultOut.model_validate(existing.execution_result)
                        return ProposalExecutionOutcome(
                            receipt=existing,
                            execution_result=res_out,
                            idempotent_replay=True,
                            post_commit_effects=[],
                        )
                    if existing.execution_status == "failed":
                        err_code = existing.error_code or "validation_failed"
                        status_code = proposal_error_status_code(err_code)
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

            # --------------------------------------------------------------
            # V3 Slice 1 Branch A: Atomic Schedule Creation Bundle TX
            # --------------------------------------------------------------
            if is_schedule_creation_bundle:
                from app.services.scheduled_action_service import (
                    ACTIVE_SCHEDULE_CAP,
                    ACTIVE_SCHEDULE_STATUSES,
                    RELATIVE_RESOLVE_TOLERANCE_SECONDS,
                    _append_lifecycle_events,
                    extract_linked_ids,
                    lock_activities_asc,
                    resolve_relative_anchor_timestamp,
                    validate_schedule_time_window,
                )

                await session.execute(
                    sa.text("SELECT pg_advisory_xact_lock(hashtext(:cap_key))"),
                    {"cap_key": f"sched:{org_id}:{caller.id}"},
                )

                sched_items = [a for a in actions if isinstance(a, ScheduleActionAction)]
                ref_aids: set[int] = set()
                for s_item in sched_items:
                    if isinstance(s_item.trigger, RelativeToEventTrigger):
                        ref_aids.add(s_item.trigger.activity_id)
                    if isinstance(s_item.action, SchedulablePostGroupNoticeAction):
                        if s_item.action.linked_activity_id is not None:
                            ref_aids.add(s_item.action.linked_activity_id)
                    else:
                        i_aid = getattr(s_item.action, "activity_id", None)
                        if isinstance(i_aid, int):
                            ref_aids.add(i_aid)

                locked_acts = await lock_activities_asc(
                    session, sorted(ref_aids), org_id=org_id
                )
                sessions_by_act: dict[int, list[ActivitySession]] = {}
                act_versions_live: dict[int, str] = {}
                facts_versions_live: dict[int, str] = {}
                for aid in sorted(ref_aids):
                    act = locked_acts.get(aid)
                    if act is None:
                        other_org_id = (
                            await session.exec(
                                select(Activity.org_id).where(Activity.id == aid)
                            )
                        ).first()
                        if other_org_id is not None:
                            raise ProposalExecutionError(
                                status_code=403,
                                code="permission_denied",
                                message="Activity does not belong to this organization.",
                                record_failed_receipt=False,
                            )
                        raise ProposalExecutionError(
                            status_code=422,
                            code="activity_not_found",
                            message=f"Activity {aid} not found.",
                            record_failed_receipt=True,
                        )
                    if act.registration_mode == "TEAM":
                        raise ProposalExecutionError(
                            status_code=422,
                            code="team_mode_unsupported",
                            message="Scheduled actions are not supported for TEAM registration activities.",
                            record_failed_receipt=True,
                        )
                    if act.status in (ActivityStatus.CANCELLED, ActivityStatus.ARCHIVED):
                        raise ProposalExecutionError(
                            status_code=409,
                            code="activity_cancelled",
                            message=f"Activity '{act.title}' is {act.status.value} and cannot be scheduled.",
                            record_failed_receipt=True,
                        )
                    s_rows = await get_eligible_sessions(
                        session, aid, include_cancelled=True
                    )
                    sessions_by_act[aid] = s_rows
                    act_versions_live[aid] = compute_activity_version(act, s_rows)
                    facts_versions_live[aid] = compute_activity_facts_version(act, s_rows)

                existing_active = int(
                    (
                        await session.exec(
                            select(func.count(ScheduledAction.id)).where(
                                ScheduledAction.owner_user_id == caller.id,
                                ScheduledAction.org_id == org_id,
                                ScheduledAction.status.in_(ACTIVE_SCHEDULE_STATUSES),
                            )
                        )
                    ).one()
                )
                if existing_active + len(sched_items) > ACTIVE_SCHEDULE_CAP:
                    raise ProposalExecutionError(
                        status_code=409,
                        code="schedule_limit_reached",
                        message=(
                            f"Active scheduled action limit ({ACTIVE_SCHEDULE_CAP}) reached for this organization."
                        ),
                        record_failed_receipt=True,
                    )

                batch_id = uuid.uuid4()
                created_by_ref: dict[str, ScheduledAction] = {}
                created_rows: list[ScheduledAction] = []

                for step_idx, s_item in enumerate(sched_items):
                    raw_step = raw_actions[step_idx]
                    raw_inner = json.loads(json.dumps(raw_step["action"]))
                    payload_hash = compute_scheduled_payload_hash(raw_inner)
                    inner_act = s_item.action
                    trig = s_item.trigger

                    exp_act_ver: Optional[str] = None
                    exp_facts_ver: Optional[str] = None
                    if inner_act.type in VERSIONED_SCHEDULE_ACTION_TYPES:
                        aid_v = int(getattr(inner_act, "activity_id"))
                        exp_act_ver = str(getattr(inner_act, "expected_version"))
                        if act_versions_live.get(aid_v) != exp_act_ver:
                            raise ProposalExecutionError(
                                status_code=409,
                                code="stale_activity",
                                message=f"Activity '{locked_acts[aid_v].title}' was modified after this proposal was drafted.",
                                record_failed_receipt=True,
                            )
                    elif isinstance(inner_act, SchedulablePostGroupNoticeAction):
                        if inner_act.include_parent_created_group and not settings.MESSAGING_ENABLED:
                            raise ProposalExecutionError(
                                status_code=422,
                                code="messaging_disabled",
                                message="Messaging must be enabled to target a parent-created activity group.",
                                record_failed_receipt=True,
                            )
                        if inner_act.linked_activity_id is not None:
                            exp_facts_ver = inner_act.expected_facts_version
                            if facts_versions_live.get(inner_act.linked_activity_id) != exp_facts_ver:
                                raise ProposalExecutionError(
                                    status_code=409,
                                    code="stale_activity",
                                    message=f"Activity '{locked_acts[inner_act.linked_activity_id].title}' facts changed after drafting.",
                                    record_failed_receipt=True,
                                )

                    linked_aid, linked_sid = await extract_linked_ids(
                        session, trigger=trig, action=inner_act
                    )

                    run_at_val: Optional[datetime] = None
                    rel_anchor: Optional[str] = None
                    rel_offset: Optional[int] = None
                    dep_id: Optional[uuid.UUID] = None
                    delay_mins = 0
                    depth_val = 0
                    init_status = "pending"

                    if isinstance(trig, AtTimeTrigger):
                        b_err = validate_schedule_time_window(trig.run_at, db_now)
                        if b_err is not None:
                            raise ProposalExecutionError(
                                status_code=409 if b_err[0] == "schedule_time_passed" else 422,
                                code=b_err[0],
                                message=b_err[1],
                                record_failed_receipt=True,
                            )
                        run_at_val = trig.run_at
                    elif isinstance(trig, RelativeToEventTrigger):
                        act_t = locked_acts[trig.activity_id]
                        s_map = {
                            int(s.id): s
                            for s in sessions_by_act.get(trig.activity_id, [])
                            if s.id is not None
                        }
                        a_ts = resolve_relative_anchor_timestamp(
                            act_t,
                            s_map,
                            anchor=trig.anchor,
                            session_id=trig.session_id,
                        )
                        if a_ts is None:
                            raise ProposalExecutionError(
                                status_code=422,
                                code="anchor_timestamp_unset",
                                message=f"Anchor '{trig.anchor}' is not set or session was not found.",
                                record_failed_receipt=True,
                            )
                        cand_run = a_ts + timedelta(minutes=trig.offset_minutes)
                        b_err = validate_schedule_time_window(cand_run, db_now)
                        if b_err is not None:
                            raise ProposalExecutionError(
                                status_code=409 if b_err[0] == "schedule_time_passed" else 422,
                                code=b_err[0],
                                message=b_err[1],
                                record_failed_receipt=True,
                            )
                        if (
                            abs((cand_run - trig.expected_resolved_run_at).total_seconds())
                            > RELATIVE_RESOLVE_TOLERANCE_SECONDS
                        ):
                            raise ProposalExecutionError(
                                status_code=409,
                                code="stale_schedule_time",
                                message="Activity schedule shifted before approval; please re-confirm.",
                                record_failed_receipt=True,
                            )
                        run_at_val = cand_run
                        rel_anchor = trig.anchor
                        rel_offset = trig.offset_minutes
                    else:
                        assert isinstance(trig, AfterScheduleTrigger)
                        parent_row = created_by_ref.get(trig.depends_on_ref)
                        if parent_row is None:
                            raise ProposalExecutionError(
                                status_code=422,
                                code="invalid_depends_on_ref",
                                message=f"Parent step '{trig.depends_on_ref}' not found.",
                                record_failed_receipt=True,
                            )
                        dep_id = parent_row.id
                        delay_mins = trig.delay_minutes
                        depth_val = 1
                        init_status = "waiting_parent"
                        run_at_val = None

                    sched_row = ScheduledAction(
                        id=uuid.uuid4(),
                        org_id=org_id,
                        owner_user_id=caller.id,
                        requested_by_user_id=requested_by_user_id,
                        source_proposal_id=proposal_id,
                        source_revision=revision,
                        approval_receipt_id=claimed_id,
                        batch_id=batch_id,
                        step_index=step_idx,
                        edit_rev=1,
                        action_type=inner_act.type,
                        action_payload=raw_inner,
                        payload_sha256=payload_hash,
                        title=s_item.title,
                        trigger_type=trig.type,
                        run_at=run_at_val,
                        next_attempt_at=None,
                        display_timezone=settings.AI_DEFAULT_TIMEZONE,
                        linked_activity_id=linked_aid,
                        linked_session_id=linked_sid,
                        relative_anchor=rel_anchor,
                        offset_minutes=rel_offset,
                        depends_on_schedule_id=dep_id,
                        delay_minutes=delay_mins,
                        chain_depth=depth_val,
                        expected_activity_version=exp_act_ver,
                        expected_facts_version=exp_facts_ver,
                        stale_policy=s_item.stale_policy or "pause_on_change",
                        status=init_status,
                        pause_reason=None,
                        attempts=0,
                        max_attempts=4,
                        delivery_progress={},
                        created_at=db_now,
                        updated_at=db_now,
                    )
                    session.add(sched_row)
                    await session.flush()

                    lbl = format_campus_local_label(sched_row.run_at, sched_row.display_timezone)
                    _append_lifecycle_events(
                        session,
                        row=sched_row,
                        event_type="created",
                        from_status=None,
                        to_status=init_status,
                        actor_user_id=caller.id,
                        now_utc=db_now,
                        notify_dm=False,
                        headline=f"Scheduled: {sched_row.title}",
                        body=(
                            f"Scheduled '{sched_row.title}' for {lbl}."
                            if lbl
                            else f"Scheduled '{sched_row.title}' (waiting for previous step)."
                        ),
                        severity="info",
                    )
                    if s_item.step_ref is not None:
                        created_by_ref[s_item.step_ref] = sched_row
                    created_rows.append(sched_row)

                n_sched = len(created_rows)
                summary_str = (
                    f"Scheduled '{created_rows[0].title}'."
                    if n_sched == 1
                    else f"Scheduled {n_sched} actions."
                )
                result_out = ProposalExecutionResultOut(
                    summary=summary_str,
                    scheduled_action_ids=[str(r.id) for r in created_rows],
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
                    post_commit_effects=[],
                )

            # --------------------------------------------------------------
            # V3 Slice 1 Branch B: Atomic Schedule Management Bundle TX
            # --------------------------------------------------------------
            if is_schedule_management_bundle:
                from app.services.ai_assistant_service import AssistantProxyHTTPError
                from app.services.scheduled_action_service import (
                    apply_schedule_mutation_in_tx,
                    cancel_scheduled_action_in_tx,
                    lock_activities_asc,
                    lock_scheduled_actions_and_waiting_children,
                )

                mgmt_items = [
                    a
                    for a in actions
                    if isinstance(
                        a,
                        (
                            RescheduleScheduledActionAction,
                            CancelScheduledActionAction,
                            ResumeScheduledActionAction,
                        ),
                    )
                ]
                target_uuids = [uuid.UUID(m.scheduled_action_id) for m in mgmt_items]

                peek_rows = (
                    await session.exec(
                        select(
                            ScheduledAction.id,
                            ScheduledAction.linked_activity_id,
                            ScheduledAction.depends_on_schedule_id,
                        ).where(ScheduledAction.id.in_(target_uuids))
                    )
                ).all()
                mgmt_aids: set[int] = {
                    int(aid) for _, aid, _ in peek_rows if aid is not None
                }
                for m in mgmt_items:
                    if isinstance(
                        m, (RescheduleScheduledActionAction, ResumeScheduledActionAction)
                    ) and isinstance(m.trigger, RelativeToEventTrigger):
                        mgmt_aids.add(m.trigger.activity_id)

                locked_acts = await lock_activities_asc(
                    session, sorted(mgmt_aids), org_id=org_id
                )
                locked_sched_list = await lock_scheduled_actions_and_waiting_children(
                    session, target_uuids
                )
                locked_by_id = {str(r.id): r for r in locked_sched_list}

                cancelled_ids_in_bundle = {
                    m.scheduled_action_id
                    for m in mgmt_items
                    if isinstance(m, CancelScheduledActionAction)
                }
                for m in mgmt_items:
                    if isinstance(
                        m, (RescheduleScheduledActionAction, ResumeScheduledActionAction)
                    ):
                        r_obj = locked_by_id.get(m.scheduled_action_id)
                        if (
                            r_obj is not None
                            and r_obj.depends_on_schedule_id is not None
                            and str(r_obj.depends_on_schedule_id) in cancelled_ids_in_bundle
                        ):
                            raise ProposalExecutionError(
                                status_code=422,
                                code="conflicting_schedule_bundle",
                                message="Cannot cancel parent scheduled action while modifying its child in the same bundle.",
                                record_failed_receipt=True,
                            )

                resched_ids: list[str] = []
                cancelled_ids_out: list[str] = []
                resumed_ids_out: list[str] = []
                mgmt_summaries: list[str] = []

                for m in mgmt_items:
                    r_obj = locked_by_id.get(m.scheduled_action_id)
                    if r_obj is None or r_obj.org_id != org_id or r_obj.owner_user_id != caller.id:
                        raise ProposalExecutionError(
                            status_code=422,
                            code="scheduled_action_not_found",
                            message=f"Scheduled action {m.scheduled_action_id} not found.",
                            record_failed_receipt=True,
                        )
                    try:
                        if isinstance(m, CancelScheduledActionAction):
                            children_for_r = [
                                c
                                for c in locked_sched_list
                                if c.depends_on_schedule_id == r_obj.id
                            ]
                            _, casc_children = await cancel_scheduled_action_in_tx(
                                session,
                                row=r_obj,
                                waiting_children=children_for_r,
                                actor=caller,
                                expected_edit_rev=m.expected_edit_rev,
                                db_now=db_now,
                            )
                            cancelled_ids_out.append(str(r_obj.id))
                            for c_ch in casc_children:
                                cancelled_ids_out.append(str(c_ch.id))
                            mgmt_summaries.append(f"Cancelled '{r_obj.title}'.")
                        elif isinstance(m, RescheduleScheduledActionAction):
                            await apply_schedule_mutation_in_tx(
                                session,
                                row=r_obj,
                                actor=caller,
                                mode="patch",
                                expected_edit_rev=m.expected_edit_rev,
                                trigger=m.trigger,
                                delay_minutes=m.delay_minutes,
                                updated_notice_title=m.updated_notice_title,
                                updated_notice_text=m.updated_notice_text,
                                fields_set=frozenset(m.model_fields_set),
                                locked_activities=locked_acts,
                                db_now=db_now,
                            )
                            resched_ids.append(str(r_obj.id))
                            mgmt_summaries.append(f"Updated '{r_obj.title}'.")
                        else:
                            assert isinstance(m, ResumeScheduledActionAction)
                            await apply_schedule_mutation_in_tx(
                                session,
                                row=r_obj,
                                actor=caller,
                                mode="resume",
                                expected_edit_rev=m.expected_edit_rev,
                                trigger=m.trigger,
                                updated_notice_title=m.updated_notice_title,
                                updated_notice_text=m.updated_notice_text,
                                fields_set=frozenset(m.model_fields_set),
                                locked_activities=locked_acts,
                                db_now=db_now,
                            )
                            resumed_ids_out.append(str(r_obj.id))
                            mgmt_summaries.append(f"Resumed '{r_obj.title}'.")
                    except AssistantProxyHTTPError as exc:
                        raise ProposalExecutionError(
                            status_code=exc.status_code,
                            code=exc.code,
                            message=exc.message,
                            record_failed_receipt=(exc.status_code != 403),
                        ) from None

                result_out = ProposalExecutionResultOut(
                    summary=" ".join(mgmt_summaries) or "Scheduled actions updated.",
                    scheduled_action_ids=resched_ids,
                    cancelled_scheduled_action_ids=cancelled_ids_out,
                    resumed_scheduled_action_ids=resumed_ids_out,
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
                    post_commit_effects=[],
                )

            # 3. Lock referenced activities in canonical root-first order to avoid deadlocks and check versions.
            referenced_act_ids = sorted(
                {
                    int(a.activity_id)
                    for a in actions
                    if hasattr(a, "activity_id") and a.activity_id is not None
                }
            )
            locked_by_id = await lock_cluster_activities_root_first(
                session, referenced_act_ids
            )
            locked_activities: dict[int, Activity] = {}
            pre_bundle_versions: dict[int, str] = {}
            for aid in referenced_act_ids:
                act = locked_by_id.get(aid)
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
            primary_activity_title: Optional[str] = None
            notice_follow_up_kind: Optional[str] = None
            created_role_activity_ids: list[CreatedRoleActivityOut] = []
            created_session_ids: list[int] = []
            created_window_ids: list[int] = []
            assigned_volunteer_student_ids: list[int] = []
            affected_student_ids: list[int] = []
            summary_parts: list[str] = []
            post_commit_effects: list[PostCommitActivityEffect] = []
            post_commit_notice: Optional[PostCommitNoticeEffect] = None

            def _track_affected_student(sid: int) -> None:
                if sid not in affected_student_ids:
                    affected_student_ids.append(sid)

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
                    host_grace = _resolve_team_grace_seconds(
                        action.registration_mode, action.team_grace_seconds
                    )
                    effective_create_group = (
                        action.create_group
                        if resolved_ov.create_group is None
                        else resolved_ov.create_group
                    )
                    effective_publish_children = (
                        action.publish_children
                        if resolved_ov.publish_children is None
                        else resolved_ov.publish_children
                    )

                    new_act = Activity(
                        org_id=org_id,
                        created_by=caller.id,
                        title=action.title,
                        description=action.description,
                        category=action.category,
                        type=action.activity_type,
                        entry_mode=action.entry_mode,
                        registration_mode=action.registration_mode,
                        role_label=action.role_label,
                        team_size_min=action.team_size_min,
                        team_size_max=action.team_size_max,
                        max_teams=action.max_teams,
                        max_waitlisted_teams=action.max_waitlisted_teams,
                        team_grace_seconds=host_grace,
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
                        if action.registration_mode == "TEAM":
                            ActivityService.validate_walk_in_settings(new_act)
                            ActivityService.validate_team_settings(
                                new_act,
                                first_session_start=earliest_start,
                                publishing=False,
                                enabling=True,
                            )
                        else:
                            ActivityService.validate_v2_activity_invariants(
                                new_act,
                                earliest_session_start=earliest_start,
                            )
                    except ValidationError as exc:
                        raise ProposalExecutionError(
                            status_code=422,
                            code=str((exc.details or {}).get("code") or "validation_failed"),
                            message=exc.message,
                            record_failed_receipt=True,
                        ) from None

                    session.add(new_act)
                    await session.flush()
                    assert new_act.id is not None

                    session_id_by_number: dict[int, int] = {}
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
                        session_id_by_number[idx_sess] = act_sess.id
                        await ActivityService._assign_creator_as_volunteer(
                            session=session,
                            activity=new_act,
                            activity_session=act_sess,
                        )

                    await ActivityService._sync_activity_dates(session, new_act.id)
                    await session.flush()

                    # Atomically create linked child role activities in DRAFT inside the same TX
                    created_children: list[Activity] = []
                    for role_spec in action.related_roles:
                        elig_sids: Optional[list[int]] = None
                        if role_spec.eligible_session_numbers is not None:
                            elig_sids = [
                                session_id_by_number[n]
                                for n in role_spec.eligible_session_numbers
                            ]
                        try:
                            child_act = await create_role_in_tx(
                                session,
                                host=new_act,
                                existing_children=created_children,
                                created_by_user_id=caller.id,
                                role_label=role_spec.role_label,
                                title=role_spec.title,
                                description=role_spec.description,
                                entry_mode=role_spec.entry_mode,
                                registration_mode=role_spec.registration_mode,
                                team_size_min=role_spec.team_size_min,
                                team_size_max=role_spec.team_size_max,
                                max_teams=role_spec.max_teams,
                                max_waitlisted_teams=role_spec.max_waitlisted_teams,
                                team_grace_seconds=role_spec.team_grace_seconds,
                                max_participants=role_spec.max_participants,
                                has_waitlist=role_spec.has_waitlist,
                                waitlist_max=role_spec.waitlist_max,
                                requires_approval=role_spec.requires_approval,
                                questionnaire_schema=role_spec.questionnaire_schema,
                                reviewer_emails=role_spec.reviewer_emails,
                                registration_open=role_spec.registration_open,
                                registration_close=role_spec.registration_close,
                                priority_departments=role_spec.priority_departments,
                                priority_academic_levels=role_spec.priority_academic_levels,
                                required_platform_for_competition=role_spec.required_platform_for_competition,
                                eligible_session_ids=elig_sids,
                                host_role_label=action.role_label,
                                now_utc=db_now,
                            )
                        except (ValidationError, ConflictError) as exc:
                            err_code = str(
                                (exc.details or {}).get("code") or "validation_failed"
                            )
                            raise ProposalExecutionError(
                                status_code=409 if isinstance(exc, ConflictError) else 422,
                                code=err_code,
                                message=f"Role '{role_spec.role_label}': {exc.message}",
                                record_failed_receipt=True,
                            ) from None
                        created_children.append(child_act)

                    if variant == "publish":
                        if not action.sessions:
                            raise ProposalExecutionError(
                                status_code=422,
                                code="validation_failed",
                                message="Cannot publish activity without at least one session.",
                                record_failed_receipt=True,
                            )
                        try:
                            if new_act.registration_mode == "TEAM":
                                ActivityService.validate_walk_in_settings(new_act)
                                ActivityService.validate_team_settings(
                                    new_act,
                                    first_session_start=new_act.start_date,
                                    publishing=True,
                                    enabling=True,
                                )
                                ActivityService.validate_priority_settings(
                                    new_act, new_act.start_date
                                )
                            else:
                                ActivityService.validate_v2_activity_invariants(
                                    new_act,
                                    earliest_session_start=new_act.start_date,
                                    validate_questionnaire=False,
                                )
                        except ValidationError as exc:
                            raise ProposalExecutionError(
                                status_code=422,
                                code=str((exc.details or {}).get("code") or "validation_failed"),
                                message=exc.message,
                                record_failed_receipt=True,
                            ) from None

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
                                create_group=effective_create_group,
                                title=new_act.title,
                                description=new_act.description,
                                org_id=new_act.org_id,
                                entry_mode=(
                                    new_act.entry_mode.value
                                    if hasattr(new_act.entry_mode, "value")
                                    else str(new_act.entry_mode)
                                ),
                                registration_mode=new_act.registration_mode,
                                notify_students=True,
                                start_date=new_act.start_date,
                                registration_close=new_act.registration_close,
                                is_priority_activity=new_act.is_priority_activity,
                            )
                        )

                        if effective_publish_children:
                            for child_act in created_children:
                                assert child_act.id is not None
                                ch_sess = await get_eligible_sessions(
                                    session, child_act.id, include_cancelled=False
                                )
                                if not ch_sess:
                                    raise ProposalExecutionError(
                                        status_code=422,
                                        code="validation_failed",
                                        message=f"Cannot publish child role '{child_act.role_label}' without any eligible sessions.",
                                        record_failed_receipt=True,
                                    )
                                ch_earliest = min(
                                    ensure_timezone_aware(s.start_time) for s in ch_sess
                                )
                                child_act.start_date = ch_earliest
                                child_act.end_date = max(
                                    ensure_timezone_aware(s.end_time) for s in ch_sess
                                )
                                try:
                                    if child_act.registration_mode == "TEAM":
                                        ActivityService.validate_walk_in_settings(child_act)
                                        ActivityService.validate_team_settings(
                                            child_act,
                                            first_session_start=ch_earliest,
                                            publishing=True,
                                            enabling=True,
                                        )
                                        ActivityService.validate_priority_settings(
                                            child_act, ch_earliest
                                        )
                                    else:
                                        ActivityService.validate_v2_activity_invariants(
                                            child_act,
                                            earliest_session_start=ch_earliest,
                                            validate_questionnaire=False,
                                        )
                                except ValidationError as exc:
                                    raise ProposalExecutionError(
                                        status_code=422,
                                        code=str(
                                            (exc.details or {}).get("code")
                                            or "validation_failed"
                                        ),
                                        message=f"Role '{child_act.role_label}': {exc.message}",
                                        record_failed_receipt=True,
                                    ) from None
                                child_act.status = ActivityStatus.PUBLISHED
                                child_act.published_at = db_now
                                child_act.updated_at = db_now
                                session.add(child_act)
                                post_commit_effects.append(
                                    PostCommitActivityEffect(
                                        activity_id=child_act.id,
                                        kind="published",
                                        reason="activity_published",
                                        create_group=False,
                                        title=child_act.title,
                                        description=child_act.description,
                                        org_id=child_act.org_id,
                                        entry_mode=(
                                            child_act.entry_mode.value
                                            if hasattr(child_act.entry_mode, "value")
                                            else str(child_act.entry_mode)
                                        ),
                                        registration_mode=child_act.registration_mode,
                                        notify_students=False,
                                        start_date=child_act.start_date,
                                        registration_close=child_act.registration_close,
                                        is_priority_activity=child_act.is_priority_activity,
                                    )
                                )
                            await session.flush()

                        if will_run_launch_notice and action.post_publish_notice is not None:
                            post_commit_notice = PostCommitNoticeEffect(
                                proposal_id=proposal_id,
                                revision=revision,
                                org_id=org_id,
                                org_name=org.name,
                                activity_id=new_act.id,
                                activity_title=new_act.title,
                                title=action.post_publish_notice.title,
                                text=action.post_publish_notice.text,
                                save_as_knowledge=effective_launch_notice_save_kb,
                                knowledge_topic=action.post_publish_notice.knowledge_topic,
                                knowledge_statement=action.post_publish_notice.knowledge_statement,
                                include_created_group=(
                                    action.post_publish_notice.include_created_group
                                    and effective_create_group
                                ),
                                target_groups=tuple(launch_notice_group_snaps),
                            )
                        verb = "Created and published"
                    else:
                        verb = "Saved draft"

                    for child_act in created_children:
                        assert child_act.id is not None
                        created_role_activity_ids.append(
                            CreatedRoleActivityOut(
                                activity_id=child_act.id,
                                role_label=child_act.role_label or "Participant",
                                status=child_act.status.value,
                            )
                        )

                    primary_activity_id = new_act.id
                    primary_activity_status = new_act.status.value
                    primary_activity_title = new_act.title
                    sess_label = (
                        f"{len(created_session_ids)} session"
                        if len(created_session_ids) == 1
                        else f"{len(created_session_ids)} sessions"
                    )
                    if created_children:
                        role_word = "role" if len(created_children) == 1 else "roles"
                        summary_parts.append(
                            f"{verb} {new_act.title} ({sess_label}, +{len(created_children)} {role_word})."
                        )
                    else:
                        summary_parts.append(f"{verb} {new_act.title} ({sess_label}).")

                elif isinstance(
                    action,
                    (
                        UpdateActivityAction,
                        PublishActivityAction,
                        AddSessionAction,
                        UpdateSessionAction,
                        DeleteSessionAction,
                        CreateAttendanceWindowAction,
                        ExtendAttendanceWindowAction,
                        ActivateAttendanceWindowAction,
                        DeactivateAttendanceWindowAction,
                        AssignSessionVolunteersAction,
                        RemoveSessionVolunteerAction,
                    ),
                ):
                    step_res, step_effects = await execute_single_core_db_action_in_tx(
                        session,
                        caller=caller,
                        org_id=org_id,
                        action=action,
                        locked_activities=locked_activities,
                        db_now=db_now,
                        create_group_override=(
                            resolved_ov.create_group
                            if isinstance(action, PublishActivityAction)
                            else None
                        ),
                        publish_children_override=(
                            resolved_ov.publish_children
                            if isinstance(action, PublishActivityAction)
                            else None
                        ),
                    )
                    if primary_activity_id is None:
                        primary_activity_id = step_res.activity_id
                    if step_res.activity_status is not None:
                        primary_activity_status = step_res.activity_status
                    created_session_ids.extend(step_res.created_session_ids)
                    created_window_ids.extend(step_res.created_window_ids)
                    for vsid in step_res.assigned_volunteer_student_ids:
                        if vsid not in assigned_volunteer_student_ids:
                            assigned_volunteer_student_ids.append(vsid)
                    post_commit_effects.extend(step_effects)
                    summary_parts.append(step_res.summary)
                    if (
                        isinstance(action, PublishActivityAction)
                        and will_run_launch_notice
                        and action.post_publish_notice is not None
                    ):
                        pub_act_obj = locked_activities[action.activity_id]
                        eff_cg = (
                            action.create_group
                            if resolved_ov.create_group is None
                            else resolved_ov.create_group
                        )
                        post_commit_notice = PostCommitNoticeEffect(
                            proposal_id=proposal_id,
                            revision=revision,
                            org_id=org_id,
                            org_name=org.name,
                            activity_id=pub_act_obj.id,
                            activity_title=pub_act_obj.title,
                            title=action.post_publish_notice.title,
                            text=action.post_publish_notice.text,
                            save_as_knowledge=effective_launch_notice_save_kb,
                            knowledge_topic=action.post_publish_notice.knowledge_topic,
                            knowledge_statement=action.post_publish_notice.knowledge_statement,
                            include_created_group=(
                                action.post_publish_notice.include_created_group
                                and eff_cg
                            ),
                            target_groups=tuple(launch_notice_group_snaps),
                        )

                # ----------------------------------------------------------
                # V3-M2 Pillar 3: Atomic Core-DB Org Delegation Actions
                # ----------------------------------------------------------

                elif isinstance(action, AddOrgMemberAction):
                    if action.expires_at is not None:
                        exp_norm = _normalize_utc(action.expires_at)
                        assert exp_norm is not None
                        if exp_norm <= db_now + timedelta(seconds=_EXPIRES_AT_MIN_LEAD_SECONDS):
                            raise ProposalExecutionError(
                                status_code=422,
                                code="expires_at_too_soon",
                                message="Expiration time must be at least 60 seconds in the future.",
                                record_failed_receipt=True,
                            )
                    try:
                        _, student_row, _ = await org_member_service._add_org_member_tx(
                            session,
                            org_id,
                            caller,
                            student_id=action.student_id,
                            display_title=action.display_title,
                            preset_id=action.preset_id,
                            powers=action.powers,
                            expires_at=action.expires_at,
                            now_utc=db_now,
                        )
                    except (ValidationError, NotFoundError) as exc:
                        err_code = str((exc.details or {}).get("code") or "validation_failed")
                        raise ProposalExecutionError(
                            status_code=422,
                            code=err_code,
                            message=exc.message,
                            record_failed_receipt=True,
                        ) from None
                    except ConflictError as exc:
                        err_code = str((exc.details or {}).get("code") or "conflict")
                        raise ProposalExecutionError(
                            status_code=409,
                            code=err_code,
                            message=exc.message,
                            record_failed_receipt=True,
                        ) from None
                    _track_affected_student(action.student_id)
                    stu_name = student_row.user.name if student_row.user else f"Student #{action.student_id}"
                    summary_parts.append(f"Added {stu_name} as organization member.")

                elif isinstance(action, UpdateOrgMemberPowersAction):
                    if action.expires_at is not None:
                        exp_norm = _normalize_utc(action.expires_at)
                        assert exp_norm is not None
                        if exp_norm <= db_now + timedelta(seconds=_EXPIRES_AT_MIN_LEAD_SECONDS):
                            raise ProposalExecutionError(
                                status_code=422,
                                code="expires_at_too_soon",
                                message="Expiration time must be at least 60 seconds in the future.",
                                record_failed_receipt=True,
                            )
                    try:
                        await org_member_service._update_org_member_powers_tx(
                            session,
                            org_id,
                            action.student_id,
                            caller,
                            mode=action.mode,
                            preset_id=action.preset_id,
                            powers=action.powers,
                            expires_at=action.expires_at,
                            now_utc=db_now,
                        )
                    except (ValidationError, NotFoundError) as exc:
                        err_code = str((exc.details or {}).get("code") or "validation_failed")
                        raise ProposalExecutionError(
                            status_code=422,
                            code=err_code,
                            message=exc.message,
                            record_failed_receipt=True,
                        ) from None
                    _track_affected_student(action.student_id)
                    verb = (
                        "Added powers for"
                        if action.mode == "add"
                        else "Revoked powers for"
                        if action.mode == "revoke"
                        else "Updated powers for"
                    )
                    summary_parts.append(f"{verb} member #{action.student_id}.")

                elif isinstance(action, UpdateOrgMemberTitleAction):
                    try:
                        await org_member_service._update_org_member_title_tx(
                            session,
                            org_id,
                            action.student_id,
                            action.display_title,
                        )
                    except (ValidationError, NotFoundError) as exc:
                        err_code = str((exc.details or {}).get("code") or "validation_failed")
                        raise ProposalExecutionError(
                            status_code=422,
                            code=err_code,
                            message=exc.message,
                            record_failed_receipt=True,
                        ) from None
                    _track_affected_student(action.student_id)
                    summary_parts.append(
                        f"Updated title for member #{action.student_id}"
                        + (f" to '{action.display_title}'." if action.display_title else " (cleared).")
                    )

                elif isinstance(action, RemoveOrgMemberAction):
                    try:
                        await org_member_service._remove_org_member_tx(
                            session,
                            org_id,
                            action.student_id,
                            caller,
                            now_utc=db_now,
                        )
                    except (ValidationError, NotFoundError) as exc:
                        err_code = str((exc.details or {}).get("code") or "validation_failed")
                        raise ProposalExecutionError(
                            status_code=422,
                            code=err_code,
                            message=exc.message,
                            record_failed_receipt=True,
                        ) from None
                    except ConflictError as exc:
                        err_code = str((exc.details or {}).get("code") or "acting_president_active")
                        raise ProposalExecutionError(
                            status_code=409,
                            code=err_code,
                            message=exc.message,
                            record_failed_receipt=True,
                        ) from None
                    _track_affected_student(action.student_id)
                    summary_parts.append(f"Removed member #{action.student_id} from organization.")

                elif isinstance(action, AssignActingPresidentAction):
                    try:
                        await org_member_service._assign_acting_president_tx(
                            session,
                            org_id,
                            caller,
                            action.student_id,
                            now_utc=db_now,
                        )
                    except (ValidationError, NotFoundError) as exc:
                        err_code = str((exc.details or {}).get("code") or "validation_failed")
                        raise ProposalExecutionError(
                            status_code=422,
                            code=err_code,
                            message=exc.message,
                            record_failed_receipt=True,
                        ) from None
                    _track_affected_student(action.student_id)
                    summary_parts.append(
                        f"Appointed student #{action.student_id} as Acting President."
                    )

                elif isinstance(action, RevokeActingPresidentAction):
                    try:
                        await org_member_service._revoke_acting_president_tx(
                            session,
                            org_id,
                            action.student_id,
                            now_utc=db_now,
                        )
                    except (ValidationError, NotFoundError) as exc:
                        err_code = str((exc.details or {}).get("code") or "validation_failed")
                        raise ProposalExecutionError(
                            status_code=422,
                            code=err_code,
                            message=exc.message,
                            record_failed_receipt=True,
                        ) from None
                    _track_affected_student(action.student_id)
                    summary_parts.append(
                        f"Revoked Acting President status for student #{action.student_id}."
                    )

            # Determine follow_up_suggestions (pure DB check, ZERO HTTP inside DB TX!)
            for act_item in actions:
                if isinstance(act_item, CreateActivityBundleAction) and variant == "publish":
                    notice_follow_up_kind = "published"
                    primary_activity_title = primary_activity_title or act_item.title
                elif isinstance(act_item, PublishActivityAction):
                    notice_follow_up_kind = "published"
                    if act_item.activity_id in locked_activities:
                        primary_activity_title = locked_activities[act_item.activity_id].title
                elif isinstance(act_item, (UpdateActivityAction, UpdateSessionAction)):
                    notice_follow_up_kind = notice_follow_up_kind or "updated"
                    if act_item.activity_id in locked_activities and primary_activity_title is None:
                        primary_activity_title = locked_activities[act_item.activity_id].title
                elif isinstance(act_item, CreateAttendanceWindowAction):
                    notice_follow_up_kind = notice_follow_up_kind or "attendance"
                    if act_item.activity_id in locked_activities and primary_activity_title is None:
                        primary_activity_title = locked_activities[act_item.activity_id].title

            follow_up_suggestions: list[str] = []
            if notice_follow_up_kind is not None:
                if await PermissionService.can(
                    session, caller, POWER_GROUP_NOTICE_SEND, org_id=org_id
                ):
                    has_active_group = (
                        await session.exec(
                            select(MessagingGroup.id)
                            .where(
                                MessagingGroup.org_id == org_id,
                                MessagingGroup.status == "active",
                                MessagingGroup.conversation_id.is_not(None),
                            )
                            .limit(1)
                        )
                    ).first() is not None
                    will_create_group = settings.MESSAGING_ENABLED and any(
                        eff.kind == "published" and eff.create_group
                        for eff in post_commit_effects
                    )
                    if has_active_group or will_create_group:
                        title_label = (primary_activity_title or "this activity").strip()
                        if post_commit_notice is None:
                            if notice_follow_up_kind == "attendance":
                                raw_sug = f"Notify org groups that attendance is open for {title_label}"
                            elif notice_follow_up_kind == "updated":
                                raw_sug = f"Notify org groups about updates to {title_label}"
                            else:
                                raw_sug = f"Notify org groups about {title_label}"
                            follow_up_suggestions.append(raw_sug[:80])
                        if (
                            settings.AI_SCHEDULER_SLICE1_ENABLED
                            and notice_follow_up_kind == "published"
                            and len(follow_up_suggestions) < 3
                        ):
                            rem_sug = f"Schedule a 24h reminder for {title_label}"
                            follow_up_suggestions.append(rem_sug[:80])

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
                            registration_mode=final_act.registration_mode,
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
                created_role_activity_ids=created_role_activity_ids,
                created_session_ids=created_session_ids,
                created_window_ids=created_window_ids,
                assigned_volunteer_student_ids=assigned_volunteer_student_ids,
                group_conversation_id=None,
                affected_student_ids=affected_student_ids,
                follow_up_suggestions=follow_up_suggestions,
                applied_overrides=resolved_ov.applied_overrides,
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
                post_commit_notice=post_commit_notice,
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


# ------------------------------------------------------------------
# Two-Phase External Action Executor (V3-M2: Zero DB TX Across HTTP)
# ------------------------------------------------------------------


def _build_member_request_p2_title_and_summary(
    *,
    requester_name: str,
    inner_action: V2Action,
    hydrated: HydratedEntitiesOut,
) -> tuple[str, str]:
    """Build concise, bounded title (<=120) and summary (<=240) for President's inbound card."""
    req = (requester_name or "Member").strip()
    if isinstance(inner_action, PublishActivityAction):
        act_title = next(
            (a.title for a in hydrated.activities if a.id == inner_action.activity_id),
            f"Activity #{inner_action.activity_id}",
        )
        title = f"Publish request: {act_title}"[:120]
        summary = f"{req} requested publishing '{act_title}'."[:240]
        return title, summary
    if isinstance(inner_action, UpdateOrgMemberPowersAction):
        if inner_action.preset_id:
            preset_lbl = next(
                (p.label for p in hydrated.presets if p.id == inner_action.preset_id),
                inner_action.preset_id,
            )
            title = f"Permission request: {preset_lbl} for {req}"[:120]
            summary = f"{req} requested the {preset_lbl} permission preset."[:240]
        else:
            p_str = ", ".join(inner_action.powers or [])
            title = f"Permission request from {req}"[:120]
            summary = f"{req} requested additional permissions: {p_str}."[:240]
        return title, summary
    if isinstance(inner_action, AddOrgGroupLeaderAction):
        grp_names = [
            g.name
            for g in hydrated.groups
            if g.conversation_id in set(inner_action.conversation_ids)
        ]
        grp_str = ", ".join(grp_names) if grp_names else f"{len(inner_action.conversation_ids)} group(s)"
        title = f"Group leader request from {req}"[:120]
        summary = f"{req} requested group leader access for {grp_str}."[:240]
        return title, summary
    if isinstance(inner_action, PostGroupNoticeAction):
        notice_label = inner_action.title or "Organization Notice"
        grp_count = len(inner_action.conversation_ids)
        title = f"Notice request: {notice_label}"[:120]
        summary = f"{req} requested posting '{notice_label}' to {grp_count} group(s)."[:240]
        return title, summary
    if isinstance(inner_action, ScheduleActionAction):
        sched_label = inner_action.title
        title = f"Scheduled request: {sched_label}"[:120]
        summary = f"{req} requested scheduling '{sched_label}'."[:240]
        return title, summary
    return f"Approval request from {req}"[:120], f"{req} submitted an approval request."[:240]


def _replay_existing_receipt_or_raise(
    *,
    existing: AIApprovalReceipt,
    variant: ProposalVariant,
    overrides: Optional[ProposalDecisionOverrides] = None,
) -> ProposalExecutionOutcome:
    if existing.decision == "approve" and existing.variant == variant:
        if existing.execution_status == "succeeded" and existing.execution_result:
            if not decision_overrides_match(existing.execution_result, overrides):
                raise ProposalExecutionError(
                    status_code=409,
                    code="proposal_already_decided",
                    message="Proposal revision was already decided with different overrides.",
                    record_failed_receipt=False,
                    receipt=existing,
                )
            res_out = ProposalExecutionResultOut.model_validate(existing.execution_result)
            return ProposalExecutionOutcome(
                receipt=existing,
                execution_result=res_out,
                idempotent_replay=True,
                post_commit_effects=[],
            )
        if existing.execution_status == "failed":
            err_code = existing.error_code or "validation_failed"
            status_code = proposal_error_status_code(err_code)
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


async def deliver_post_publish_notice_outside_tx(
    *,
    caller: User,
    notice: PostCommitNoticeEffect,
    created_group: Optional[Any],
    engine_client: Optional[MessagingEngineClient],
    ai_client: Optional[AIEngineClient],
) -> tuple[list[GroupDeliveryItemOut], list[GroupDeliveryErrorOut], list[int], str]:
    """Phase 2 post-commit Official Notice delivery (ZERO DB TX held open).

    Enforces live Messaging `manager` eligibility on every pre-existing group (never bypassing
    Messaging auth), optionally includes the newly created activity group, uses deterministic
    `client_key=launch-notice-{proposal_id}-r{revision}-{cid}` for retry safety, and returns
    honest `(delivered_groups, failed_groups, knowledge_item_ids, summary_suffix)`.
    """
    existing_snaps = list(notice.target_groups)
    delivered: list[GroupDeliveryItemOut] = []
    failed: list[GroupDeliveryErrorOut] = []
    knowledge_ids: list[int] = []

    if not settings.MESSAGING_ENABLED or engine_client is None:
        for grp in existing_snaps:
            failed.append(
                GroupDeliveryErrorOut(
                    group_id=grp.group_id,
                    conversation_id=grp.conversation_id,
                    name=grp.name,
                    error_code="messaging_unavailable",
                    error=f"Messaging is disabled or unavailable for {grp.name}.",
                )
            )
        if notice.include_created_group:
            failed.append(
                GroupDeliveryErrorOut(
                    group_id="",
                    conversation_id="",
                    name=f"{notice.activity_title} (activity group)",
                    error_code="created_group_unavailable",
                    error="Messaging is disabled or unavailable; activity group was not created for announcement.",
                )
            )
        total = len(failed)
        suffix = (
            f"Launch notice failed for all {total} group(s) (messaging unavailable)."
            if total > 0
            else "Launch notice could not be delivered (messaging unavailable)."
        )
        return delivered, failed, knowledge_ids, suffix

    # Step A: Live Messaging manager check for all pre-existing target groups (NEVER bypass!)
    eligible_targets: list[PostCommitNoticeGroupSnap] = []
    preflight_errors: dict[str, GroupDeliveryErrorOut] = {}
    if existing_snaps:
        member_map = await _fetch_conversation_members_bounded(
            engine_client,
            [g.conversation_id for g in existing_snaps],
        )
        for grp in existing_snaps:
            members, err_kind = member_map.get(grp.conversation_id, (None, "unavailable"))
            if err_kind == "not_found":
                preflight_errors[grp.conversation_id] = GroupDeliveryErrorOut(
                    group_id=grp.group_id,
                    conversation_id=grp.conversation_id,
                    name=grp.name,
                    error_code="group_not_found",
                    error=f"Group '{grp.name}' was not found in Messaging.",
                )
                continue
            if err_kind is not None or members is None:
                preflight_errors[grp.conversation_id] = GroupDeliveryErrorOut(
                    group_id=grp.group_id,
                    conversation_id=grp.conversation_id,
                    name=grp.name,
                    error_code="messaging_unavailable",
                    error=f"Messaging unavailable while verifying access to {grp.name}.",
                )
                continue
            caller_m = next(
                (m for m in members if m.kind == "human" and m.sub == caller.id),
                None,
            )
            if caller_m is None or caller_m.role != "manager":
                preflight_errors[grp.conversation_id] = GroupDeliveryErrorOut(
                    group_id=grp.group_id,
                    conversation_id=grp.conversation_id,
                    name=grp.name,
                    error_code="not_group_leader",
                    error=f"You are not a Messaging group leader (manager) of {grp.name}.",
                )
                continue
            eligible_targets.append(grp)

    # Step B: Optionally append newly created activity group (caller is guaranteed manager)
    seen_cids = {g.conversation_id for g in existing_snaps}
    all_ordered_snaps = list(existing_snaps)
    created_group_error: Optional[GroupDeliveryErrorOut] = None
    if notice.include_created_group:
        if (
            created_group is not None
            and getattr(created_group, "status", None) == "created"
            and getattr(created_group, "conversation_id", None) is not None
        ):
            created_cid = str(created_group.conversation_id)
            if created_cid not in seen_cids:
                created_snap = PostCommitNoticeGroupSnap(
                    group_id=str(getattr(created_group, "group_id", None) or created_cid),
                    conversation_id=created_cid,
                    name=str(getattr(created_group, "group_name", None) or notice.activity_title),
                    assistant_enabled=bool(getattr(created_group, "assistant_enabled", False)),
                )
                all_ordered_snaps.append(created_snap)
                eligible_targets.append(created_snap)
        else:
            reason = (
                getattr(created_group, "error", None)
                or getattr(created_group, "status", None)
                or "unavailable"
            )
            created_group_error = GroupDeliveryErrorOut(
                group_id="",
                conversation_id="",
                name=f"{notice.activity_title} (activity group)",
                error_code="created_group_unavailable",
                error=f"Activity group could not be created ({reason}); launch notice was not posted there.",
            )

    if not all_ordered_snaps:
        if created_group_error is not None:
            failed.append(created_group_error)
            return delivered, failed, knowledge_ids, "Announcement failed for all 1 group(s)."
        return delivered, failed, knowledge_ids, "Announcement had no eligible target groups."

    wire_text = format_notice_wire_text(notice.title, notice.text)
    notice_meta = _build_org_notice_metadata(
        org_id=notice.org_id,
        org_name=notice.org_name,
        title=notice.title,
        proposal_id=notice.proposal_id,
    )
    kb_topic = (
        notice.knowledge_topic
        or notice.title
        or notice.activity_title
        or "Announcement"
    ).strip()[:120]
    raw_kb_stmt = (
        notice.knowledge_statement.strip()
        if notice.knowledge_statement is not None
        else notice.text.strip()
    )
    kb_statement = (
        raw_kb_stmt if len(raw_kb_stmt) <= 1000 else raw_kb_stmt[:999] + "…"
    )

    sem = asyncio.Semaphore(_MESSAGING_CONCURRENCY)
    delivered_by_cid: dict[str, GroupDeliveryItemOut] = {}
    failed_by_cid: dict[str, GroupDeliveryErrorOut] = dict(preflight_errors)
    kb_fail_count = 0

    async def _send_one(grp: PostCommitNoticeGroupSnap) -> None:
        nonlocal kb_fail_count
        async with sem:
            send_ck = f"launch-notice-{notice.proposal_id}-r{notice.revision}-{grp.conversation_id}"
            try:
                msg = await engine_client.send_message_as_human(
                    grp.conversation_id,
                    caller.id,
                    client_key=send_ck,
                    text=wire_text,
                    metadata=notice_meta,
                )
            except EngineHTTPStatusError as exc:
                is_trans = exc.status_code >= 500
                err_code = (
                    "not_group_member"
                    if exc.status_code == 404
                    else "client_key_conflict"
                    if exc.status_code == 409
                    else "messaging_unavailable"
                    if is_trans
                    else "messaging_rejected"
                )
                failed_by_cid[grp.conversation_id] = GroupDeliveryErrorOut(
                    group_id=grp.group_id,
                    conversation_id=grp.conversation_id,
                    name=grp.name,
                    error_code=err_code,
                    error=f"Failed to post notice in {grp.name}: {exc.error_code or exc.status_code}.",
                )
                return
            except EngineError as exc:
                failed_by_cid[grp.conversation_id] = GroupDeliveryErrorOut(
                    group_id=grp.group_id,
                    conversation_id=grp.conversation_id,
                    name=grp.name,
                    error_code="messaging_unavailable",
                    error=f"Messaging unavailable while posting to {grp.name}: {exc}",
                )
                return
            except Exception as exc:
                failed_by_cid[grp.conversation_id] = GroupDeliveryErrorOut(
                    group_id=grp.group_id,
                    conversation_id=grp.conversation_id,
                    name=grp.name,
                    error_code="messaging_error",
                    error=f"Unexpected error posting notice to {grp.name}: {type(exc).__name__}.",
                )
                return

            try:
                msg_id = str(msg["id"])
                msg_seq = int(msg["seq"])
            except (KeyError, TypeError, ValueError) as exc:
                failed_by_cid[grp.conversation_id] = GroupDeliveryErrorOut(
                    group_id=grp.group_id,
                    conversation_id=grp.conversation_id,
                    name=grp.name,
                    error_code="invalid_messaging_response",
                    error=f"Malformed Messaging response for {grp.name}: {type(exc).__name__}.",
                )
                return
            kb_saved: Optional[bool] = None
            kb_item_id: Optional[int] = None
            kb_error: Optional[str] = None
            if notice.save_as_knowledge and grp.assistant_enabled and ai_client is not None:
                kb_body: dict[str, Any] = {
                    "topic": kb_topic,
                    "statement": kb_statement,
                    "status": "answer",
                    "author_sub": f"human:{caller.id}",
                    "client_key": f"launch-notice-kb-{notice.proposal_id}-r{notice.revision}-{grp.group_id}",
                }
                if notice.activity_id is not None:
                    kb_body["activity_id"] = notice.activity_id
                try:
                    kb_res = await ai_client.create_group_knowledge(
                        group_id=grp.group_id,
                        actor_id=caller.id,
                        payload=kb_body,
                    )
                    if kb_res.status_code in (200, 201):
                        kb_data = json.loads(kb_res.body.decode("utf-8"))
                        kb_saved = True
                        kb_item_id = int(kb_data["id"])
                    else:
                        kb_saved = False
                        kb_fail_count += 1
                        e_c, e_m = _parse_json_error(kb_res.body, "knowledge_sync_failed")
                        kb_error = f"{e_c}: {e_m}"
                except AIEngineUnavailableError:
                    kb_saved = False
                    kb_fail_count += 1
                    kb_error = "assistant_unavailable"
                except Exception as exc:
                    kb_saved = False
                    kb_fail_count += 1
                    kb_error = f"knowledge_sync_error: {type(exc).__name__}"

            delivered_by_cid[grp.conversation_id] = GroupDeliveryItemOut(
                group_id=grp.group_id,
                conversation_id=grp.conversation_id,
                name=grp.name,
                message_id=msg_id,
                seq=msg_seq,
                knowledge_saved=kb_saved,
                knowledge_item_id=kb_item_id,
                knowledge_error=kb_error,
            )

    await asyncio.gather(*(_send_one(g) for g in eligible_targets))

    # Preserve deterministic proposal order across outputs
    for grp in all_ordered_snaps:
        item = delivered_by_cid.get(grp.conversation_id)
        if item is not None:
            delivered.append(item)
            if item.knowledge_item_id is not None and item.knowledge_item_id not in knowledge_ids:
                knowledge_ids.append(item.knowledge_item_id)
        err_item = failed_by_cid.get(grp.conversation_id)
        if err_item is not None:
            failed.append(err_item)
    if created_group_error is not None:
        failed.append(created_group_error)

    total_g = len(all_ordered_snaps) + (1 if created_group_error is not None else 0)
    ok_count = len(delivered)
    fail_count = len(failed)
    if ok_count == total_g:
        suffix = (
            f"Announced to {ok_count} group."
            if ok_count == 1
            else f"Announced to {ok_count} groups."
        )
    elif ok_count > 0:
        suffix = f"Announced to {ok_count} of {total_g} groups ({fail_count} failed)."
    else:
        suffix = f"Announcement failed for all {total_g} group(s)."
    if kb_fail_count > 0:
        suffix += f" Knowledge sync failed for {kb_fail_count} group(s)."
    return delivered, failed, knowledge_ids, suffix


async def execute_external_proposal(
    *,
    session_maker: Callable[[], AsyncSession],
    engine_client: MessagingEngineClient,
    ai_client: AIEngineClient,
    ensure_personal_dm_for_user: Callable[[User], Awaitable[tuple[str, str]]],
    caller: User,
    proposal_id: uuid.UUID,
    revision: int,
    org_id: int,
    variant: ProposalVariant,
    expected_content_hash: str,
    raw_actions: list[dict[str, Any]],
    overrides: Optional[ProposalDecisionOverrides] = None,
) -> ProposalExecutionOutcome:
    """Two-phase external executor (Step 2a read TX -> 2b live TOCTOU -> 2c writes -> 2d receipt TX).

    Guarantees:
        - ZERO PostgreSQL transactions held open across Messaging or AI Engine HTTP calls.
        - Step 2b re-verifies live Messaging manager/member status BEFORE any external write;
          demotion, removal, or transient Messaging 5xx aborts with `record_failed_receipt=False`
          so Step 3 cleanly reverts to `pending_approval` with zero side effects and zero receipt.
        - Deterministic Schema-v6-safe `client_key`/`idempotency_key` on every write.
        - Honest partial-delivery reporting (`delivered_groups`, `failed_groups`, 3-state `knowledge_saved`).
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

    # ------------------------------------------------------------------
    # Step 2a: Short DB read TX (closed completely BEFORE any HTTP call)
    # ------------------------------------------------------------------
    org_name = ""
    groups_by_cid: dict[str, SimpleNamespace] = {}
    groups_by_gid: dict[str, SimpleNamespace] = {}
    target_users_by_student_id: dict[int, SimpleNamespace] = {}
    handoff_president_user: Optional[User] = None
    handoff_phase_a: Optional[DryRunPhaseAResult] = None
    actions: list[V2Action] = []

    async with session_maker() as session:
        if not await PermissionService.can(session, caller, POWER_PERSONAL_ASSISTANT_USE):
            raise ProposalExecutionError(
                status_code=403,
                code="permission_denied",
                message="Organizer access is no longer active.",
                record_failed_receipt=False,
            )
        org = await session.get(Organization, org_id)
        if (
            org is None
            or not org.is_active
            or not await PermissionService.can(
                session, caller, POWER_PERSONAL_ASSISTANT_USE, org_id=org_id
            )
        ):
            raise ProposalExecutionError(
                status_code=403,
                code="permission_denied",
                message="Caller is not authorized for this organization.",
                record_failed_receipt=False,
            )
        org_name = org.name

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
            return _replay_existing_receipt_or_raise(
                existing=existing,
                variant=variant,
                overrides=normalize_decision_overrides(overrides),
            )

    # Verify C7 content hash before parsing/executing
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
    if variant != "execute":
        raise ProposalExecutionError(
            status_code=409,
            code="invalid_variant",
            message="V3-M2 proposals require variant 'execute'.",
            record_failed_receipt=False,
        )

    resolved_ov = _resolve_and_validate_decision_overrides(
        actions=actions,
        variant=variant,
        overrides=overrides,
    )

    def _effective_notice_cids(notice_act: PostGroupNoticeAction) -> list[str]:
        if resolved_ov.selected_notice_cids is not None:
            return list(resolved_ov.selected_notice_cids)
        return list(notice_act.conversation_ids)

    def _effective_notice_save_kb(notice_act: PostGroupNoticeAction) -> bool:
        if resolved_ov.save_as_knowledge is not None:
            return resolved_ov.save_as_knowledge
        return notice_act.save_as_knowledge

    # Short DB read TX for C6 auth, active groups, activity link validation, and handoff prep.
    step2a_err: Optional[ProposalExecutionError] = None
    try:
        async with session_maker() as session:
            db_now: datetime = (
                await session.execute(sa.select(sa.func.statement_timestamp()))
            ).scalar_one()

            for action_item in actions:
                missing_auth = await check_action_authorization(
                    session, caller, org_id, action_item
                )
                if missing_auth is not None:
                    raise ProposalExecutionError(
                        status_code=403,
                        code="permission_denied",
                        message=f"Missing required organizer permission: {missing_auth}.",
                        record_failed_receipt=False,
                    )

            # Load referenced groups & verify active + same org + assistant_enabled where required.
            need_cids: set[str] = set()
            need_gids: set[str] = set()
            need_activity_ids: set[int] = set()
            need_student_ids: set[int] = set()
            for act_item in actions:
                if isinstance(act_item, PostGroupNoticeAction):
                    need_cids.update(_effective_notice_cids(act_item))
                    if _effective_notice_save_kb(act_item) and act_item.knowledge_activity_id is not None:
                        need_activity_ids.add(act_item.knowledge_activity_id)
                elif isinstance(
                    act_item,
                    (
                        AnswerGroupEscalationAction,
                        ResolveGroupConflictAction,
                        DismissGroupEscalationAction,
                        UpdateGroupKnowledgeAction,
                        RemoveGroupKnowledgeAction,
                    ),
                ):
                    need_gids.add(act_item.group_id)
                    if isinstance(act_item, AnswerGroupEscalationAction):
                        if act_item.save_to_knowledge and act_item.knowledge_activity_id is not None:
                            need_activity_ids.add(act_item.knowledge_activity_id)
                    elif isinstance(act_item, UpdateGroupKnowledgeAction):
                        if (
                            "activity_id" in act_item.model_fields_set
                            and act_item.activity_id is not None
                        ):
                            need_activity_ids.add(act_item.activity_id)
                elif isinstance(act_item, AddGroupKnowledgeAction):
                    need_gids.update(act_item.group_ids)
                    if act_item.activity_id is not None:
                        need_activity_ids.add(act_item.activity_id)
                elif isinstance(act_item, AddOrgGroupLeaderAction):
                    need_cids.update(act_item.conversation_ids)
                    need_student_ids.add(act_item.student_id)

            if need_cids:
                cid_uuids = [uuid.UUID(c) for c in need_cids]
                g_rows = list(
                    (
                        await session.exec(
                            select(MessagingGroup).where(
                                MessagingGroup.conversation_id.in_(cid_uuids),
                                MessagingGroup.status == "active",
                            )
                        )
                    ).all()
                )
                for g in g_rows:
                    if g.org_id != org_id:
                        raise ProposalExecutionError(
                            status_code=403,
                            code="permission_denied",
                            message="Referenced group does not belong to this organization.",
                            record_failed_receipt=False,
                        )
                    assert g.conversation_id is not None
                    snap = SimpleNamespace(
                        id=str(g.id),
                        conversation_id=str(g.conversation_id),
                        name=g.name,
                        assistant_enabled=g.assistant_enabled,
                    )
                    groups_by_cid[snap.conversation_id] = snap
                    groups_by_gid[snap.id] = snap
                missing_c = [c for c in need_cids if c not in groups_by_cid]
                if missing_c:
                    raise ProposalExecutionError(
                        status_code=422,
                        code="group_not_found",
                        message=f"Active organization group(s) not found: {', '.join(sorted(missing_c))}.",
                        record_failed_receipt=True,
                    )

            if need_gids:
                gid_uuids = [uuid.UUID(g) for g in need_gids]
                g_rows = list(
                    (
                        await session.exec(
                            select(MessagingGroup).where(
                                MessagingGroup.id.in_(gid_uuids),
                                MessagingGroup.status == "active",
                                MessagingGroup.conversation_id.is_not(None),
                            )
                        )
                    ).all()
                )
                for g in g_rows:
                    if g.org_id != org_id:
                        raise ProposalExecutionError(
                            status_code=403,
                            code="permission_denied",
                            message="Referenced group does not belong to this organization.",
                            record_failed_receipt=False,
                        )
                    assert g.conversation_id is not None
                    snap = SimpleNamespace(
                        id=str(g.id),
                        conversation_id=str(g.conversation_id),
                        name=g.name,
                        assistant_enabled=g.assistant_enabled,
                    )
                    groups_by_gid[snap.id] = snap
                    groups_by_cid[snap.conversation_id] = snap
                missing_g = [g for g in need_gids if g not in groups_by_gid]
                if missing_g:
                    raise ProposalExecutionError(
                        status_code=422,
                        code="group_not_found",
                        message=f"Active organization group(s) not found: {', '.join(sorted(missing_g))}.",
                        record_failed_receipt=True,
                    )
                for g_id in need_gids:
                    if not groups_by_gid[g_id].assistant_enabled:
                        raise ProposalExecutionError(
                            status_code=422,
                            code="assistant_disabled",
                            message=f"Group assistant is disabled in {groups_by_gid[g_id].name}.",
                            record_failed_receipt=True,
                        )

            for aid in sorted(need_activity_ids):
                act_row = await session.get(Activity, aid)
                if act_row is None or act_row.status in _LINKABLE_EXCLUDED_STATUSES:
                    raise ProposalExecutionError(
                        status_code=422,
                        code="invalid_activity_id",
                        message=f"Activity {aid} is not found or cannot be linked.",
                        record_failed_receipt=True,
                    )
                if act_row.org_id != org_id:
                    raise ProposalExecutionError(
                        status_code=403,
                        code="permission_denied",
                        message="Referenced activity does not belong to this organization.",
                        record_failed_receipt=False,
                    )

            for sid in sorted(need_student_ids):
                stu = (
                    await session.exec(
                        select(Student)
                        .options(selectinload(Student.user))  # pyright: ignore[reportArgumentType]
                        .where(Student.id == sid)
                    )
                ).first()
                if stu is None or stu.user is None or not stu.user.is_active:
                    raise ProposalExecutionError(
                        status_code=422,
                        code="student_not_found",
                        message=f"Active student {sid} not found.",
                        record_failed_receipt=True,
                    )
                has_org_role = (
                    await session.exec(
                        select(OrganizationRole.id).where(
                            OrganizationRole.org_id == org_id,
                            OrganizationRole.student_id == sid,
                            OrganizationRole.is_active == True,  # noqa: E712
                            OrganizationRole.role.in_([OrgRole.MEMBER, OrgRole.PRESIDENT]),
                        )
                    )
                ).first() is not None
                if not has_org_role and stu.user.user_type != UserType.ADMIN:
                    raise ProposalExecutionError(
                        status_code=422,
                        code="not_org_member",
                        message="Target student is no longer an active member or president of this organization.",
                        record_failed_receipt=True,
                    )
                target_users_by_student_id[sid] = SimpleNamespace(
                    student_id=sid,
                    user_id=stu.user_id,
                    name=stu.user.name,
                )

            if isinstance(actions[0], SubmitPresidentRequestAction):
                try:
                    handoff_phase_a = await validate_proposal_phase_a_in_readonly_tx(
                        session,
                        actor=caller,
                        request=ValidateProposalInput(org_id=org_id, actions=actions),
                        now_utc=db_now,
                    )
                except AuthorizationError as exc:
                    raise ProposalExecutionError(
                        status_code=403,
                        code="permission_denied",
                        message=exc.message,
                        record_failed_receipt=False,
                    ) from None

                if handoff_phase_a.out.errors:
                    first_e = handoff_phase_a.out.errors[0]
                    err_status = proposal_error_status_code(first_e.code)
                    raise ProposalExecutionError(
                        status_code=err_status,
                        code=first_e.code,
                        message=first_e.message,
                        record_failed_receipt=(first_e.code != "feature_disabled"),
                    )

                real_pres = await _resolve_real_president(session, org_id)
                if real_pres is None or handoff_phase_a.concrete_inner_action is None:
                    raise ProposalExecutionError(
                        status_code=422,
                        code="no_real_president",
                        message="This organization does not have an active Real President.",
                        record_failed_receipt=True,
                    )
                _, _, pres_u = real_pres
                session.expunge(pres_u)
                handoff_president_user = pres_u

            await session.rollback()
    except ProposalExecutionError as exc:
        step2a_err = exc

    if step2a_err is not None:
        if step2a_err.record_failed_receipt and step2a_err.receipt is None:
            step2a_err.receipt = await _record_failed_receipt(
                session_maker,
                proposal_id=proposal_id,
                revision=revision,
                user_id=caller.id,
                org_id=org_id,
                variant=variant,
                content_hash=recomputed_hash,
                idempotency_key=idempotency_key,
                error_code=step2a_err.code,
                error_message=step2a_err.message,
            )
        raise step2a_err

    # ------------------------------------------------------------------
    # Step 2b: Live Messaging role/membership TOCTOU pre-flight (OUTSIDE DB TX!)
    # ------------------------------------------------------------------
    preflight_notice_cids: list[str] = []
    preflight_member_gids: list[str] = []
    for act_item in actions:
        if isinstance(act_item, PostGroupNoticeAction):
            preflight_notice_cids.extend(_effective_notice_cids(act_item))
        elif isinstance(
            act_item,
            (
                AnswerGroupEscalationAction,
                ResolveGroupConflictAction,
                DismissGroupEscalationAction,
                UpdateGroupKnowledgeAction,
                RemoveGroupKnowledgeAction,
            ),
        ):
            preflight_member_gids.append(act_item.group_id)
        elif isinstance(act_item, AddGroupKnowledgeAction):
            preflight_member_gids.extend(act_item.group_ids)

    preflight_cids = list(
        dict.fromkeys(
            preflight_notice_cids
            + [groups_by_gid[gid].conversation_id for gid in preflight_member_gids]
        )
    )
    if preflight_cids:
        member_map = await _fetch_conversation_members_bounded(engine_client, preflight_cids)
        for cid in preflight_cids:
            members, err_kind = member_map.get(cid, (None, "unavailable"))
            if err_kind == "not_found":
                err = ProposalExecutionError(
                    status_code=422,
                    code="group_not_found",
                    message=f"Group {cid} was not found in Messaging.",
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
            if err_kind is not None or members is None:
                # Zero external writes have occurred -> revert to pending_approval cleanly!
                raise ProposalExecutionError(
                    status_code=503,
                    code="transient_upstream_unavailable",
                    message="Messaging service temporarily unavailable; please retry.",
                    record_failed_receipt=False,
                )

        not_leader_labels: list[str] = []
        for cid in dict.fromkeys(preflight_notice_cids):
            members = member_map[cid][0]
            assert members is not None
            m = next((x for x in members if x.kind == "human" and x.sub == caller.id), None)
            if m is None or m.role != "manager":
                not_leader_labels.append(f"{groups_by_cid[cid].name} ({cid})")
        if not_leader_labels:
            raise ProposalExecutionError(
                status_code=403,
                code="not_group_leader",
                message=(
                    "You are no longer a Messaging group leader (manager) of: "
                    f"{', '.join(not_leader_labels)}."
                ),
                record_failed_receipt=False,
            )

        not_member_labels: list[str] = []
        for gid in dict.fromkeys(preflight_member_gids):
            cid = groups_by_gid[gid].conversation_id
            members = member_map[cid][0]
            assert members is not None
            m = next((x for x in members if x.kind == "human" and x.sub == caller.id), None)
            if m is None:
                not_member_labels.append(f"{groups_by_gid[gid].name} ({gid})")
        if not_member_labels:
            raise ProposalExecutionError(
                status_code=403,
                code="not_group_member",
                message=(
                    "You are no longer a member of the group(s): "
                    f"{', '.join(not_member_labels)}."
                ),
                record_failed_receipt=False,
            )

    # For `submit_president_request`, run Phase B checks on the inner Real-President action
    # BEFORE provisioning/creating `p2` (re-verifies `president_not_group_leader` etc.!).
    handoff_hydrated: Optional[HydratedEntitiesOut] = None
    if isinstance(actions[0], SubmitPresidentRequestAction):
        assert handoff_phase_a is not None
        assert handoff_president_user is not None
        try:
            handoff_val_out = await run_validate_proposal_phase_b(
                phase_a=handoff_phase_a,
                engine_client=engine_client,
                ai_client=ai_client,
                skip_member_request_cap=True,  # AI Engine advisory-locked POST is authoritative!
                viewer_user_id=handoff_president_user.id,
            )
        except ServiceUnavailableError as exc:
            raise ProposalExecutionError(
                status_code=503,
                code="transient_upstream_unavailable",
                message=exc.message,
                record_failed_receipt=False,
            ) from None

        if not handoff_val_out.valid:
            first_e = handoff_val_out.errors[0]
            err_status = proposal_error_status_code(first_e.code)
            should_record = first_e.code != "feature_disabled"
            err = ProposalExecutionError(
                status_code=err_status,
                code=first_e.code,
                message=first_e.message,
                record_failed_receipt=should_record,
            )
            if should_record:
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
        handoff_hydrated = handoff_val_out.hydrated_entities

    # ------------------------------------------------------------------
    # Step 2c: Execute idempotent external writes OUTSIDE DB TX
    # ------------------------------------------------------------------
    any_side_effect_succeeded = False
    all_transient = True
    delivered_groups: list[GroupDeliveryItemOut] = []
    failed_groups: list[GroupDeliveryErrorOut] = []
    affected_student_ids: list[int] = []
    closed_escalation_ids: list[int] = []
    closed_conflict_ids: list[int] = []
    knowledge_item_ids: list[int] = []
    handed_off_proposal_id: Optional[str] = None
    summary_parts: list[str] = []
    first_error_code: Optional[str] = None
    first_error_msg: Optional[str] = None
    first_error_status: int = 422

    def _record_failure(code: str, msg: str, *, status_code: int = 422, transient: bool = False) -> None:
        nonlocal all_transient, first_error_code, first_error_msg, first_error_status
        if not transient:
            all_transient = False
        if first_error_code is None:
            first_error_code = code
            first_error_msg = msg
            first_error_status = status_code

    def _mark_success() -> None:
        nonlocal any_side_effect_succeeded, all_transient
        any_side_effect_succeeded = True
        all_transient = False

    def _append_unique(target_list: list[int], val: int) -> None:
        if val not in target_list:
            target_list.append(val)

    for action_index, action in enumerate(actions):
        if isinstance(action, PostGroupNoticeAction):
            target_cids = _effective_notice_cids(action)
            save_kb_flag = _effective_notice_save_kb(action)
            wire_text = format_notice_wire_text(action.title, action.text)
            notice_meta = _build_org_notice_metadata(
                org_id=org_id,
                org_name=org_name,
                title=action.title,
                proposal_id=proposal_id,
            )
            kb_topic, kb_statement, _ = (
                _derive_notice_knowledge(action)
                if save_kb_flag
                else ("", "", False)
            )
            ok_count = 0
            fail_count = 0
            kb_fail_count = 0
            for cid in target_cids:
                grp = groups_by_cid[cid]
                send_ck = f"notice-{proposal_id}-r{revision}-{cid}"
                try:
                    msg = await engine_client.send_message_as_human(
                        cid,
                        caller.id,
                        client_key=send_ck,
                        text=wire_text,
                        metadata=notice_meta,
                    )
                except EngineHTTPStatusError as exc:
                    fail_count += 1
                    is_trans = exc.status_code >= 500
                    err_code = (
                        "not_group_member"
                        if exc.status_code == 404
                        else "client_key_conflict"
                        if exc.status_code == 409
                        else "messaging_unavailable"
                        if is_trans
                        else "messaging_rejected"
                    )
                    err_msg = f"Failed to post notice in {grp.name}: {exc.error_code or exc.status_code}."
                    failed_groups.append(
                        GroupDeliveryErrorOut(
                            group_id=grp.id,
                            conversation_id=cid,
                            name=grp.name,
                            error_code=err_code,
                            error=err_msg,
                        )
                    )
                    _record_failure(
                        err_code,
                        err_msg,
                        status_code=503 if is_trans else (409 if exc.status_code == 409 else 422),
                        transient=is_trans,
                    )
                    continue
                except EngineError as exc:
                    fail_count += 1
                    err_msg = f"Messaging unavailable while posting to {grp.name}: {exc}"
                    failed_groups.append(
                        GroupDeliveryErrorOut(
                            group_id=grp.id,
                            conversation_id=cid,
                            name=grp.name,
                            error_code="messaging_unavailable",
                            error=err_msg,
                        )
                    )
                    _record_failure(
                        "messaging_unavailable",
                        err_msg,
                        status_code=503,
                        transient=True,
                    )
                    continue

                _mark_success()
                ok_count += 1
                msg_id = str(msg["id"])
                msg_seq = int(msg["seq"])

                # Exact 3-state knowledge_saved: None when disabled/not requested, True/False when attempted
                kb_saved: Optional[bool] = None
                kb_item_id: Optional[int] = None
                kb_error: Optional[str] = None
                if save_kb_flag and grp.assistant_enabled:
                    kb_body: dict[str, Any] = {
                        "topic": kb_topic,
                        "statement": kb_statement,
                        "status": "answer",
                        "author_sub": f"human:{caller.id}",
                        "client_key": f"notice-kb-{proposal_id}-r{revision}-{grp.id}",
                    }
                    if action.knowledge_activity_id is not None:
                        kb_body["activity_id"] = action.knowledge_activity_id
                    try:
                        kb_res = await ai_client.create_group_knowledge(
                            group_id=grp.id,
                            actor_id=caller.id,
                            payload=kb_body,
                        )
                        if kb_res.status_code in (200, 201):
                            kb_data = json.loads(kb_res.body.decode("utf-8"))
                            kb_saved = True
                            kb_item_id = int(kb_data["id"])
                            _append_unique(knowledge_item_ids, kb_item_id)
                        else:
                            kb_saved = False
                            kb_fail_count += 1
                            e_c, e_m = _parse_json_error(kb_res.body, "knowledge_sync_failed")
                            kb_error = f"{e_c}: {e_m}"
                    except AIEngineUnavailableError:
                        kb_saved = False
                        kb_fail_count += 1
                        kb_error = "assistant_unavailable"

                delivered_groups.append(
                    GroupDeliveryItemOut(
                        group_id=grp.id,
                        conversation_id=cid,
                        name=grp.name,
                        message_id=msg_id,
                        seq=msg_seq,
                        knowledge_saved=kb_saved,
                        knowledge_item_id=kb_item_id,
                        knowledge_error=kb_error,
                    )
                )

            total_g = len(target_cids)
            if ok_count == total_g:
                base_sum = (
                    f"Posted notice to {ok_count} group."
                    if ok_count == 1
                    else f"Posted notice to {ok_count} groups."
                )
            elif ok_count > 0:
                base_sum = f"Posted notice to {ok_count} of {total_g} groups ({fail_count} failed)."
            else:
                base_sum = f"Failed to post notice to all {total_g} group(s)."
            if kb_fail_count > 0:
                base_sum += f" Knowledge sync failed for {kb_fail_count} group(s)."
            summary_parts.append(base_sum)

        elif isinstance(action, AnswerGroupEscalationAction):
            grp = groups_by_gid[action.group_id]
            cid = grp.conversation_id
            idem = f"esc-ans-{proposal_id}-r{revision}-{action.escalation_id}"
            ans_payload: dict[str, Any] = {
                "idempotency_key": idem,
                "reply_text": action.reply_text,
                "post_reply_to_group": action.post_reply_to_group,
                "save_to_knowledge": action.save_to_knowledge,
                "author_sub": f"human:{caller.id}",
            }
            if action.save_to_knowledge:
                if action.knowledge_topic is not None:
                    ans_payload["topic"] = action.knowledge_topic
                if action.knowledge_statement is not None:
                    ans_payload["statement"] = action.knowledge_statement
                if action.knowledge_activity_id is not None:
                    ans_payload["activity_id"] = action.knowledge_activity_id

            # Close-first in AI Engine (zero orphan group messages!)
            try:
                ans_res = await ai_client.answer_group_escalation(
                    group_id=grp.id,
                    escalation_id=action.escalation_id,
                    actor_id=caller.id,
                    payload=ans_payload,
                )
            except AIEngineUnavailableError:
                err_msg = f"Assistant unavailable while answering escalation #{action.escalation_id} in {grp.name}."
                failed_groups.append(
                    GroupDeliveryErrorOut(
                        group_id=grp.id,
                        conversation_id=cid,
                        name=grp.name,
                        error_code="assistant_unavailable",
                        error=err_msg,
                    )
                )
                _record_failure("assistant_unavailable", err_msg, status_code=503, transient=True)
                continue

            if ans_res.status_code != 200:
                e_code, e_msg = _parse_json_error(ans_res.body, "escalation_answer_failed")
                is_trans = ans_res.status_code >= 500
                failed_groups.append(
                    GroupDeliveryErrorOut(
                        group_id=grp.id,
                        conversation_id=cid,
                        name=grp.name,
                        error_code=e_code,
                        error=e_msg,
                    )
                )
                _record_failure(
                    e_code,
                    e_msg,
                    status_code=503 if is_trans else (409 if ans_res.status_code == 409 else 422),
                    transient=is_trans,
                )
                continue

            _mark_success()
            ans_data = json.loads(ans_res.body.decode("utf-8"))
            reply_to_seq = int(ans_data["message_seq"])
            kb_item_id = (
                int(ans_data["knowledge_item_id"])
                if ans_data.get("knowledge_item_id") is not None
                else None
            )
            _append_unique(closed_escalation_ids, action.escalation_id)
            if kb_item_id is not None:
                _append_unique(knowledge_item_ids, kb_item_id)

            if action.post_reply_to_group:
                reply_meta = _build_group_reply_metadata(
                    kind="escalation_reply",
                    org_id=org_id,
                    proposal_id=proposal_id,
                )
                try:
                    sent = await engine_client.send_message_as_human(
                        cid,
                        caller.id,
                        client_key=idem,
                        text=action.reply_text,
                        reply_to_seq=reply_to_seq,
                        metadata=reply_meta,
                    )
                    delivered_groups.append(
                        GroupDeliveryItemOut(
                            group_id=grp.id,
                            conversation_id=cid,
                            name=grp.name,
                            message_id=str(sent["id"]),
                            seq=int(sent["seq"]),
                            knowledge_saved=(True if kb_item_id is not None else None),
                            knowledge_item_id=kb_item_id,
                        )
                    )
                    summary_parts.append(
                        f"Answered escalation #{action.escalation_id} in {grp.name}."
                    )
                except EngineError as exc:
                    err_code = (
                        "not_group_member"
                        if isinstance(exc, EngineHTTPStatusError) and exc.status_code == 404
                        else "messaging_unavailable"
                    )
                    err_msg = f"Escalation #{action.escalation_id} closed, but posting reply to {grp.name} failed."
                    failed_groups.append(
                        GroupDeliveryErrorOut(
                            group_id=grp.id,
                            conversation_id=cid,
                            name=grp.name,
                            error_code=err_code,
                            error=err_msg,
                        )
                    )
                    summary_parts.append(err_msg)
            else:
                summary_parts.append(
                    f"Closed escalation #{action.escalation_id} in {grp.name}"
                    + (" and saved knowledge." if kb_item_id is not None else ".")
                )

        elif isinstance(action, ResolveGroupConflictAction):
            grp = groups_by_gid[action.group_id]
            cid = grp.conversation_id
            res_payload: dict[str, Any] = {
                "action": action.resolution_action,
                "idempotency_key": f"conf-res-{proposal_id}-r{revision}-{action.conflict_id}",
            }
            if action.resolution_action == "choose_item":
                res_payload["winning_item_id"] = action.winning_item_id

            try:
                res = await ai_client.resolve_group_conflict(
                    group_id=grp.id,
                    conflict_id=action.conflict_id,
                    actor_id=caller.id,
                    payload=res_payload,
                )
            except AIEngineUnavailableError:
                err_msg = f"Assistant unavailable while resolving conflict #{action.conflict_id} in {grp.name}."
                failed_groups.append(
                    GroupDeliveryErrorOut(
                        group_id=grp.id,
                        conversation_id=cid,
                        name=grp.name,
                        error_code="assistant_unavailable",
                        error=err_msg,
                    )
                )
                _record_failure("assistant_unavailable", err_msg, status_code=503, transient=True)
                continue

            if res.status_code != 200:
                e_code, e_msg = _parse_json_error(res.body, "conflict_resolve_failed")
                is_trans = res.status_code >= 500
                failed_groups.append(
                    GroupDeliveryErrorOut(
                        group_id=grp.id,
                        conversation_id=cid,
                        name=grp.name,
                        error_code=e_code,
                        error=e_msg,
                    )
                )
                _record_failure(
                    e_code,
                    e_msg,
                    status_code=503 if is_trans else (409 if res.status_code == 409 else 422),
                    transient=is_trans,
                )
                continue

            _mark_success()
            res_data = json.loads(res.body.decode("utf-8"))
            _append_unique(closed_conflict_ids, action.conflict_id)
            for rel_id in res_data.get("closed_related_conflict_ids") or []:
                if isinstance(rel_id, int):
                    _append_unique(closed_conflict_ids, rel_id)

            if action.post_clarification_to_group and action.clarification_text:
                clar_meta = _build_group_reply_metadata(
                    kind="conflict_clarification",
                    org_id=org_id,
                    proposal_id=proposal_id,
                )
                try:
                    sent = await engine_client.send_message_as_human(
                        cid,
                        caller.id,
                        client_key=f"conf-clar-{proposal_id}-r{revision}-{action.conflict_id}",
                        text=action.clarification_text,
                        metadata=clar_meta,
                    )
                    delivered_groups.append(
                        GroupDeliveryItemOut(
                            group_id=grp.id,
                            conversation_id=cid,
                            name=grp.name,
                            message_id=str(sent["id"]),
                            seq=int(sent["seq"]),
                        )
                    )
                    summary_parts.append(
                        f"Resolved conflict #{action.conflict_id} and posted clarification in {grp.name}."
                    )
                except EngineError as exc:
                    err_code = (
                        "not_group_member"
                        if isinstance(exc, EngineHTTPStatusError) and exc.status_code == 404
                        else "messaging_unavailable"
                    )
                    err_msg = f"Conflict #{action.conflict_id} resolved, but posting clarification to {grp.name} failed."
                    failed_groups.append(
                        GroupDeliveryErrorOut(
                            group_id=grp.id,
                            conversation_id=cid,
                            name=grp.name,
                            error_code=err_code,
                            error=err_msg,
                        )
                    )
                    summary_parts.append(err_msg)
            else:
                summary_parts.append(f"Resolved conflict #{action.conflict_id} in {grp.name}.")

        elif isinstance(action, DismissGroupEscalationAction):
            grp = groups_by_gid[action.group_id]
            cid = grp.conversation_id
            try:
                res = await ai_client.dismiss_group_escalation(
                    group_id=grp.id,
                    escalation_id=action.escalation_id,
                    actor_id=caller.id,
                )
            except AIEngineUnavailableError:
                err_msg = f"Assistant unavailable while dismissing escalation #{action.escalation_id}."
                failed_groups.append(
                    GroupDeliveryErrorOut(
                        group_id=grp.id,
                        conversation_id=cid,
                        name=grp.name,
                        error_code="assistant_unavailable",
                        error=err_msg,
                    )
                )
                _record_failure("assistant_unavailable", err_msg, status_code=503, transient=True)
                continue

            if res.status_code != 200:
                e_code, e_msg = _parse_json_error(res.body, "escalation_dismiss_failed")
                is_trans = res.status_code >= 500
                failed_groups.append(
                    GroupDeliveryErrorOut(
                        group_id=grp.id,
                        conversation_id=cid,
                        name=grp.name,
                        error_code=e_code,
                        error=e_msg,
                    )
                )
                _record_failure(
                    e_code,
                    e_msg,
                    status_code=503 if is_trans else (409 if res.status_code == 409 else 422),
                    transient=is_trans,
                )
                continue

            _mark_success()
            _append_unique(closed_escalation_ids, action.escalation_id)
            summary_parts.append(f"Dismissed escalation #{action.escalation_id} in {grp.name}.")

        elif isinstance(action, AddGroupKnowledgeAction):
            added_cnt = 0
            for gid in action.group_ids:
                grp = groups_by_gid[gid]
                cid = grp.conversation_id
                kb_body = {
                    "topic": action.topic,
                    "statement": action.statement,
                    "status": action.status,
                    "author_sub": f"human:{caller.id}",
                    "client_key": f"kb-add-{proposal_id}-r{revision}-{action_index}-{gid}",
                }
                if action.activity_id is not None:
                    kb_body["activity_id"] = action.activity_id
                try:
                    res = await ai_client.create_group_knowledge(
                        group_id=gid,
                        actor_id=caller.id,
                        payload=kb_body,
                    )
                except AIEngineUnavailableError:
                    err_msg = f"Assistant unavailable while adding knowledge to {grp.name}."
                    failed_groups.append(
                        GroupDeliveryErrorOut(
                            group_id=gid,
                            conversation_id=cid,
                            name=grp.name,
                            error_code="assistant_unavailable",
                            error=err_msg,
                        )
                    )
                    _record_failure("assistant_unavailable", err_msg, status_code=503, transient=True)
                    continue

                if res.status_code not in (200, 201):
                    e_code, e_msg = _parse_json_error(res.body, "knowledge_create_failed")
                    is_trans = res.status_code >= 500
                    failed_groups.append(
                        GroupDeliveryErrorOut(
                            group_id=gid,
                            conversation_id=cid,
                            name=grp.name,
                            error_code=e_code,
                            error=e_msg,
                        )
                    )
                    _record_failure(
                        e_code,
                        e_msg,
                        status_code=503 if is_trans else (409 if res.status_code == 409 else 422),
                        transient=is_trans,
                    )
                    continue

                _mark_success()
                added_cnt += 1
                item_data = json.loads(res.body.decode("utf-8"))
                kid = int(item_data["id"])
                _append_unique(knowledge_item_ids, kid)
                delivered_groups.append(
                    GroupDeliveryItemOut(
                        group_id=gid,
                        conversation_id=cid,
                        name=grp.name,
                        knowledge_saved=True,
                        knowledge_item_id=kid,
                    )
                )
            if added_cnt > 0:
                summary_parts.append(
                    f"Saved knowledge '{action.topic}' to {added_cnt} of {len(action.group_ids)} group(s)."
                )

        elif isinstance(action, UpdateGroupKnowledgeAction):
            grp = groups_by_gid[action.group_id]
            cid = grp.conversation_id
            raw_act = raw_actions[action_index]
            patch_body: dict[str, Any] = {
                "author_sub": f"human:{caller.id}",
                "client_key": f"kb-upd-{proposal_id}-r{revision}-{action_index}-{action.item_id}",
            }
            # Forward exact raw fields present (preserves explicit `activity_id: null`!)
            for fname in ("topic", "statement", "status", "activity_id"):
                if fname in raw_act:
                    patch_body[fname] = getattr(action, fname)
            try:
                res = await ai_client.update_group_knowledge(
                    group_id=grp.id,
                    item_id=action.item_id,
                    actor_id=caller.id,
                    payload=patch_body,
                )
            except AIEngineUnavailableError:
                err_msg = f"Assistant unavailable while updating knowledge #{action.item_id} in {grp.name}."
                failed_groups.append(
                    GroupDeliveryErrorOut(
                        group_id=grp.id,
                        conversation_id=cid,
                        name=grp.name,
                        error_code="assistant_unavailable",
                        error=err_msg,
                    )
                )
                _record_failure("assistant_unavailable", err_msg, status_code=503, transient=True)
                continue

            if res.status_code != 200:
                e_code, e_msg = _parse_json_error(res.body, "knowledge_update_failed")
                is_trans = res.status_code >= 500
                failed_groups.append(
                    GroupDeliveryErrorOut(
                        group_id=grp.id,
                        conversation_id=cid,
                        name=grp.name,
                        error_code=e_code,
                        error=e_msg,
                    )
                )
                _record_failure(
                    e_code,
                    e_msg,
                    status_code=503 if is_trans else (409 if res.status_code == 409 else 422),
                    transient=is_trans,
                )
                continue

            _mark_success()
            upd_data = json.loads(res.body.decode("utf-8"))
            new_kid = int(upd_data["item"]["id"])
            _append_unique(knowledge_item_ids, new_kid)
            for cid_closed in upd_data.get("closed_conflict_ids") or []:
                if isinstance(cid_closed, int):
                    _append_unique(closed_conflict_ids, cid_closed)
            delivered_groups.append(
                GroupDeliveryItemOut(
                    group_id=grp.id,
                    conversation_id=cid,
                    name=grp.name,
                    knowledge_saved=True,
                    knowledge_item_id=new_kid,
                )
            )
            summary_parts.append(f"Updated knowledge item #{action.item_id} in {grp.name}.")

        elif isinstance(action, RemoveGroupKnowledgeAction):
            grp = groups_by_gid[action.group_id]
            cid = grp.conversation_id
            try:
                res = await ai_client.delete_group_knowledge(
                    group_id=grp.id,
                    item_id=action.item_id,
                    actor_id=caller.id,
                )
            except AIEngineUnavailableError:
                err_msg = f"Assistant unavailable while removing knowledge #{action.item_id} in {grp.name}."
                failed_groups.append(
                    GroupDeliveryErrorOut(
                        group_id=grp.id,
                        conversation_id=cid,
                        name=grp.name,
                        error_code="assistant_unavailable",
                        error=err_msg,
                    )
                )
                _record_failure("assistant_unavailable", err_msg, status_code=503, transient=True)
                continue

            if res.status_code not in (200, 204):
                e_code, e_msg = _parse_json_error(res.body, "knowledge_delete_failed")
                is_trans = res.status_code >= 500
                failed_groups.append(
                    GroupDeliveryErrorOut(
                        group_id=grp.id,
                        conversation_id=cid,
                        name=grp.name,
                        error_code=e_code,
                        error=e_msg,
                    )
                )
                _record_failure(
                    e_code,
                    e_msg,
                    status_code=503 if is_trans else (409 if res.status_code == 409 else 422),
                    transient=is_trans,
                )
                continue

            _mark_success()
            del_data: dict[str, Any] = {}
            if res.body and res.body.strip():
                try:
                    parsed_del = json.loads(res.body.decode("utf-8"))
                    if isinstance(parsed_del, dict):
                        del_data = parsed_del
                except Exception:
                    del_data = {}
            _append_unique(knowledge_item_ids, action.item_id)
            for cid_closed in del_data.get("closed_conflict_ids") or []:
                if isinstance(cid_closed, int):
                    _append_unique(closed_conflict_ids, cid_closed)
            summary_parts.append(f"Removed knowledge item #{action.item_id} from {grp.name}.")

        elif isinstance(action, AddOrgGroupLeaderAction):
            target = target_users_by_student_id[action.student_id]
            promoted_cnt = 0
            for cid in action.conversation_ids:
                grp = groups_by_cid[cid]
                member_added = False
                try:
                    await engine_client.add_member(cid, target.user_id)
                    member_added = True
                    await engine_client.set_member_role(cid, target.user_id, "manager")
                except EngineHTTPStatusError as exc:
                    is_trans = exc.status_code >= 500
                    err_code = "group_not_found" if exc.status_code == 404 else (
                        "messaging_unavailable" if is_trans else "messaging_rejected"
                    )
                    if member_added:
                        err_msg = (
                            f"Added {target.name} to {grp.name}, but promoting to group leader "
                            f"failed: {exc.error_code or exc.status_code}."
                        )
                    else:
                        err_msg = (
                            f"Failed to promote {target.name} in {grp.name}: "
                            f"{exc.error_code or exc.status_code}."
                        )
                    failed_groups.append(
                        GroupDeliveryErrorOut(
                            group_id=grp.id,
                            conversation_id=cid,
                            name=grp.name,
                            error_code=err_code,
                            error=err_msg,
                        )
                    )
                    _record_failure(
                        err_code,
                        err_msg,
                        status_code=503 if is_trans else 422,
                        # Once add_member mutated Messaging, never silently revert to pending!
                        transient=is_trans and not member_added,
                    )
                    continue
                except EngineError as exc:
                    if member_added:
                        err_msg = (
                            f"Added {target.name} to {grp.name}, but Messaging became unavailable "
                            f"while promoting to group leader: {exc}"
                        )
                    else:
                        err_msg = (
                            f"Messaging unavailable while promoting {target.name} in {grp.name}: "
                            f"{exc}"
                        )
                    failed_groups.append(
                        GroupDeliveryErrorOut(
                            group_id=grp.id,
                            conversation_id=cid,
                            name=grp.name,
                            error_code="messaging_unavailable",
                            error=err_msg,
                        )
                    )
                    _record_failure(
                        "messaging_unavailable",
                        err_msg,
                        status_code=503,
                        # Once add_member mutated Messaging, never silently revert to pending!
                        transient=not member_added,
                    )
                    continue

                _mark_success()
                promoted_cnt += 1
                _append_unique(affected_student_ids, action.student_id)
                delivered_groups.append(
                    GroupDeliveryItemOut(
                        group_id=grp.id,
                        conversation_id=cid,
                        name=grp.name,
                        message_id=None,
                        seq=None,
                    )
                )
            if promoted_cnt > 0:
                summary_parts.append(
                    f"Made {target.name} a group leader in {promoted_cnt} of {len(action.conversation_ids)} group(s)."
                )

        elif isinstance(action, SubmitPresidentRequestAction):
            assert handoff_president_user is not None
            assert handoff_phase_a is not None
            assert handoff_phase_a.concrete_inner_action is not None
            assert handoff_hydrated is not None

            try:
                pres_conv_id, _ = await ensure_personal_dm_for_user(handoff_president_user)
            except Exception as exc:
                _record_failure(
                    "transient_upstream_unavailable",
                    f"Unable to open President's Personal DM ({type(exc).__name__}); please retry.",
                    status_code=503,
                    transient=True,
                )
                continue

            inner_act = handoff_phase_a.concrete_inner_action
            p2_title, p2_summary = _build_member_request_p2_title_and_summary(
                requester_name=caller.name,
                inner_action=inner_act,
                hydrated=handoff_hydrated,
            )
            member_req_body: dict[str, Any] = {
                "source_proposal_id": f"{proposal_id}:{revision}",
                "owner_user_id": handoff_president_user.id,
                "conversation_id": pres_conv_id,
                "org_id": org_id,
                "org_name": org_name,
                "requested_by_user_id": caller.id,
                "requested_by_name": caller.name,
                "request_reason": action.reason,
                "kind": inner_act.type,
                "title": p2_title,
                "summary": p2_summary,
                "actions": [serialize_v2_action(inner_act)],
                "allowed_variants": ["execute"],
                "preferred_variant": "execute",
                "expected_versions": dict(handoff_phase_a.inner_expected_versions),
                "hydrated_entities": handoff_hydrated.model_dump(mode="json"),
                "warnings": list(handoff_phase_a.inner_warnings),
            }
            try:
                req_res = await ai_client.create_member_request_proposal(
                    actor_id=caller.id,
                    payload=member_req_body,
                )
            except AIEngineUnavailableError:
                _record_failure(
                    "transient_upstream_unavailable",
                    "Assistant unavailable while delivering request to President; please retry.",
                    status_code=503,
                    transient=True,
                )
                continue

            if req_res.status_code in (200, 201):
                _mark_success()
                p2_data = json.loads(req_res.body.decode("utf-8"))
                handed_off_proposal_id = str(p2_data["proposal_id"])
                summary_parts.append(
                    f"Sent approval request to {handoff_president_user.name}."
                )
            else:
                e_code, e_msg = _parse_json_error(req_res.body, "member_request_failed")
                is_trans = req_res.status_code >= 500
                _record_failure(
                    e_code,
                    e_msg,
                    status_code=503 if is_trans else (409 if req_res.status_code == 409 else 422),
                    transient=is_trans,
                )

    # ------------------------------------------------------------------
    # Step 2d: Short DB receipt write TX
    # ------------------------------------------------------------------
    if not any_side_effect_succeeded:
        if all_transient:
            raise ProposalExecutionError(
                status_code=503,
                code="transient_upstream_unavailable",
                message=first_error_msg or "Upstream service temporarily unavailable; please retry.",
                record_failed_receipt=False,
            )
        failed_result_dict: Optional[dict[str, Any]] = None
        if failed_groups:
            failed_result_dict = ProposalExecutionResultOut(
                summary=" ".join(summary_parts) or (first_error_msg or "Proposal execution failed."),
                failed_groups=failed_groups,
            ).model_dump(mode="json")
        err = ProposalExecutionError(
            status_code=first_error_status,
            code=first_error_code or "validation_failed",
            message=first_error_msg or "Proposal execution failed.",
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
            execution_result=failed_result_dict,
        )
        raise err

    result_out = ProposalExecutionResultOut(
        summary=" ".join(summary_parts) or "Changes applied.",
        delivered_groups=delivered_groups,
        failed_groups=failed_groups,
        affected_student_ids=affected_student_ids,
        closed_escalation_ids=closed_escalation_ids,
        closed_conflict_ids=closed_conflict_ids,
        knowledge_item_ids=knowledge_item_ids,
        handed_off_proposal_id=handed_off_proposal_id,
        applied_overrides=resolved_ov.applied_overrides,
    )
    async with session_maker() as session:
        db_now = (
            await session.execute(sa.select(sa.func.statement_timestamp()))
        ).scalar_one()
        receipt_id = uuid.uuid4()
        claimed_id = (
            await session.execute(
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
                    execution_result=result_out.model_dump(mode="json"),
                    error_code=None,
                    error_message=None,
                    ai_synced_at=None,
                    decided_at=db_now,
                )
                .on_conflict_do_nothing()
                .returning(AIApprovalReceipt.id)
            )
        ).scalar_one_or_none()
        await session.commit()

        if claimed_id is None:
            existing = (
                await session.exec(
                    select(AIApprovalReceipt).where(
                        AIApprovalReceipt.proposal_id == proposal_id,
                        AIApprovalReceipt.revision == revision,
                        AIApprovalReceipt.user_id == caller.id,
                    )
                )
            ).first()
            assert existing is not None
            session.expunge(existing)
            return _replay_existing_receipt_or_raise(
                existing=existing,
                variant=variant,
                overrides=resolved_ov.applied_overrides,
            )

        receipt_row = await session.get(AIApprovalReceipt, claimed_id)
        assert receipt_row is not None
        session.expunge(receipt_row)
        return ProposalExecutionOutcome(
            receipt=receipt_row,
            execution_result=result_out,
            idempotent_replay=False,
            post_commit_effects=[],
        )
