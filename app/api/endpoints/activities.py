"""
Activity management endpoints.
Allows presidents to create activities, add sessions, configure stamp rules, and publish.
Also includes student registration endpoints.
"""
from typing import Annotated, Optional
from datetime import datetime, timezone, timedelta
from fastapi import APIRouter, Depends, status, Query
from fastapi.params import Depends as DependsParam
from sqlmodel.ext.asyncio.session import AsyncSession
from sqlmodel import select
import redis.asyncio as redis
import json
from pydantic import BaseModel, Field

from app.ai.client import AIEngineClient
from app.ai.runtime import get_optional_ai_client
from app.api.dependencies.core import get_session, get_redis
from app.core.config import settings
from app.services.ai_assistant_service import notify_activity_updated
from app.services.registration_policy import require_advance_registration, withdrawal_deadline
from app.api.dependencies.auth import get_current_user, get_student_profile, get_current_student_id_from_token
from app.api.dependencies.activities import (
    ActivityPermissionVerifier,
    get_activity_verifier,
    is_activity_reviewer,
)
from app.models.user import User
from app.models.student import Student
from app.models.activity import Activity
from app.models.enums import (
    ActivityEntryMode,
    ActivityStatus,
    RegistrationMode,
    RegistrationStatus,
    UserRegistrationState,
    ActivityRegistrationState,
    UserType,
)
from app.schemas import registration
from app.services.activity_service import ActivityService
from app.services.activity_cluster_service import (
    build_activity_detail_response,
    create_role as cluster_create_role,
    enrich_activity_list_metadata,
    get_session_eligible_activity_ids,
    is_clustered_activity_id,
    link_role as cluster_link_role,
    list_cluster_roles,
    lock_cluster_activity,
    resolve_host_id,
    set_session_roles as cluster_set_session_roles,
    sync_cluster_redis_caches,
    unlink_role as cluster_unlink_role,
)
from app.services.ai_tools_service import PUBLIC_ACTIVITY_STATUSES
from app.services.permission_service import (
    POWER_ACTIVITY_CREATE,
    POWER_ACTIVITY_EDIT,
    POWER_ACTIVITY_PUBLISH,
    POWER_ACTIVITY_READ_INTERNAL,
    POWER_ATTENDANCE_READ_STATS,
    POWER_REGISTRATION_READ,
    POWER_REGISTRATION_REVIEW,
    PermissionService,
)
from app.services.scheduler_service import (
    cancel_priority_finalization,
    schedule_block_consumption,
    schedule_priority_finalization,
)
from app.services.registration_service import RegistrationService
from app.services.attendance_service import AttendanceService
from app.services.member_invite_service import MemberInviteService
from app.services.competition_service import CompetitionService
from app.services.block_service import BlockService
from app.schemas.competition import CompetitionResultItemResponse
from app.utils.datetime_utils import ensure_timezone_aware
from app.schemas.activity import (
    ActivityCreateRequest,
    ActivityRegistrationSettingsRequest,
    ActivityRoleCreateRequest,
    ActivityRoleLinkRequest,
    ActivityRolesListResponse,
    ActivityRoleUnlinkResponse,
    ActivitySessionCreateRequest,
    ActivitySessionUpdateRequest,
    ActivityUpdateRequest,
    RegistrationStatusActions,
    RegistrationStatusDeadlines,
    SessionRolesUpdateRequest,
    StampRuleCreateRequest,
    ActivityResponse,
    ActivitySessionResponse,
    StampRuleResponse,
    ActivityDetailResponse,
    StudentRegistrationStatusResponse,
    ActivityDetailWithStatusResponse,
    ActivityReviewersUpdateRequest,
)
from app.schemas.registration import (
    RegistrationApplicationRequest,
    QuestionnaireAnswersResponse,
    ApplicationReviewRequest,
    RegistrationResponse,
    RegistrationResultResponse,
    RegistrationQueuedResponse,
    RegistrationAtomicResponse,
    WithdrawResponse,
    LeaveWaitlistResponse,
    MyRegistrationsResponse,
    ActivityRegistrationsResponse,
    CancelRegistrationRequest,
    CancelRegistrationResponse,
    # Public participant view
    ActivityParticipantsResponse,
)
from app.schemas.attendance import (
    ActivityStampEligibilityResponse,
    AttendanceProgressResponse
)
from app.schemas.member_invite import (
    MemberInviteResponse,
    MemberInviteInfoResponse,
    MemberInviteRevokeResponse,
)
from app.exceptions import AuthorizationError, ConflictError, ValidationError, NotFoundError


router = APIRouter()


def _resolve_ai_client(ai_client: Optional[AIEngineClient]) -> Optional[AIEngineClient]:
    """Support both FastAPI DI injection and direct Python unit-test calls."""
    return None if isinstance(ai_client, DependsParam) else ai_client


async def _close_read_transaction(session: AsyncSession) -> None:
    """Release any autobegun read-only transaction before outbound AI Engine HTTP."""
    in_tx = getattr(session, "in_transaction", None)
    if callable(in_tx) and in_tx():
        if session.new or session.dirty or session.deleted:
            await session.rollback()
        else:
            await session.commit()

    
@router.get("", response_model=list[ActivityResponse])
async def list_activities(
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
    skip: int = Query(0, ge=0, description="Number of records to skip"),
    limit: int = Query(20, ge=1, le=100, description="Max number of records to return"),
    status: ActivityStatus = Query(ActivityStatus.PUBLISHED, description="Filter by activity status"),
    org_id: Optional[int] = Query(None, description="Filter by organization ID"),
    include_children: Optional[bool] = Query(
        None,
        description="Include child role activities. Defaults to false for public statuses and true for internal statuses.",
    ),
):
    """
    List activities with pagination and filtering.
    
    **Permission**:
    - Public statuses (`PUBLISHED`, `ACTIVE`, `COMPLETED`): any authenticated user
      (with `reviewer_emails` redacted unless caller holds `activity.read_internal`,
      `registration.read`, or is listed in `reviewer_emails`).
    - Non-public statuses (`DRAFT`, `CANCELLED`, `ARCHIVED`): requires `org_id`
      (unless `ADMIN`) and `activity.read_internal` on `org_id`.
    """
    is_public = status in PUBLIC_ACTIVITY_STATUSES
    if not is_public:
        if current_user.user_type != UserType.ADMIN:
            if org_id is None:
                raise AuthorizationError(
                    "org_id is required to view non-public activities."
                )
            await PermissionService.require(
                session,
                current_user,
                POWER_ACTIVITY_READ_INTERNAL,
                org_id=org_id,
                message="You do not have permission to view non-public activities for this organization.",
            )
        elif org_id is not None:
            await PermissionService.require(
                session,
                current_user,
                POWER_ACTIVITY_READ_INTERNAL,
                org_id=org_id,
                message="You do not have permission to view non-public activities for this organization.",
            )

    effective_include_children = (not is_public) if include_children is None else include_children

    activities = await ActivityService.list_activities(
        session=session,
        skip=skip,
        limit=limit,
        status=status,
        org_id=org_id,
        include_children=effective_include_children,
    )
    if not activities:
        return []

    authorized_orgs = await PermissionService.list_authorized_organizations(
        session, current_user
    )
    internal_visible_orgs = {
        o.org_id
        for o in authorized_orgs
        if POWER_ACTIVITY_READ_INTERNAL in o.powers
    }
    reviewer_visible_orgs = {
        o.org_id
        for o in authorized_orgs
        if POWER_ACTIVITY_READ_INTERNAL in o.powers or POWER_REGISTRATION_READ in o.powers
    }
    # Strictly filter related_roles to PUBLIC_ACTIVITY_STATUSES on public list queries
    # unless caller has activity.read_internal on that org (and even for public student browse,
    # non-organizers have empty internal_visible_orgs).
    metadata_by_id = await enrich_activity_list_metadata(
        session,
        activities,
        internal_org_ids=internal_visible_orgs,
        all_internal=(current_user.user_type == UserType.ADMIN),
    )

    responses: list[ActivityResponse] = []
    for act in activities:
        assert act.id is not None
        parent_summary, related_roles = metadata_by_id.get(act.id, (None, []))
        if is_public:
            # Public listing never leaks DRAFT/CANCELLED roles to viewers without activity.read_internal
            can_internal = (
                current_user.user_type == UserType.ADMIN
                or act.org_id in internal_visible_orgs
            )
            if not can_internal:
                related_roles = [r for r in related_roles if r.status in PUBLIC_ACTIVITY_STATUSES]
                if act.parent_activity_id is None and len(related_roles) <= 1:
                    related_roles = []
        resp = ActivityResponse.model_validate(act).model_copy(
            update={
                "parent_summary": parent_summary,
                "related_roles": related_roles,
            }
        )
        if is_public and (
            act.org_id not in reviewer_visible_orgs
            and not is_activity_reviewer(current_user, act)
        ):
            resp = resp.model_copy(update={"reviewer_emails": []})
        responses.append(resp)
    return responses


@router.post("", response_model=ActivityResponse, status_code=status.HTTP_201_CREATED)
async def create_activity(
    request: ActivityCreateRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    verifier: Annotated[ActivityPermissionVerifier, Depends(get_activity_verifier)],
    session: Annotated[AsyncSession, Depends(get_session)]
):
    """
    Create a new activity in DRAFT status.
    
    **Permission**: President or Admin
    
    Creates the activity container without sessions. Sessions must be added separately.
    """
    await verifier.verify_create_permission(request.org_id)

    activity = await ActivityService.create_activity(
        session=session,
        request=request,
        created_by_user_id=current_user.id
    )
    return activity


@router.patch("/{activity_id}", response_model=ActivityDetailResponse)
async def update_activity(
    activity_id: int,
    request: ActivityUpdateRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
    redis_client: Annotated[redis.Redis, Depends(get_redis)],
    ai_client: Optional[AIEngineClient] = Depends(get_optional_ai_client),
):
    """
    Update supported V2 configuration fields on a DRAFT, PUBLISHED, or ACTIVE activity.

    **Permission**: C6 `activity.edit` (Admin or active President of the owning organization)
    """
    activity_ref = await session.get(Activity, activity_id)
    if not activity_ref:
        raise NotFoundError(f"Activity with id {activity_id} not found")

    await PermissionService.require(
        session,
        current_user,
        POWER_ACTIVITY_EDIT,
        resource=activity_ref,
        message="You must be the President of the owning organization or an Admin to edit this activity.",
    )

    (
        updated,
        is_live_status,
        reg_close_changed,
        priority_changed,
        old_is_priority,
    ) = await ActivityService.update_activity(
        session=session,
        activity_id=activity_id,
        request=request,
    )

    detailed = await ActivityService.get_activity_with_details(
        session=session,
        activity_id=activity_id,
    )
    if not detailed:
        raise NotFoundError(f"Activity with id {activity_id} not found")
    response = await build_activity_detail_response(
        session, detailed, include_internal=True
    )

    if is_live_status:
        if (
            updated.is_priority_activity
            and (reg_close_changed or priority_changed)
            and updated.registration_close is not None
            and updated.priority_finalized_at is None
        ):
            schedule_priority_finalization(activity_id, updated.registration_close)
        elif old_is_priority and (
            not updated.is_priority_activity or updated.registration_close is None
        ):
            cancel_priority_finalization(activity_id)

        if (
            reg_close_changed
            and updated.registration_close is not None
            and updated.entry_mode != ActivityEntryMode.WALK_IN
        ):
            schedule_block_consumption(activity_id, updated.registration_close)

        await ActivityService.sync_live_activity_cache_after_update(
            session=session,
            redis_client=redis_client,
            activity=updated,
        )
        await _close_read_transaction(session)
        await notify_activity_updated(
            activity_id=activity_id,
            reason="activity_updated",
            ai_client=_resolve_ai_client(ai_client),
        )
    else:
        await sync_cluster_redis_caches(
            session, redis_client, resolve_host_id(updated)
        )

    return response


@router.post("/{activity_id}/sessions", response_model=ActivitySessionResponse, status_code=status.HTTP_201_CREATED)
async def add_session(
    activity_id: int,
    request: ActivitySessionCreateRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    verifier: Annotated[ActivityPermissionVerifier, Depends(get_activity_verifier)],
    session: Annotated[AsyncSession, Depends(get_session)],
    redis_client: Annotated[redis.Redis, Depends(get_redis)],
    ai_client: Optional[AIEngineClient] = Depends(get_optional_ai_client),
):
    """
    Add a session (specific date) to an activity.
    
    **Permission**: President or Admin (creator of activity)
    
    **Validation**:
    - Session date must be within activity's start/end range
    - Cannot add duplicate sessions on the same date
    """
    activity = await verifier.verify_power(activity_id, POWER_ACTIVITY_EDIT)

    activity_session = await ActivityService.add_session(
        session=session,
        activity_id=activity_id,
        request=request,
        activity=activity
    )
    
    # Invalidate Redis cache across entire cluster so students see updated sessions
    await sync_cluster_redis_caches(session, redis_client, activity_id)

    elig_ids = await get_session_eligible_activity_ids(session, activity_session)
    response = ActivitySessionResponse.model_validate(activity_session).model_copy(
        update={"eligible_activity_ids": elig_ids}
    )
    await _close_read_transaction(session)
    await notify_activity_updated(
        activity_id=activity_id,
        reason="session_added",
        ai_client=_resolve_ai_client(ai_client),
    )
    
    return response


@router.patch("/{activity_id}/sessions/{session_id}", response_model=ActivitySessionResponse)
async def update_session(
    activity_id: int,
    session_id: int,
    request: ActivitySessionUpdateRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    verifier: Annotated[ActivityPermissionVerifier, Depends(get_activity_verifier)],
    session: Annotated[AsyncSession, Depends(get_session)],
    redis_client: Annotated[redis.Redis, Depends(get_redis)],
    ai_client: Optional[AIEngineClient] = Depends(get_optional_ai_client),
):
    """
    Update an existing session.
    
    **Permission**: President or Admin (creator of activity)
    
    **Validation**:
    - Session must be in the future (cannot edit live or past sessions)
    - Session date must be within activity's start/end range
    - Cannot create duplicate sessions on the same date
    """
    await verifier.verify_power(activity_id, POWER_ACTIVITY_EDIT)

    activity_session = await ActivityService.update_session(
        session=session,
        activity_id=activity_id,
        session_id=session_id,
        request=request
    )
    
    # Invalidate Redis cache across entire cluster so students see updated sessions
    await sync_cluster_redis_caches(session, redis_client, activity_id)

    elig_ids = await get_session_eligible_activity_ids(session, activity_session)
    response = ActivitySessionResponse.model_validate(activity_session).model_copy(
        update={"eligible_activity_ids": elig_ids}
    )
    await _close_read_transaction(session)
    await notify_activity_updated(
        activity_id=activity_id,
        reason="session_updated",
        ai_client=_resolve_ai_client(ai_client),
    )
    
    return response


@router.delete("/{activity_id}/sessions/{session_id}", status_code=status.HTTP_200_OK)
async def delete_session(
    activity_id: int,
    session_id: int,
    current_user: Annotated[User, Depends(get_current_user)],
    verifier: Annotated[ActivityPermissionVerifier, Depends(get_activity_verifier)],
    session: Annotated[AsyncSession, Depends(get_session)],
    redis_client: Annotated[redis.Redis, Depends(get_redis)],
    ai_client: Optional[AIEngineClient] = Depends(get_optional_ai_client),
):
    """
    Delete a session from an activity.
    
    **Permission**: President or Admin (creator of activity)
    
    **Validation**:
    - Session must be in the future (cannot delete live or past sessions)
    """
    await verifier.verify_power(activity_id, POWER_ACTIVITY_EDIT)

    result = await ActivityService.delete_session(
        session=session,
        activity_id=activity_id,
        session_id=session_id
    )
    
    # Invalidate Redis cache across entire cluster so students see updated sessions
    await sync_cluster_redis_caches(session, redis_client, activity_id)

    await _close_read_transaction(session)
    await notify_activity_updated(
        activity_id=activity_id,
        reason="session_deleted",
        ai_client=_resolve_ai_client(ai_client),
    )
    
    return result


# =============================================================================
# RELATED ACTIVITIES / MULTI-ROLE MANAGEMENT ENDPOINTS (§10.2)
# =============================================================================


@router.post(
    "/{host_id}/roles",
    response_model=ActivityDetailResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a new linked child role under a Host activity",
)
async def create_activity_role(
    host_id: int,
    request: ActivityRoleCreateRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    verifier: Annotated[ActivityPermissionVerifier, Depends(get_activity_verifier)],
    session: Annotated[AsyncSession, Depends(get_session)],
    redis_client: Annotated[redis.Redis, Depends(get_redis)],
):
    """Create a linked child role activity in DRAFT under `host_id` (`activity.create` + `activity.edit`)."""
    host = await verifier.verify_power(host_id, POWER_ACTIVITY_EDIT)
    await verifier.verify_create_permission(host.org_id)

    return await cluster_create_role(
        session=session,
        redis_client=redis_client,
        host_id=host_id,
        request=request,
        created_by_user_id=current_user.id,
    )


@router.post(
    "/{host_id}/roles/link",
    response_model=ActivityDetailResponse,
    status_code=status.HTTP_200_OK,
    summary="Retroactively link an existing standalone activity as a role under a Host",
)
async def link_activity_role(
    host_id: int,
    request: ActivityRoleLinkRequest,
    verifier: Annotated[ActivityPermissionVerifier, Depends(get_activity_verifier)],
    session: Annotated[AsyncSession, Depends(get_session)],
    redis_client: Annotated[redis.Redis, Depends(get_redis)],
):
    """Retroactively link an existing standalone DRAFT/PUBLISHED activity under `host_id` (`activity.edit`)."""
    await verifier.verify_power(host_id, POWER_ACTIVITY_EDIT)

    return await cluster_link_role(
        session=session,
        redis_client=redis_client,
        host_id=host_id,
        request=request,
    )


@router.delete(
    "/{host_id}/roles/{child_id}/link",
    response_model=ActivityRoleUnlinkResponse,
    status_code=status.HTTP_200_OK,
    summary="Unlink a DRAFT child role from its Host activity",
)
async def unlink_activity_role(
    host_id: int,
    child_id: int,
    verifier: Annotated[ActivityPermissionVerifier, Depends(get_activity_verifier)],
    session: Annotated[AsyncSession, Depends(get_session)],
    redis_client: Annotated[redis.Redis, Depends(get_redis)],
):
    """Unlink a DRAFT child role with zero checks and zero registrations (`activity.edit`)."""
    await verifier.verify_power(host_id, POWER_ACTIVITY_EDIT)

    return await cluster_unlink_role(
        session=session,
        redis_client=redis_client,
        host_id=host_id,
        child_id=child_id,
    )


@router.get(
    "/{activity_id}/roles",
    response_model=ActivityRolesListResponse,
    status_code=status.HTTP_200_OK,
    summary="List all visible roles in an event cluster",
)
async def get_activity_roles(
    activity_id: int,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
):
    """List cluster roles (Host first, then children ASC). Filters to public statuses unless caller holds `activity.read_internal`."""
    activity = await session.get(Activity, activity_id)
    if not activity:
        raise NotFoundError(f"Activity with id {activity_id} not found")
    can_read_internal = await PermissionService.can(
        session,
        current_user,
        POWER_ACTIVITY_READ_INTERNAL,
        resource=activity,
    )
    return await list_cluster_roles(
        session=session,
        activity_id=activity_id,
        include_internal=can_read_internal,
    )


@router.put(
    "/{host_id}/sessions/{session_id}/roles",
    response_model=ActivitySessionResponse,
    status_code=status.HTTP_200_OK,
    summary="Update per-session role eligibility on a Host session",
)
async def update_session_roles(
    host_id: int,
    session_id: int,
    request: SessionRolesUpdateRequest,
    verifier: Annotated[ActivityPermissionVerifier, Depends(get_activity_verifier)],
    session: Annotated[AsyncSession, Depends(get_session)],
    redis_client: Annotated[redis.Redis, Depends(get_redis)],
):
    """Set `applies_to_all_roles` and explicit `activity_ids` on a Host session (`activity.edit`)."""
    await verifier.verify_power(host_id, POWER_ACTIVITY_EDIT)

    return await cluster_set_session_roles(
        session=session,
        redis_client=redis_client,
        host_id=host_id,
        session_id=session_id,
        request=request,
    )


@router.post("/{activity_id}/stamp-rules", response_model=StampRuleResponse, status_code=status.HTTP_201_CREATED)
async def add_stamp_rule(
    activity_id: int,
    request: StampRuleCreateRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    verifier: Annotated[ActivityPermissionVerifier, Depends(get_activity_verifier)],
    session: Annotated[AsyncSession, Depends(get_session)],
    ai_client: Optional[AIEngineClient] = Depends(get_optional_ai_client),
):
    """
    Add a stamp rule to an activity.
    
    **Permission**: President or Admin (creator of activity)
    
    Stamp rules define how students earn stamps (e.g., attend 2 out of 3 sessions).
    
    **Rule Types**:
    - `SESSION_RANGE`: Student must attend X sessions within a range (requires from/to/required_sessions)
    - `ALL_SESSIONS`: Student must attend all sessions
    - `PER_SESSION`: One stamp per session attended
    - `MANUAL`: President manually issues stamps
    """
    activity = await verifier.verify_modification_permission(activity_id)
    if activity.parent_activity_id is not None:
        raise ValidationError("Stamp rules are not supported on linked child role activities.")

    stamp_rule = await ActivityService.add_stamp_rule(
        session=session,
        activity_id=activity_id,
        request=request,
        activity=activity
    )

    response = StampRuleResponse.model_validate(stamp_rule)
    await _close_read_transaction(session)
    await notify_activity_updated(
        activity_id=activity_id,
        reason="stamp_rule_added",
        ai_client=_resolve_ai_client(ai_client),
    )
    return response


@router.patch("/{activity_id}/reviewers", response_model=ActivityDetailResponse)
async def update_activity_reviewers(
    activity_id: int,
    request: ActivityReviewersUpdateRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    verifier: Annotated[ActivityPermissionVerifier, Depends(get_activity_verifier)],
    session: Annotated[AsyncSession, Depends(get_session)],
    redis_client: Annotated[redis.Redis, Depends(get_redis)]
):
    """
    Update the list of emails allowed to review applications and manage attendance.
    
    **Permission**: President or Admin (owner of activity)
    """
    await verifier.verify_power(activity_id, POWER_ACTIVITY_EDIT)

    _, activity, _ = await lock_cluster_activity(session, activity_id)
    require_advance_registration(activity.entry_mode)
    activity.reviewer_emails = request.reviewer_emails
    activity.updated_at = datetime.now(timezone.utc)
    session.add(activity)
    await session.flush()
    from app.services.scheduled_action_service import (
        reconcile_scheduled_actions_for_activity_tx,
    )
    await reconcile_scheduled_actions_for_activity_tx(
        session,
        activity_id,
        event_kind="reviewers_updated",
    )
    await session.commit()
    await session.refresh(activity)

    # Sync cache if activity is already published
    if activity.status == ActivityStatus.PUBLISHED:
        await ActivityService.warm_activity_cache(
            session=session,
            redis_client=redis_client,
            activity_id=activity.id
        )

    detailed = await ActivityService.get_activity_with_details(
        session=session, activity_id=activity_id
    )
    if not detailed:
        raise NotFoundError(f"Activity with id {activity_id} not found")
    return await build_activity_detail_response(session, detailed, include_internal=True)


@router.patch("/{activity_id}/publish", response_model=ActivityResponse)
@router.post("/{activity_id}/publish", response_model=ActivityResponse)
async def publish_activity(
    activity_id: int,
    current_user: Annotated[User, Depends(get_current_user)],
    verifier: Annotated[ActivityPermissionVerifier, Depends(get_activity_verifier)],
    session: Annotated[AsyncSession, Depends(get_session)],
    redis_client: Annotated[redis.Redis, Depends(get_redis)],
    publish_children: bool = Query(
        False,
        description="When publishing a Host activity, also publish all valid DRAFT child roles.",
    ),
    notify_students: Optional[bool] = Query(
        None,
        description="Whether to broadcast a global publish push (defaults true for Host/standalone, false for child roles).",
    ),
    ai_client: Optional[AIEngineClient] = Depends(get_optional_ai_client),
):
    """
    Publish an activity, making it visible to students.
    Supports both PATCH (legacy) and POST (§10.3) with optional `publish_children` and `notify_students`.
    """
    activity = await verifier.verify_power(activity_id, POWER_ACTIVITY_PUBLISH)

    activity = await ActivityService.publish_activity(
        session=session,
        redis_client=redis_client,
        activity_id=activity_id,
        activity=activity,
        publish_children=publish_children,
        notify_students=notify_students,
    )

    metadata_by_id = await enrich_activity_list_metadata(
        session,
        [activity],
        all_internal=True,
    )
    parent_summary, related_roles = (
        metadata_by_id.get(activity.id, (None, [])) if activity.id is not None else (None, [])
    )
    response = ActivityResponse.model_validate(activity).model_copy(
        update={
            "parent_summary": parent_summary,
            "related_roles": related_roles,
        }
    )
    await _close_read_transaction(session)
    await notify_activity_updated(
        activity_id=activity_id,
        reason="activity_published",
        ai_client=_resolve_ai_client(ai_client),
    )
    return response


@router.get("/{activity_id}", response_model=ActivityDetailResponse)
async def get_activity(
    activity_id: int,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)]
):
    """
    Get activity details with sessions and stamp rules.
    
    **Permission**:
    - Public statuses (`PUBLISHED`, `ACTIVE`, `COMPLETED`): any authenticated user
      (with `reviewer_emails` redacted unless caller holds `activity.read_internal`,
      `registration.read`, or is listed in `reviewer_emails`).
    - Non-public statuses (`DRAFT`, `CANCELLED`, `ARCHIVED`): requires
      `activity.read_internal` on the activity.
    """
    activity = await ActivityService.get_activity_with_details(
        session=session,
        activity_id=activity_id
    )
    
    if not activity:
        raise NotFoundError(f"Activity with id {activity_id} not found")

    can_read_internal = await PermissionService.can(
        session,
        current_user,
        POWER_ACTIVITY_READ_INTERNAL,
        resource=activity,
    )
    if activity.status not in PUBLIC_ACTIVITY_STATUSES and not can_read_internal:
        raise AuthorizationError("You do not have permission to view this activity.")

    response = await build_activity_detail_response(
        session, activity, include_internal=can_read_internal
    )
    can_see_reviewers = (
        can_read_internal
        or await PermissionService.can(
            session,
            current_user,
            POWER_REGISTRATION_READ,
            resource=activity,
        )
        or is_activity_reviewer(current_user, activity)
    )
    if not can_see_reviewers:
        response = response.model_copy(update={"reviewer_emails": []})
    return response


@router.get(
    "/{activity_id}/for-student",
    response_model=ActivityDetailWithStatusResponse,
    summary="Get activity details with student's registration status"
)
async def get_activity_for_student(
    activity_id: int,
    student_id: Annotated[int, Depends(get_current_student_id_from_token)],
    session: Annotated[AsyncSession, Depends(get_session)],
    redis_client: Annotated[redis.Redis, Depends(get_redis)]
):
    """
    Get activity details along with the current student's registration status.
    """
    modes = (await session.exec(
        select(
            Activity.registration_mode,
            Activity.entry_mode,
            Activity.parent_activity_id,
        ).where(Activity.id == activity_id)
    )).first()
    if modes is None:
        raise NotFoundError(f"Activity with id {activity_id} not found")

    is_clustered = (
        modes.parent_activity_id is not None
        or await is_clustered_activity_id(session, activity_id)
        or (await redis_client.scard(f"cluster:{activity_id}:members")) > 1
    )
    if modes.registration_mode == "TEAM" or modes.entry_mode == ActivityEntryMode.WALK_IN:
        activity = await ActivityService.get_activity_with_details(session, activity_id)
        if not activity:
            raise NotFoundError(f"Activity with id {activity_id} not found")
        detail = await build_activity_detail_response(session, activity, include_internal=False)
        response = detail.model_dump()
        reg_status = await ActivityService.get_student_registration_status(
            session, activity_id, student_id, activity, redis_client=redis_client
        )
        block_reason = await BlockService.get_block_reason(
            session, redis_client, activity.org_id, student_id
        )
        BlockService.apply_block_to_status(reg_status, block_reason)
        response["registration_status"] = reg_status
        return response

    now = datetime.now(timezone.utc)

    # ---------------------------------------------------------
    # PHASE 1: Try Optimized Redis-First Path (Standalone INDIVIDUAL only)
    # Clustered activities always use authoritative DB Phase 2 for fresh
    # related_roles[], eligible Host sessions, and other_active_role status.
    # ---------------------------------------------------------
    warmed = None if is_clustered else await redis_client.get(f"activity:{activity_id}:warmed")
    
    if not is_clustered and not warmed:
        # Cache Miss: Auto-warm the cache (Read-Through)
        # This ensures high performance even if keys expired or were flushed
        activity = await ActivityService.get_activity_with_details(session, activity_id)
        if activity and activity.status == ActivityStatus.PUBLISHED:
            await ActivityService.warm_activity_cache(session, redis_client, activity_id)
            warmed = "1" # Flag as warmed for this request
    
    if not is_clustered and warmed == "1":
        details_json = await redis_client.get(f"activity:{activity_id}:details")
        
        if details_json:
            activity_data = json.loads(details_json)
            
            # If the activity requires an application, we MUST go to the DB (Phase 2),
            # because applications and reviews are not tracked in the high-speed Redis hash.
            if (activity_data.get("requires_approval", False) or (
                (activity_data.get("priority_departments") or activity_data.get("priority_academic_levels"))
                and activity_data.get("registration_close")
                and ensure_timezone_aware(datetime.fromisoformat(activity_data["registration_close"])) < now
            )):
                pass # Skip the Redis Fast Path, fall through to Phase 2
            else:
                participants_key = f"activity:{activity_id}:participants"
                
                # Check if student is in the participants hash
                receipt_json = await redis_client.hget(participants_key, str(student_id))
                
                if not receipt_json:
                    # FAST PATH: Student is definitely NOT registered.
                    # We can calculate the status using cached details and count.
                    count_val = await redis_client.get(f"activity:{activity_id}:count")
                    current_count = int(count_val) if count_val else 0
                    
                    # Mock activity-like object for status calculation
                    max_p = activity_data["max_participants"]
                    wl_max = activity_data["waitlist_max"]
                    reg_close_str = activity_data["registration_close"]
                    reg_close = datetime.fromisoformat(reg_close_str) if reg_close_str else None
                    reg_open_str = activity_data["registration_open"]
                    reg_open = datetime.fromisoformat(reg_open_str) if reg_open_str else None
                    
                    # Check if waitlist is enabled (from activity details)
                    has_waitlist = activity_data.get("has_waitlist", False)
                    
                    # Determine activity state
                    if reg_open and now < ensure_timezone_aware(reg_open):
                        activity_state = ActivityRegistrationState.REGISTRATION_NOT_STARTED
                    elif reg_close and now > ensure_timezone_aware(reg_close):
                        activity_state = ActivityRegistrationState.REGISTRATION_CLOSED
                    elif activity_data.get("priority_departments") or activity_data.get("priority_academic_levels"):
                        activity_state = ActivityRegistrationState.REGISTRATION_OPEN
                    elif max_p is not None and current_count >= max_p:
                        # Capacity is full - check if waitlist is available
                        if not has_waitlist:
                            # Waitlist disabled - no action possible
                            activity_state = ActivityRegistrationState.WAITLIST_FULL
                        elif wl_max is None: # Unlimited waitlist
                            activity_state = ActivityRegistrationState.CAPACITY_FULL
                        else:
                            if current_count < (max_p + wl_max):
                                activity_state = ActivityRegistrationState.CAPACITY_FULL
                            else:
                                activity_state = ActivityRegistrationState.WAITLIST_FULL
                    else:
                        activity_state = ActivityRegistrationState.REGISTRATION_OPEN
                    
                    # Calculate actions (simplified for Not Registered)
                    # Only can_register if it is explicitly OPEN
                    can_register = activity_state == ActivityRegistrationState.REGISTRATION_OPEN
                    can_join_waitlist = activity_state == ActivityRegistrationState.CAPACITY_FULL
                    
                    # Priority activity fields
                    priority_departments = activity_data.get("priority_departments", [])
                    is_priority_activity = bool(priority_departments or activity_data.get("priority_academic_levels"))
                    final_position_at = (
                        datetime.fromisoformat(reg_close_str) + timedelta(seconds=60)
                        if is_priority_activity and reg_close_str 
                        else None
                    )
                    
                    # Org block: display side. Forces register/apply/waitlist off.
                    block_reason = await BlockService.get_block_reason(
                        session, redis_client, activity_data["org_id"], student_id
                    )
                    
                    status_response = StudentRegistrationStatusResponse(
                        user_state=UserRegistrationState.NOT_REGISTERED,
                        activity_state=activity_state,
                        actions=RegistrationStatusActions(
                            can_register=can_register,
                            can_apply=activity_data.get("requires_approval", False) and can_register,
                            can_view_application=False,
                            can_join_waitlist=can_join_waitlist,
                            can_withdraw=False,
                            can_leave_waitlist=False
                        ),
                        deadlines=RegistrationStatusDeadlines(withdrawal_deadline=None),
                        is_pending=False,
                        waitlist_position=None,
                        is_priority_activity=is_priority_activity,
                        is_student_priority=False,  # Will be determined at registration time
                        final_position_at=final_position_at,
                        block_reason=block_reason
                    )
                    BlockService.apply_block_to_status(status_response, block_reason)
                    
                    # Build final response from cached data
                    # We skip ActivityDetailResponse.model_validate to avoid complex Relationship parsing
                    activity_data["registration_status"] = status_response
                    return activity_data

    # ---------------------------------------------------------
    # PHASE 2: Authority DB Path (Synced/Pending/Cold Cache)
    # ---------------------------------------------------------
    # Fetch activity with details
    activity = await ActivityService.get_activity_with_details(
        session=session,
        activity_id=activity_id
    )
    
    if not activity:
        raise NotFoundError(f"Activity with id {activity_id} not found")
    
    # Get student's registration status from DB
    registration_status_response = await ActivityService.get_student_registration_status(
        session=session,
        activity_id=activity_id,
        student_id=student_id,
        activity=activity,
        redis_client=redis_client,
    )
    
    # Decide whether to honor Redis receipts.
    # For priority activities after registration close, the DB is the authority.
    is_priority_activity = activity.is_priority_activity
    registration_closed = (
        activity.registration_close is not None and
        ensure_timezone_aware(activity.registration_close) < now
    )
    skip_redis_override = (
        (is_priority_activity and registration_closed)
        or activity.status not in (ActivityStatus.PUBLISHED, ActivityStatus.ACTIVE)
        or registration_status_response.cancelled_from_event
        or activity.entry_mode == ActivityEntryMode.WALK_IN
        or activity.registration_mode == "TEAM"
    )
    
    if not skip_redis_override:
        # Check for Redis Receipt (Override DB if Redis is more recent)
        receipt_json = await redis_client.hget(f"activity:{activity_id}:participants", str(student_id))
        
        if receipt_json:
            receipt = json.loads(receipt_json)
            status = receipt["status"]
            
            # 1. Map Redis Status to User State
            redis_user_state = UserRegistrationState.NOT_REGISTERED
            if status == "REGISTERED":
                redis_user_state = UserRegistrationState.REGISTERED
            elif status == "PENDING_PRIORITY":
                redis_user_state = UserRegistrationState.PENDING_PRIORITY
            elif status == "NOT_SELECTED":
                redis_user_state = UserRegistrationState.NOT_SELECTED
            elif status == "WAITLIST":
                redis_user_state = UserRegistrationState.WAITLISTED
            elif status == "WITHDRAWN" or status == "CANCELLED":
                redis_user_state = UserRegistrationState.PREVIOUSLY_WITHDRAWN
            elif status == "LEFT_WAITLIST":
                redis_user_state = UserRegistrationState.PREVIOUSLY_LEFT_WAITLIST
                
            # 2. Determine if truly PENDING (Redis truth != DB truth)
            is_truly_pending = redis_user_state != registration_status_response.user_state
            
            # 3. Apply Overrides
            if is_truly_pending:
                registration_status_response.user_state = redis_user_state
                registration_status_response.is_pending = True
                registration_status_response.is_student_priority = receipt.get("is_priority", False)
                registration_status_response.is_student_level_priority = receipt.get("is_level_priority", False)
                
                # Map waitlist position from ticket number during burst
                if status == "WAITLIST" and activity.max_participants is not None:
                    registration_status_response.waitlist_position = receipt["ticket_number"] - activity.max_participants
        
        # 4. Enable Fast Path Actions (with deadline check)
        # If the state (either from DB or Redis override) is REGISTERED/WAITLISTED,
        # we ensure the user can actually use the withdrawal/leave actions.
        # CRITICAL: Must check deadline before allowing actions!
        within_deadline = True
        if activity.start_date:
            start_date = ensure_timezone_aware(activity.start_date)
            if start_date:  # Type guard for Optional return
                deadline = withdrawal_deadline(start_date)
                within_deadline = datetime.now(timezone.utc) < deadline
        
        if registration_status_response.user_state in (UserRegistrationState.REGISTERED, UserRegistrationState.PENDING_PRIORITY):
            registration_status_response.actions.can_withdraw = within_deadline
            registration_status_response.actions.can_register = False
        elif registration_status_response.user_state == UserRegistrationState.WAITLISTED:
            registration_status_response.actions.can_leave_waitlist = within_deadline
            registration_status_response.actions.can_join_waitlist = False
    
    # Org block: display side (same helper as the Redis fast path).
    # Runs last so it also covers requires_approval activities and Redis overrides.
    block_reason = await BlockService.get_block_reason(
        session, redis_client, activity.org_id, student_id
    )
    BlockService.apply_block_to_status(registration_status_response, block_reason)
    
    # Build response (using canonical cluster enrichment for Host/Child deep links)
    detail_resp = await build_activity_detail_response(
        session, activity, include_internal=False
    )
    activity_dict = detail_resp.model_dump()
    activity_dict["registration_status"] = registration_status_response
    
    return activity_dict


# =============================================================================
# REGISTRATION ENDPOINTS (Student)
# =============================================================================

@router.get(
    "/{activity_id}/my-application",
    response_model=RegistrationResponse,
    summary="Get the student's submitted application and status for an activity"
)
async def get_my_application(
    activity_id: int,
    student_id: Annotated[int, Depends(get_current_student_id_from_token)],
    session: Annotated[AsyncSession, Depends(get_session)]
):
    """
    Retrieve the current student's registration/application details for an activity.
    Includes questionnaire answers and president's review notes (if any).
    
    **Permission**: Student only
    """
    from app.services.registration_service import RegistrationService
    app_data = await RegistrationService.get_application(
        session=session,
        activity_id=activity_id,
        student_id=student_id
    )
    if not app_data:
        from app.exceptions import NotFoundError
        raise NotFoundError("Application not found.")
    return app_data

@router.post(
    "/{activity_id}/register-application",
    response_model=RegistrationResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Submit a questionnaire application for an activity"
)
async def register_application(
    activity_id: int,
    request: RegistrationApplicationRequest,
    student_id: Annotated[int, Depends(get_current_student_id_from_token)],
    session: Annotated[AsyncSession, Depends(get_session)]
):
    """
    Submit a registration application with answers to the questionnaire.
    
    **Permission**: Student only (Valid JWT with student_id required)
    """
    return await RegistrationService.register_application(
        session=session,
        activity_id=activity_id,
        student_id=student_id,
        request=request
    )


@router.get(
    "/{activity_id}/registration/questionnaire",
    response_model=QuestionnaireAnswersResponse,
    summary="Get questionnaire answers for an activity registration"
)
async def get_registration_questionnaire(
    activity_id: int,
    student_id: Annotated[int, Depends(get_current_student_id_from_token)],
    session: Annotated[AsyncSession, Depends(get_session)]
):
    """
    Retrieve the submitted questionnaire answers for a specific activity.
    
    **Permission**: Student only
    """
    answers = await RegistrationService.get_student_questionnaire_answers(
        session=session,
        activity_id=activity_id,
        student_id=student_id
    )
    return QuestionnaireAnswersResponse(questionnaire_answers=answers)


@router.put(
    "/{activity_id}/registration/questionnaire",
    response_model=QuestionnaireAnswersResponse,
    summary="Update questionnaire answers for an activity registration"
)
async def update_registration_questionnaire(
    activity_id: int,
    request: RegistrationApplicationRequest,
    student_id: Annotated[int, Depends(get_current_student_id_from_token)],
    session: Annotated[AsyncSession, Depends(get_session)]
):
    """
    Update the submitted questionnaire answers for a specific activity.
    
    **Permission**: Student only
    """
    answers = await RegistrationService.update_student_questionnaire_answers(
        session=session,
        activity_id=activity_id,
        student_id=student_id,
        answers=request.questionnaire_answers
    )
    return QuestionnaireAnswersResponse(questionnaire_answers=answers)


@router.post(
    "/{activity_id}/register",
    response_model=RegistrationAtomicResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Register for an activity (Atomic)"
)
async def register_for_activity(
    activity_id: int,
    student_id: Annotated[int, Depends(get_current_student_id_from_token)],
    redis_client: Annotated[redis.Redis, Depends(get_redis)],
    session: Annotated[AsyncSession, Depends(get_session)],
    invite: Optional[str] = Query(
        None, 
        description="Optional member invite token for priority registration. "
                    "Only org members can use this link."
    )
):
    """
    Register for an activity using high-concurrency atomic logic.
    
    **Permission**: Student only (Valid JWT with student_id required)
    
    This endpoint relies on pre-configured competition profiles if the activity 
    requires a specific platform handle. Set profiles via /me/competition-profiles.
    
    **Mechanism**:
    1. **Identity (0ms):** Extracts student_id from JWT (CPU only).
    2. **Config (1ms):** Fetches activity limits from Redis.
    3. **Atomic Logic (2ms):** Lua script handles capacity, idempotency, and status.
    4. **Persistence:** Pushed to Redis Stream for background worker.
    
    **Member Invite Link** (Optional):
    - If `invite` query parameter is provided, validates that:
      - The token matches the activity's current invite token
      - The student is an active member of the organizing group
    - Valid invite usage grants priority during position finalization
    - Non-members attempting to use the invite link will be blocked
    
    **Note**: When using invite link, a DB query is required for membership validation.
    Normal registration (no invite) maintains the zero-DB guarantee.
    """
    return await RegistrationService.register_atomic(
        redis_client=redis_client,
        activity_id=activity_id,
        student_id=student_id,
        session=session,
        invite_token=invite
    )


@router.post(
    "/{activity_id}/withdraw",
    response_model=WithdrawResponse,
    summary="Withdraw from an activity"
)
async def withdraw_from_activity(
    activity_id: int,
    student: Annotated[Student, Depends(get_student_profile)],
    session: Annotated[AsyncSession, Depends(get_session)],
    redis_client: Annotated[redis.Redis, Depends(get_redis)]
):
    """
    Withdraw the current student's registration from an activity.
    
    **Permission**: Student only
    
    **Business Rules**:
    - Must have an active registration (REGISTERED status)
    - Cannot re-register after withdrawal
    - If waitlist exists, next person will be automatically promoted
    """
    assert student.id is not None, "Student must have an ID"
    
    return await RegistrationService.withdraw_registration(
        session=session,
        redis_client=redis_client,
        activity_id=activity_id,
        student_id=student.id
    )


@router.post(
    "/{activity_id}/waitlist/leave",
    response_model=LeaveWaitlistResponse,
    summary="Leave the waitlist"
)
async def leave_waitlist(
    activity_id: int,
    student: Annotated[Student, Depends(get_student_profile)],
    session: Annotated[AsyncSession, Depends(get_session)],
    redis_client: Annotated[redis.Redis, Depends(get_redis)]
):
    """
    Remove the current student from the waitlist.
    
    **Permission**: Student only
    
    **Business Rules**:
    - Must be currently on the waitlist (WAITING status)
    - Must be before the "Lockdown Time" (when waitlist expires)
    """
    assert student.id is not None, "Student must have an ID"
    
    return await RegistrationService.leave_waitlist(
        session=session,
        redis_client=redis_client,
        activity_id=activity_id,
        student_id=student.id
    )


# =============================================================================
# REGISTRATION MANAGEMENT (President/Admin)
# =============================================================================

@router.get(
    "/{activity_id}/registrations",
    response_model=ActivityRegistrationsResponse,
    summary="List activity registrations"
)
async def list_activity_registrations(
    activity_id: int,
    current_user: Annotated[User, Depends(get_current_user)],
    verifier: Annotated[ActivityPermissionVerifier, Depends(get_activity_verifier)],
    session: Annotated[AsyncSession, Depends(get_session)],
    status_filter: Optional[RegistrationStatus] = Query(
        None, 
        alias="status",
        description="Filter by registration status"
    )
):
    """
    List all registrations and waitlist entries for an activity.
    
    **Permission**: President or Admin (activity owner) or an assigned Reviewer
    
    Returns registration details including student information,
    counts, and available spots.
    """
    # Verify caller holds `registration.read` OR is listed in `reviewer_emails`
    await verifier.verify_power(
        activity_id,
        POWER_REGISTRATION_READ,
        allow_reviewer=True,
        message="You do not have permission to view registrations for this activity.",
    )
    
    registrations =  await RegistrationService.get_activity_registrations(
        session=session,
        activity_id=activity_id,
        status_filter=status_filter
    )
    return registrations


@router.post(
    "/{activity_id}/registrations/{registration_id}/review",
    response_model=RegistrationResponse,
    summary="Review a pending registration application"
)
async def review_application(
    activity_id: int,
    registration_id: int,
    request: ApplicationReviewRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    verifier: Annotated[ActivityPermissionVerifier, Depends(get_activity_verifier)],
    session: Annotated[AsyncSession, Depends(get_session)]
):
    """
    Approve or reject a pending registration application for a student.
    
    **Permission**: President or Admin (activity creator) or an assigned Reviewer
    """
    await verifier.verify_power(
        activity_id,
        POWER_REGISTRATION_REVIEW,
        allow_reviewer=True,
        message="You do not have permission to review applications for this activity.",
    )

    return await RegistrationService.review_application(
        session=session,
        activity_id=activity_id,
        registration_id=registration_id,
        reviewer_id=current_user.id,
        request=request
    )


# =============================================================================
# PUBLIC PARTICIPANT VIEW (FOR ANY AUTHENTICATED USER)
# =============================================================================

@router.get(
    "/{activity_id}/participants",
    response_model=ActivityParticipantsResponse,
    summary="View activity participants (public)"
)
async def get_activity_participants(
    activity_id: int,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)]
):
    """
    Get public participant list for an activity.
    
    **Permission**: Any authenticated user (students, presidents, admins)
    
    This is the student-facing view of who's attending an activity.
    Returns minimal data for privacy:
    - Participant names and departments only
    - Waitlist with positions (for transparency during testing phase)
    
    **Note**: This is different from the president's `/registrations` endpoint:
    - No sensitive data (student IDs, timestamps, withdrawn students)
    - Accessible by ALL authenticated users, not just activity owners
    
    Use case: Students want to see "who's attending" before deciding to register.
    """
    participants = await RegistrationService.get_activity_participants(
        session=session,
        activity_id=activity_id
    )
    return participants


# =============================================================================
# REGISTRATION MANAGEMENT (PRESIDENT/ADMIN ONLY)
# =============================================================================

@router.post(
    "/{activity_id}/registrations/{student_id}/cancel",
    response_model=CancelRegistrationResponse,
    summary="Cancel a student's registration"
)
async def cancel_student_registration(
    activity_id: int,
    student_id: int,
    request: CancelRegistrationRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    verifier: Annotated[ActivityPermissionVerifier, Depends(get_activity_verifier)],
    session: Annotated[AsyncSession, Depends(get_session)],
    redis_client: Annotated[redis.Redis, Depends(get_redis)]
):
    """
    Cancel a student's registration (by president/admin).
    
    **Permission**: President or Admin (activity owner)
    
    **Business Rules**:
    - Student must have an active registration
    - Reason is required
    - If waitlist exists, next person will be automatically promoted
    """
    # Verify the user has permission to manage this activity's registrations
    await verifier.verify_modification_permission(activity_id)
    
    return await RegistrationService.cancel_registration(
        session=session,
        redis_client=redis_client,
        activity_id=activity_id,
        student_id=student_id,
        cancelled_by_user_id=current_user.id,
        reason=request.reason
    )


# =============================================================================
# Stamp Eligibility Endpoints (President/Admin)
# =============================================================================

@router.get(
    "/{activity_id}/stamp-eligibility",
    response_model=ActivityStampEligibilityResponse,
    summary="Get stamp eligibility overview for all students"
)
async def get_activity_stamp_eligibility(
    activity_id: int,
    verifier: Annotated[ActivityPermissionVerifier, Depends(get_activity_verifier)],
    session: Annotated[AsyncSession, Depends(get_session)]
):
    """
    Get comprehensive stamp eligibility data for an activity.
    
    **Permission**: President or Admin (activity owner)
    
    **Returns**:
    - All stamp rules configured
    - Per-student eligibility evaluation (which rules each student meets)
    - Deduplication: students get max 1 general stamp (first created eligible rule)
      + per-session stamps (one per session attended)
    - Summary statistics (issued/pending counts)
    
    **Use Case**:
    Presidents review this page to:
    - See who is eligible for stamps
    - Bulk-issue pending stamps
    - Verify attendance before issuing
    """
    # Verify permission (will raise if not authorized)
    await verifier.verify_modification_permission(activity_id)
    
    return await AttendanceService.get_activity_stamp_eligibility(
        session=session,
        activity_id=activity_id
    )


@router.get(
    "/{activity_id}/progress",
    response_model=AttendanceProgressResponse,
    summary="View attendance progress"
)
async def get_attendance_progress(
    activity_id: int,
    student: Annotated[Student, Depends(get_student_profile)],
    session: Annotated[AsyncSession, Depends(get_session)]
):
    """
    View your attendance progress for an activity.
    
    **Permission**: Student registered for this activity
    
    Shows:
    - Per-session attendance (windows attended vs total)
    - Per-window scan status with timestamps
    - Overall summary (completed sessions, total windows attended)
    """
    assert student.id is not None, "Student must have an ID"
    
    progress = await AttendanceService.get_student_attendance_progress(
        session=session,
        student_id=student.id,
        activity_id=activity_id
    )
    
    attendance_progress = AttendanceProgressResponse(**progress)
    return attendance_progress


@router.get(
    "/{activity_id}/students/{student_id}/progress",
    response_model=AttendanceProgressResponse,
    summary="View a student's attendance progress (President/Admin)"
)
async def get_student_progress_by_id(
    activity_id: int,
    student_id: int,
    verifier: Annotated[ActivityPermissionVerifier, Depends(get_activity_verifier)],
    session: Annotated[AsyncSession, Depends(get_session)]
):
    """
    View any registered student's attendance progress for an activity.
    
    **Permission**: President or Admin (activity owner)
    
    Same data as the student's own `/progress` endpoint, but served for an
    arbitrary registered student. Use the `/registrations` list to find a
    student by name or university ID, then call this with their student ID.
    """
    await verifier.verify_power(activity_id, POWER_ATTENDANCE_READ_STATS)
    
    progress = await AttendanceService.get_student_attendance_progress(
        session=session,
        student_id=student_id,
        activity_id=activity_id
    )
    return AttendanceProgressResponse(**progress)


@router.get(
    "/{activity_id}/my-competition-result",
    response_model=Optional[CompetitionResultItemResponse],
    summary="View your competition result"
)
async def get_my_competition_result(
    activity_id: int,
    student: Annotated[Student, Depends(get_student_profile)],
    session: Annotated[AsyncSession, Depends(get_session)]
):
    """
    Get your competition result for this activity.
    
    **Permission**: Student
    
    Returns null if no result has been imported for you yet, or if the activity is not a competition.
    """
    assert student.id is not None, "Student must have an ID"
    
    return await CompetitionService.get_student_competition_result(
        session=session,
        activity_id=activity_id,
        student_id=student.id
    )


# =============================================================================
# Member Invite Link Endpoints (President/Admin)
# =============================================================================

@router.post(
    "/{activity_id}/member-invite",
    response_model=MemberInviteResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Generate member invite link"
)
async def generate_member_invite(
    activity_id: int,
    current_user: Annotated[User, Depends(get_current_user)],
    verifier: Annotated[ActivityPermissionVerifier, Depends(get_activity_verifier)],
    session: Annotated[AsyncSession, Depends(get_session)]
):
    """
    Generate or regenerate a secret invite link for organization members.
    
    **Permission**: President or Admin (activity owner)
    
    **Business Rules**:
    - Activity must be in PUBLISHED status
    - Registration must still be open
    - Generating a new link invalidates any previous link
    
    **Use Case**:
    Presidents share this link with their organization members.
    When members use the link to register, they receive a +1000 priority boost,
    effectively placing them ahead of non-members in the registration queue.
    """
    activity = await verifier.verify_modification_permission(activity_id)
    
    return await MemberInviteService.generate_invite_token(
        session=session,
        activity=activity
    )


@router.get(
    "/{activity_id}/member-invite",
    response_model=MemberInviteInfoResponse,
    summary="Get member invite link info"
)
async def get_member_invite_info(
    activity_id: int,
    current_user: Annotated[User, Depends(get_current_user)],
    verifier: Annotated[ActivityPermissionVerifier, Depends(get_activity_verifier)],
    session: Annotated[AsyncSession, Depends(get_session)]
):
    """
    Get current invite link information for an activity.
    
    **Permission**: President or Admin (activity owner)
    
    **Returns**:
    - Whether an invite link exists
    - The invite token and URL (if exists)
    - When the link was created
    - How many registrations have used this link
    """
    activity = await verifier.verify_modification_permission(activity_id)
    
    return await MemberInviteService.get_invite_info(
        session=session,
        activity=activity
    )


@router.delete(
    "/{activity_id}/member-invite",
    response_model=MemberInviteRevokeResponse,
    summary="Revoke member invite link"
)
async def revoke_member_invite(
    activity_id: int,
    current_user: Annotated[User, Depends(get_current_user)],
    verifier: Annotated[ActivityPermissionVerifier, Depends(get_activity_verifier)],
    session: Annotated[AsyncSession, Depends(get_session)]
):
    """
    Revoke the current invite link for an activity.
    
    **Permission**: President or Admin (activity owner)
    
    **Effect**:
    - Any existing invite link becomes invalid immediately
    - Organization members can no longer use the link for priority registration
    - A new link can be generated anytime
    """
    activity = await verifier.verify_modification_permission(activity_id)
    
    return await MemberInviteService.revoke_invite(
        session=session,
        activity=activity
    )


class RegistrationCloseUpdateRequest(BaseModel):
    """Update close time; unfinished priority allocation is rescheduled automatically."""
    registration_close: datetime = Field(
        ...,
        description="New registration close time (UTC)"
    )


@router.patch(
    "/{activity_id}/registration-close",
    summary="Update registration close time"
)
async def update_registration_close(
    activity_id: int,
    request: RegistrationCloseUpdateRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    verifier: Annotated[ActivityPermissionVerifier, Depends(get_activity_verifier)],
    session: Annotated[AsyncSession, Depends(get_session)],
    redis_client: Annotated[redis.Redis, Depends(get_redis)],
    ai_client: Optional[AIEngineClient] = Depends(get_optional_ai_client),
):
    """Update close time and reschedule unfinished priority allocation (president/admin)."""
    activity = await verifier.verify_power(activity_id, POWER_ACTIVITY_EDIT)

    if activity.registration_mode == "TEAM":
        from app.services.team_registration_service import ensure_team_registration_current
        await ensure_team_registration_current(session, activity_id)

    # Serialize deadline changes with allocation using root-first cluster locking.
    _host, activity, _ = await lock_cluster_activity(session, activity_id)
    require_advance_registration(activity.entry_mode)
    if activity.is_priority_activity and activity.priority_finalized_at:
        raise ValidationError("Cannot change registration close after priority allocation has finalized.")
    if activity.registration_mode == "TEAM":
        if activity.status != ActivityStatus.DRAFT:
            raise ValidationError("Published team registration settings are frozen.")
    old_time = activity.registration_close
    activity.registration_close = ensure_timezone_aware(request.registration_close)
    activity.updated_at = datetime.now(timezone.utc)
    ActivityService.validate_team_settings(activity)
    ActivityService.validate_priority_settings(activity)
    session.add(activity)
    await session.flush()
    from app.services.scheduled_action_service import (
        reconcile_scheduled_actions_for_activity_tx,
    )
    await reconcile_scheduled_actions_for_activity_tx(
        session,
        activity_id,
        event_kind="registration_close_updated",
    )
    await session.commit()

    if activity.is_priority_activity:
        schedule_priority_finalization(activity_id, activity.registration_close)

    await ActivityService.warm_activity_cache(
        session=session,
        redis_client=redis_client,
        activity_id=activity_id
    )
    await sync_cluster_redis_caches(session, redis_client, resolve_host_id(activity))

    response = {
        "activity_id": activity_id,
        "old_registration_close": old_time.isoformat() if old_time else None,
        "new_registration_close": activity.registration_close.isoformat()
    }
    await _close_read_transaction(session)
    await notify_activity_updated(
        activity_id=activity_id,
        reason="registration_close_updated",
        ai_client=_resolve_ai_client(ai_client),
    )

    return response

from fastapi import UploadFile, File, Form
from app.services.eligibility_service import EligibilityService
from app.schemas.activity import EligibilityCheckResponse

@router.post(
    "/{activity_id}/check-eligibility",
    response_model=EligibilityCheckResponse,
    summary="Check eligibility from uploaded file"
)
async def check_eligibility_from_file(
    activity_id: int,
    session: Annotated[AsyncSession, Depends(get_session)],
    verifier: Annotated[ActivityPermissionVerifier, Depends(get_activity_verifier)],
    file: UploadFile = File(..., description="Excel file with Student IDs and Scores"),
    min_sessions: int = Query(3, description="Minimum complete sessions attended required"),
    min_score: float = Query(0, description="Minimum score required")
):
    """
    Check eligibility of students against attendance records by uploading an Excel file.
    
    The file must contain a column named "Student ID", "ID", or similar.
    Optionally, it can contain "Score", "Name", and "Email".
    
    Returns a structured list of students and whether they meet the criteria.
    """
    await verifier.verify_any_power(
        activity_id,
        (POWER_ATTENDANCE_READ_STATS, POWER_ACTIVITY_EDIT),
    )
    
    return await EligibilityService.check_eligibility(
        session=session,
        activity_id=activity_id,
        file=file,
        min_sessions=min_sessions,
        min_score=min_score
    )


@router.patch("/{activity_id}/registration-settings", response_model=ActivityResponse)
async def update_registration_settings(
    activity_id: int,
    request: ActivityRegistrationSettingsRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    verifier: Annotated[ActivityPermissionVerifier, Depends(get_activity_verifier)],
    session: Annotated[AsyncSession, Depends(get_session)],
):
    """Update admission settings for a DRAFT activity.

    Changing ``registration_mode`` clears settings owned exclusively by the
    previous mode, so a caller does not have to submit explicit nulls for every
    now-inapplicable field. In particular, switching to TEAM clears individual
    capacity, approval, questionnaire and priority settings (team mode cannot
    combine with them), including a member invite token that this endpoint
    cannot otherwise clear.
    """
    await verifier.verify_power(activity_id, POWER_ACTIVITY_EDIT)
    _host, activity, _ = await lock_cluster_activity(session, activity_id)
    if activity.status != ActivityStatus.DRAFT:
        raise ValidationError("Published registration settings are frozen.")
    previous_mode = activity.registration_mode
    updates = request.model_dump(exclude_unset=True)
    target_mode = updates.get("registration_mode", previous_mode)
    for key, value in updates.items():
        setattr(activity, key, value)
    # The request type marks these Optional, but their columns are NOT NULL with
    # empty defaults; normalize an explicit null to the empty value.
    for field, factory in (("questionnaire_schema", dict), ("priority_departments", list),
                           ("priority_academic_levels", list)):
        if getattr(activity, field) is None:
            setattr(activity, field, factory())
    if activity.requires_approval is None:
        activity.requires_approval = False

    if target_mode != previous_mode:
        if target_mode == RegistrationMode.TEAM:
            # These columns are NOT NULL with empty defaults, so reset to the
            # empty value rather than None before validating/committing.
            individual_only = {
                "max_participants": None,
                "waitlist_max": None,
                "requires_approval": False,
                "questionnaire_schema": {},
                "priority_departments": [],
                "priority_academic_levels": [],
                "member_invite_token": None,
            }
        else:
            individual_only = {
                "team_size_min": None,
                "team_size_max": None,
                "max_teams": None,
                "max_waitlisted_teams": None,
            }
        for field, cleared in individual_only.items():
            setattr(activity, field, cleared)

    if activity.registration_mode != RegistrationMode.TEAM:
        activity.team_grace_seconds = None
    elif previous_mode != RegistrationMode.TEAM or activity.team_grace_seconds is None:
        activity.team_grace_seconds = settings.TEAM_MEMBERSHIP_GRACE_MINUTES * 60 if settings.TEAM_MEMBERSHIP_GRACE_MINUTES else None
    ActivityService.validate_walk_in_settings(activity)
    ActivityService.validate_team_settings(activity, enabling=True)
    ActivityService.validate_priority_settings(activity)
    activity.updated_at = datetime.now(timezone.utc)
    session.add(activity)
    await session.flush()
    from app.services.scheduled_action_service import (
        reconcile_scheduled_actions_for_activity_tx,
    )
    await reconcile_scheduled_actions_for_activity_tx(
        session,
        activity_id,
        event_kind="registration_settings_updated",
    )
    response = ActivityResponse.model_validate(activity)
    await session.commit()
    return response
