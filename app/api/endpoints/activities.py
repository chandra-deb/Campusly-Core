"""
Activity management endpoints.
Allows presidents to create activities, add sessions, configure stamp rules, and publish.
Also includes student registration endpoints.
"""
from typing import Annotated, Optional
from datetime import datetime, timezone, timedelta
from fastapi import APIRouter, Depends, status, Query, Body
from sqlmodel.ext.asyncio.session import AsyncSession
import redis.asyncio as redis
import json

from app.api.dependencies.core import get_session, get_redis
from app.core.config import settings
from app.core.constants import WITHDRAWAL_LOCKDOWN_HOURS
from app.api.dependencies.auth import get_current_user, get_student_profile, get_current_student_id_from_token
from app.api.dependencies.activities import get_activity_verifier, ActivityPermissionVerifier
from app.models.user import User
from app.models.student import Student
from app.models.activity import Activity
from app.models.enums import ActivityStatus, RegistrationStatus, UserRegistrationState, ActivityRegistrationState, UserType
from app.schemas import registration
from app.services.activity_service import ActivityService
from app.services.registration_service import RegistrationService
from app.services.registration_evaluation_service import RegistrationEvaluationService
from app.services.attendance_service import AttendanceService
from app.services.member_invite_service import MemberInviteService
from app.utils.datetime_utils import ensure_timezone_aware
from app.schemas.activity import (
    ActivityCreateRequest,
    ActivityUpdateRequest,
    ActivitySessionCreateRequest,
    ActivitySessionUpdateRequest,
    RegistrationStatusActions,
    RegistrationStatusDeadlines,
    StampRuleCreateRequest,
    StampRuleUpdateRequest,
    ActivityResponse,
    ActivitySessionResponse,
    StampRuleResponse,
    ActivityDetailResponse,
    StudentRegistrationStatusResponse,
    ActivityDetailWithStatusResponse,
    StudentDiscoverActivitiesResponse,
)
from app.schemas.registration import (
    EvaluatePendingRegistrationsRequest,
    EvaluatePendingRegistrationsResponse,
    RegistrationResultResponse,
    RegistrationQueuedResponse,
    RegistrationAtomicResponse,
    RegisterForTrackRequest,
    UpdatePendingAnswersRequest,
    RegistrationTrackCreateRequest,
    RegistrationTrackUpdateRequest,
    RegistrationTrackResponse,
    PendingRegistrationsResponse,
    FailedEvaluationsResponse,
    RetryFailedEvaluationResponse,
    ApprovePendingRegistrationRequest,
    RejectPendingRegistrationRequest,
    RegistrationResponse,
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
from app.schemas.organization import OrganizationInfoResponse
from app.exceptions import ConflictError, ValidationError, NotFoundError
from app.services.organization_service import get_org_info_by_id


ACTIVITY_TAG = "Activities"
ACTIVITY_REGISTRATION_TAG = "Activity Registration"


router = APIRouter()

    
@router.get("", response_model=list[ActivityResponse], tags=[ACTIVITY_TAG])
async def list_activities(
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
    skip: int = Query(0, ge=0, description="Number of records to skip"),
    limit: int = Query(20, ge=1, le=100, description="Max number of records to return"),
    status: ActivityStatus = Query(ActivityStatus.PUBLISHED, description="Filter by activity status"),
    org_id: Optional[int] = Query(None, description="Filter by organization ID")
):
    """
    List activities with pagination and filtering.
    
    **Permission**: Any authenticated user
    
    Defaults to showing PUBLISHED activities.
    """
    activities = await ActivityService.list_activities(
        session=session,
        skip=skip,
        limit=limit,
        status=status,
        org_id=org_id,
        require_active_organization=current_user.user_type == UserType.STUDENT,
    )
    return activities


@router.get(
    "/discover/student",
    response_model=StudentDiscoverActivitiesResponse,
    summary="Student Discover: list published activities with org info and my status",
    tags=[ACTIVITY_TAG],
)
async def list_student_discover_activities(
    student: Annotated[Student, Depends(get_student_profile)],
    session: Annotated[AsyncSession, Depends(get_session)],
    skip: int = Query(0, ge=0, description="Number of records to skip"),
    limit: int = Query(20, ge=1, le=100, description="Max number of records to return"),
    status: ActivityStatus = Query(
        ActivityStatus.PUBLISHED,
        description="Student Discover supports published activities only.",
    ),
    org_id: Optional[int] = Query(None, description="Filter by organization ID"),
):
    """
    Student Discover collection endpoint for the student activities feed.

    Returns published, student-visible activities together with compact
    organization branding and the authenticated student's current
    registration or waitlist state for each activity.
    """
    if status != ActivityStatus.PUBLISHED:
        raise ValidationError("Student Discover only supports status=PUBLISHED")

    assert student.id is not None, "Student must have an ID"

    return await ActivityService.list_student_discover_activities(
        session=session,
        student_id=student.id,
        skip=skip,
        limit=limit,
        org_id=org_id,
    )


@router.get(
    "/organizations/{org_id}",
    response_model=OrganizationInfoResponse,
    summary="Get organization info",
    tags=[ACTIVITY_TAG],
)
async def get_organization_info(
    org_id: int,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
):
    """
    Get basic organization information.

    **Permission**: Any authenticated user
    """
    return await get_org_info_by_id(session=session, org_id=org_id)


@router.post("", response_model=ActivityResponse, status_code=status.HTTP_201_CREATED, tags=[ACTIVITY_TAG])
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


@router.patch("/{activity_id}", response_model=ActivityDetailResponse, tags=[ACTIVITY_TAG])
async def update_activity_profile(
    activity_id: int,
    request: ActivityUpdateRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    verifier: Annotated[ActivityPermissionVerifier, Depends(get_activity_verifier)],
    session: Annotated[AsyncSession, Depends(get_session)],
    redis_client: Annotated[redis.Redis, Depends(get_redis)],
):
    """
    Update editable activity profile fields.

    **Permission**: President of the owning organization or Admin

    **Validation**:
    - Only DRAFT activities are editable
    - Payload supports partial updates
    - If `has_waitlist` is false, `waitlist_max` is forced to null
    """
    activity = await verifier.verify_modification_permission(activity_id)

    await ActivityService.update_activity_profile(
        session=session,
        activity_id=activity_id,
        request=request,
        activity=activity,
    )

    # Keep Redis state consistent for activity detail/config readers.
    await redis_client.delete(
        f"activity:{activity_id}:config",
        f"activity:{activity_id}:details",
        f"activity:{activity_id}:count",
        f"activity:{activity_id}:ticket_seq",
        f"activity:{activity_id}:participants",
        f"activity:{activity_id}:warmed",
    )

    updated_activity = await ActivityService.get_activity_with_details(
        session=session,
        activity_id=activity_id,
    )
    if not updated_activity:
        raise NotFoundError(f"Activity with id {activity_id} not found")

    return updated_activity


@router.post("/{activity_id}/sessions", response_model=ActivitySessionResponse, status_code=status.HTTP_201_CREATED, tags=[ACTIVITY_TAG])
async def add_session(
    activity_id: int,
    request: ActivitySessionCreateRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    verifier: Annotated[ActivityPermissionVerifier, Depends(get_activity_verifier)],
    session: Annotated[AsyncSession, Depends(get_session)],
    redis_client: Annotated[redis.Redis, Depends(get_redis)]
):
    """
    Add a session (specific date) to an activity.
    
    **Permission**: President or Admin (creator of activity)
    
    **Validation**:
    - Session date must be within activity's start/end range
    - Cannot add duplicate sessions on the same date
    """
    activity = await verifier.verify_modification_permission(activity_id)

    activity_session = await ActivityService.add_session(
        session=session,
        activity_id=activity_id,
        request=request,
        activity=activity
    )
    
    # Invalidate Redis cache so students see updated sessions
    await redis_client.delete(f"activity:{activity_id}:details")
    await redis_client.delete(f"activity:{activity_id}:warmed")
    
    return activity_session


@router.patch("/{activity_id}/sessions/{session_id}", response_model=ActivitySessionResponse, tags=[ACTIVITY_TAG])
async def update_session(
    activity_id: int,
    session_id: int,
    request: ActivitySessionUpdateRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    verifier: Annotated[ActivityPermissionVerifier, Depends(get_activity_verifier)],
    session: Annotated[AsyncSession, Depends(get_session)],
    redis_client: Annotated[redis.Redis, Depends(get_redis)]
):
    """
    Update an existing session.
    
    **Permission**: President or Admin (creator of activity)
    
    **Validation**:
    - Session must be in the future (cannot edit live or past sessions)
    - Session date must be within activity's start/end range
    - Cannot create duplicate sessions on the same date
    """
    await verifier.verify_modification_permission(activity_id)

    activity_session = await ActivityService.update_session(
        session=session,
        activity_id=activity_id,
        session_id=session_id,
        request=request
    )
    
    # Invalidate Redis cache so students see updated sessions
    await redis_client.delete(f"activity:{activity_id}:details")
    await redis_client.delete(f"activity:{activity_id}:warmed")
    
    return activity_session


@router.delete("/{activity_id}/sessions/{session_id}", status_code=status.HTTP_200_OK, tags=[ACTIVITY_TAG])
async def delete_session(
    activity_id: int,
    session_id: int,
    current_user: Annotated[User, Depends(get_current_user)],
    verifier: Annotated[ActivityPermissionVerifier, Depends(get_activity_verifier)],
    session: Annotated[AsyncSession, Depends(get_session)],
    redis_client: Annotated[redis.Redis, Depends(get_redis)]
):
    """
    Delete a session from an activity.
    
    **Permission**: President or Admin (creator of activity)
    
    **Validation**:
    - Session must be in the future (cannot delete live or past sessions)
    """
    await verifier.verify_modification_permission(activity_id)

    result = await ActivityService.delete_session(
        session=session,
        activity_id=activity_id,
        session_id=session_id
    )
    
    # Invalidate Redis cache so students see updated sessions
    await redis_client.delete(f"activity:{activity_id}:details")
    await redis_client.delete(f"activity:{activity_id}:warmed")
    
    return result


@router.post("/{activity_id}/stamp-rules", response_model=StampRuleResponse, status_code=status.HTTP_201_CREATED, tags=[ACTIVITY_TAG])
async def add_stamp_rule(
    activity_id: int,
    request: StampRuleCreateRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    verifier: Annotated[ActivityPermissionVerifier, Depends(get_activity_verifier)],
    session: Annotated[AsyncSession, Depends(get_session)]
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

    stamp_rule = await ActivityService.add_stamp_rule(
        session=session,
        activity_id=activity_id,
        request=request,
        activity=activity
    )
    return stamp_rule


@router.patch("/{activity_id}/stamp-rules/{stamp_rule_id}", response_model=StampRuleResponse, tags=[ACTIVITY_TAG])
async def update_stamp_rule(
    activity_id: int,
    stamp_rule_id: int,
    request: StampRuleUpdateRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    verifier: Annotated[ActivityPermissionVerifier, Depends(get_activity_verifier)],
    session: Annotated[AsyncSession, Depends(get_session)],
    redis_client: Annotated[redis.Redis, Depends(get_redis)],
):
    """
    Update editable fields on a stamp rule while the activity is still in DRAFT.

    **Permission**: President or Admin (creator of activity)
    """
    activity = await verifier.verify_modification_permission(activity_id)

    stamp_rule = await ActivityService.update_stamp_rule(
        session=session,
        activity_id=activity_id,
        stamp_rule_id=stamp_rule_id,
        request=request,
        activity=activity,
    )

    await redis_client.delete(
        f"activity:{activity_id}:details",
        f"activity:{activity_id}:warmed",
    )

    return stamp_rule


@router.patch("/{activity_id}/publish", response_model=ActivityResponse, tags=[ACTIVITY_TAG])
async def publish_activity(
    activity_id: int,
    current_user: Annotated[User, Depends(get_current_user)],
    verifier: Annotated[ActivityPermissionVerifier, Depends(get_activity_verifier)],
    session: Annotated[AsyncSession, Depends(get_session)],
    redis_client: Annotated[redis.Redis, Depends(get_redis)]
):
    """
    Publish an activity, making it visible to students.
    
    **Permission**: President or Admin (creator of activity)
    
    **Validation**:
    - Activity must be in DRAFT status
    - Activity must have at least one session
    
    Once published, the activity becomes visible for student registration.
    """
    activity = await verifier.verify_modification_permission(activity_id)

    activity = await ActivityService.publish_activity(
        session=session,
        redis_client=redis_client,
        activity_id=activity_id,
        activity=activity
    )
    return activity


@router.get("/{activity_id}", response_model=ActivityDetailResponse, tags=[ACTIVITY_TAG])
async def get_activity(
    activity_id: int,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)]
):
    """
    Get activity details with sessions and stamp rules.
    
    **Permission**: Any authenticated user
    
    Returns complete activity information including all sessions and configured stamp rules.
    """
    activity = await ActivityService.get_activity_with_details(
        session=session,
        activity_id=activity_id
    )
    
    if not activity:
        raise NotFoundError(f"Activity with id {activity_id} not found")
    
    return activity


@router.get(
    "/{activity_id}/for-student",
    response_model=ActivityDetailWithStatusResponse,
    summary="Get activity details with student's registration status",
    tags=[ACTIVITY_TAG],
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
    now = datetime.now(timezone.utc)
    
    # ---------------------------------------------------------
    # PHASE 1: Try Optimized Redis-First Path
    # ---------------------------------------------------------
    warmed = await redis_client.get(f"activity:{activity_id}:warmed")
    
    if not warmed:
        # Cache Miss: Auto-warm the cache (Read-Through)
        # This ensures high performance even if keys expired or were flushed
        activity = await ActivityService.get_activity_with_details(
            session=session,
            activity_id=activity_id,
            require_active_organization=True,
        )
        if activity and activity.status == ActivityStatus.PUBLISHED:
            await ActivityService.warm_activity_cache(session, redis_client, activity_id)
            warmed = "1" # Flag as warmed for this request
    
    if warmed == "1":
        details_json = await redis_client.get(f"activity:{activity_id}:details")
        
        if details_json:
            activity_data = json.loads(details_json)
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
                is_priority_activity = len(priority_departments) > 0
                final_position_at = (
                    datetime.fromisoformat(reg_close_str) 
                    if is_priority_activity and reg_close_str 
                    else None
                )
                
                status_response = StudentRegistrationStatusResponse(
                    user_state=UserRegistrationState.NOT_REGISTERED,
                    activity_state=activity_state,
                    actions=RegistrationStatusActions(
                        can_register=can_register,
                        can_join_waitlist=can_join_waitlist,
                        can_withdraw=False,
                        can_leave_waitlist=False
                    ),
                    deadlines=RegistrationStatusDeadlines(withdrawal_deadline=None),
                    is_pending=False,
                    waitlist_position=None,
                    is_priority_activity=is_priority_activity,
                    is_student_priority=False,  # Will be determined at registration time
                    final_position_at=final_position_at
                )
                
                # Build final response from cached data
                # We skip ActivityDetailResponse.model_validate to avoid complex Relationship parsing
                activity_data["registration_status"] = status_response
                has_tracks = activity_data.get("has_tracks")
                if has_tracks is None:
                    has_tracks = await ActivityService.has_custom_tracks(session, activity_id)
                activity_data["has_tracks"] = bool(has_tracks)
                return activity_data

    # ---------------------------------------------------------
    # PHASE 2: Authority DB Path (Synced/Pending/Cold Cache)
    # ---------------------------------------------------------
    # Fetch activity with details
    activity = await ActivityService.get_activity_with_details(
        session=session,
        activity_id=activity_id,
        require_active_organization=True,
    )
    
    if not activity:
        raise NotFoundError(f"Activity with id {activity_id} not found")
    
    # Get student's registration status from DB
    registration_status_response = await ActivityService.get_student_registration_status(
        session=session,
        activity_id=activity_id,
        student_id=student_id,
        activity=activity
    )
    
    # Check for Redis Receipt (Override DB if Redis is more recent)
    receipt_json = await redis_client.hget(f"activity:{activity_id}:participants", str(student_id))
    
    if receipt_json:
        receipt = json.loads(receipt_json)
        status = receipt["status"]
        
        # 1. Map Redis Status to User State
        redis_user_state = UserRegistrationState.NOT_REGISTERED
        if status == "REGISTERED":
            redis_user_state = UserRegistrationState.REGISTERED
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
                deadline = start_date - timedelta(hours=WITHDRAWAL_LOCKDOWN_HOURS)
                within_deadline = datetime.now(timezone.utc) < deadline
        
        if registration_status_response.user_state == UserRegistrationState.REGISTERED:
            registration_status_response.actions.can_withdraw = within_deadline
            registration_status_response.actions.can_register = False
        elif registration_status_response.user_state == UserRegistrationState.WAITLISTED:
            registration_status_response.actions.can_leave_waitlist = within_deadline
            registration_status_response.actions.can_join_waitlist = False
    
    # Build response
    activity_dict = ActivityDetailResponse.model_validate(activity).model_dump()
    activity_dict["registration_status"] = registration_status_response
    has_tracks = await ActivityService.has_custom_tracks(session, activity_id)
    activity_dict["has_tracks"] = has_tracks
    
    return activity_dict


# =============================================================================
# REGISTRATION ENDPOINTS (Student)
# =============================================================================

@router.post(
    "/{activity_id}/register",
    response_model=RegistrationAtomicResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Register for an activity (Atomic)",
    tags=[ACTIVITY_REGISTRATION_TAG],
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
    ),
    request: Optional[RegisterForTrackRequest] = Body(
        default=None,
        description="Optional track-based registration payload"
    ),
):
    """
    Register for an activity using high-concurrency atomic logic.
    
    **Permission**: Student only (Valid JWT with student_id required)
    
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
    if request is not None:
        return await RegistrationService.register_with_track(
            session=session,
            activity_id=activity_id,
            student_id=student_id,
            request=request,
            invite_token=invite,
            redis_client=redis_client,
        )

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
    summary="Withdraw from an activity",
    tags=[ACTIVITY_REGISTRATION_TAG],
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
    summary="Leave the waitlist",
    tags=[ACTIVITY_REGISTRATION_TAG],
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


@router.patch(
    "/{activity_id}/registrations/me/pending-answers",
    response_model=RegistrationResponse,
    summary="Update my pending questionnaire answers",
    tags=[ACTIVITY_REGISTRATION_TAG],
)
async def update_my_pending_answers(
    activity_id: int,
    request: UpdatePendingAnswersRequest,
    student: Annotated[Student, Depends(get_student_profile)],
    session: Annotated[AsyncSession, Depends(get_session)],
):
    """
    Update questionnaire answers while registration is pending approval.

    **Permission**: Student only

    **Business Rules**:
    - Allowed only when registration status is PENDING_APPROVAL
    - Answers must satisfy the track questionnaire schema
    """
    assert student.id is not None, "Student must have an ID"

    return await RegistrationService.update_my_pending_answers(
        session=session,
        activity_id=activity_id,
        student_id=student.id,
        request=request,
    )


# =============================================================================
# TRACK ENDPOINTS
# =============================================================================

@router.get(
    "/{activity_id}/tracks",
    response_model=list[RegistrationTrackResponse],
    summary="List registration tracks for an activity",
    tags=[ACTIVITY_REGISTRATION_TAG],
)
async def list_registration_tracks(
    activity_id: int,
    current_user: Annotated[User, Depends(get_current_user)],
    verifier: Annotated[ActivityPermissionVerifier, Depends(get_activity_verifier)],
    session: Annotated[AsyncSession, Depends(get_session)],
    include_inactive: bool = Query(
        False,
        description="Include inactive tracks (requires president/admin permission)",
    ),
):
    """
    List tracks for an activity.

    **Permission**:
    - Any authenticated user can list active tracks
    - include_inactive=true requires president/admin ownership permission
    """
    if include_inactive:
        await verifier.verify_modification_permission(activity_id)

    return await RegistrationService.list_tracks(
        session=session,
        activity_id=activity_id,
        include_inactive=include_inactive,
    )


@router.get(
    "/{activity_id}/tracks/{track_id}",
    response_model=RegistrationTrackResponse,
    summary="Get a specific registration track",
    tags=[ACTIVITY_REGISTRATION_TAG],
)
async def get_registration_track(
    activity_id: int,
    track_id: int,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
):
    """
    Get a specific registration track.

    **Permission**: Any authenticated user
    """
    return await RegistrationService.get_track(
        session=session,
        activity_id=activity_id,
        track_id=track_id,
    )


@router.post(
    "/{activity_id}/tracks",
    response_model=RegistrationTrackResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a registration track",
    tags=[ACTIVITY_REGISTRATION_TAG],
)
async def create_registration_track(
    activity_id: int,
    request: RegistrationTrackCreateRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    verifier: Annotated[ActivityPermissionVerifier, Depends(get_activity_verifier)],
    session: Annotated[AsyncSession, Depends(get_session)],
):
    """
    Create a registration track with questionnaire and approval policy.

    **Permission**: President or Admin (activity owner)
    """
    await verifier.verify_modification_permission(activity_id)

    return await RegistrationService.create_track(
        session=session,
        activity_id=activity_id,
        request=request,
    )


@router.patch(
    "/{activity_id}/tracks/{track_id}",
    response_model=RegistrationTrackResponse,
    summary="Update a registration track",
    tags=[ACTIVITY_REGISTRATION_TAG],
)
async def update_registration_track(
    activity_id: int,
    track_id: int,
    request: RegistrationTrackUpdateRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    verifier: Annotated[ActivityPermissionVerifier, Depends(get_activity_verifier)],
    session: Annotated[AsyncSession, Depends(get_session)],
):
    """
    Update track settings, questionnaire schema, or approval policy.

    **Permission**: President or Admin (activity owner)
    """
    await verifier.verify_modification_permission(activity_id)

    return await RegistrationService.update_track(
        session=session,
        activity_id=activity_id,
        track_id=track_id,
        request=request,
    )


# =============================================================================
# REGISTRATION MANAGEMENT (President/Admin)
# =============================================================================

@router.get(
    "/{activity_id}/registrations",
    response_model=ActivityRegistrationsResponse,
    summary="List activity registrations",
    tags=[ACTIVITY_REGISTRATION_TAG],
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
    
    **Permission**: President or Admin (activity owner)
    
    Returns registration details including student information,
    counts, and available spots.
    """
    # Verify the user has permission to view this activity's registrations
    await verifier.verify_modification_permission(activity_id)
    
    registrations =  await RegistrationService.get_activity_registrations(
        session=session,
        activity_id=activity_id,
        status_filter=status_filter
    )
    return registrations


@router.get(
    "/{activity_id}/registrations/pending",
    response_model=PendingRegistrationsResponse,
    summary="List pending registration applications",
    response_description=(
        "Pending applications for review. "
        "Each object in items represents one student's pending registration."
    ),
    responses={
        200: {
            "description": (
                "Pending registrations loaded successfully. "
                "Use total_pending and items for rendering review queues."
            ),
            "content": {
                "application/json": {
                    "examples": {
                        "no_pending": {
                            "summary": "No pending applications",
                            "value": {
                                "activity_id": 48,
                                "track_id": None,
                                "total_pending": 0,
                                "items": []
                            },
                        },
                        "with_pending": {
                            "summary": "Pending applications found",
                            "value": {
                                "activity_id": 48,
                                "track_id": 2,
                                "total_pending": 2,
                                "items": [
                                    {
                                        "registration_id": 912,
                                        "activity_id": 48,
                                        "track_id": 2,
                                        "track_name": "Volunteer Team",
                                        "student_id": 301,
                                        "student_name": "Jane Doe",
                                        "student_university_id": "2021-ENG-0045",
                                        "student_department": "Computer Engineering",
                                        "submitted_at": "2026-04-07T10:20:30Z",
                                        "answers": {
                                            "motivation": "I want to contribute to community service.",
                                            "availability": ["Day 1", "Day 2"]
                                        },
                                        "evaluation_status": "COMPLETED",
                                        "evaluation_score": 88,
                                        "evaluation_recommendation": "APPROVE",
                                        "evaluation_confidence_score": 0.93,
                                        "evaluation_reasoning": "Strong motivation and complete availability.",
                                        "evaluation_updated_at": "2026-04-07T10:23:11Z"
                                    }
                                ]
                            },
                        },
                    }
                }
            },
        }
    },
    tags=[ACTIVITY_REGISTRATION_TAG],
)
async def list_pending_registrations(
    activity_id: int,
    current_user: Annotated[User, Depends(get_current_user)],
    verifier: Annotated[ActivityPermissionVerifier, Depends(get_activity_verifier)],
    session: Annotated[AsyncSession, Depends(get_session)],
    track_id: Optional[int] = Query(
        None,
        description=(
            "Optional track filter. "
            "If omitted, pending applications from all tracks are returned."
        ),
    ),
):
    """
    List pending approval registrations for review.

    Frontend notes:
    - items contains the review queue rows.
    - Each item is one pending student application.
    - total_pending is always the same as len(items).
    - If nothing matches, response is total_pending = 0 and items = [].
    - Use track_id query to scope results to one track.

    **Permission**: President or Admin (activity owner)
    """
    await verifier.verify_modification_permission(activity_id)

    return await RegistrationService.get_pending_registrations(
        session=session,
        activity_id=activity_id,
        track_id=track_id,
    )


@router.post(
    "/{activity_id}/registrations/evaluate-pending",
    response_model=EvaluatePendingRegistrationsResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Queue AI evaluation for pending registrations",
    tags=[ACTIVITY_REGISTRATION_TAG],
)
async def evaluate_pending_registrations(
    activity_id: int,
    request: EvaluatePendingRegistrationsRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    verifier: Annotated[ActivityPermissionVerifier, Depends(get_activity_verifier)],
    session: Annotated[AsyncSession, Depends(get_session)],
    redis_client: Annotated[redis.Redis, Depends(get_redis)],
):
    """
    Queue AI evaluations for pending registrations in a selected track.

    **Permission**: President or Admin (activity owner)
    """
    await verifier.verify_modification_permission(activity_id)

    return await RegistrationEvaluationService.trigger_pending_track_evaluations(
        session=session,
        redis_client=redis_client,
        activity_id=activity_id,
        request=request,
    )


@router.get(
    "/{activity_id}/registrations/evaluations/failed",
    response_model=FailedEvaluationsResponse,
    summary="List failed AI evaluations",
    tags=[ACTIVITY_REGISTRATION_TAG],
)
async def list_failed_registration_evaluations(
    activity_id: int,
    current_user: Annotated[User, Depends(get_current_user)],
    verifier: Annotated[ActivityPermissionVerifier, Depends(get_activity_verifier)],
    session: Annotated[AsyncSession, Depends(get_session)],
    track_id: Optional[int] = Query(
        None,
        description="Optional track filter for failed evaluations",
    ),
    limit: int = Query(
        100,
        ge=1,
        le=500,
        description="Maximum number of failed evaluations to return",
    ),
):
    """
    List failed AI evaluations for organizer troubleshooting.

    **Permission**: President or Admin (activity owner)
    """
    await verifier.verify_modification_permission(activity_id)

    return await RegistrationEvaluationService.list_failed_evaluations(
        session=session,
        activity_id=activity_id,
        track_id=track_id,
        limit=limit,
    )


@router.post(
    "/{activity_id}/registrations/{registration_id}/evaluations/retry-failed",
    response_model=RetryFailedEvaluationResponse,
    summary="Retry failed AI evaluation",
    tags=[ACTIVITY_REGISTRATION_TAG],
)
async def retry_failed_registration_evaluation(
    activity_id: int,
    registration_id: int,
    current_user: Annotated[User, Depends(get_current_user)],
    verifier: Annotated[ActivityPermissionVerifier, Depends(get_activity_verifier)],
    session: Annotated[AsyncSession, Depends(get_session)],
    redis_client: Annotated[redis.Redis, Depends(get_redis)],
):
    """
    Manually requeue a FAILED evaluation.

    **Permission**: President or Admin (activity owner)
    """
    await verifier.verify_modification_permission(activity_id)

    return await RegistrationEvaluationService.retry_failed_evaluation(
        session=session,
        redis_client=redis_client,
        activity_id=activity_id,
        registration_id=registration_id,
    )


@router.post(
    "/{activity_id}/registrations/{registration_id}/approve",
    response_model=RegistrationResponse,
    summary="Approve pending registration",
    tags=[ACTIVITY_REGISTRATION_TAG],
)
async def approve_pending_registration(
    activity_id: int,
    registration_id: int,
    request: ApprovePendingRegistrationRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    verifier: Annotated[ActivityPermissionVerifier, Depends(get_activity_verifier)],
    session: Annotated[AsyncSession, Depends(get_session)],
):
    """
    Approve one pending registration application.

    **Permission**: President or Admin (activity owner)
    """
    await verifier.verify_modification_permission(activity_id)

    return await RegistrationService.approve_pending_registration(
        session=session,
        activity_id=activity_id,
        registration_id=registration_id,
        reviewer_user_id=current_user.id,
        request=request,
    )


@router.post(
    "/{activity_id}/registrations/{registration_id}/reject",
    response_model=RegistrationResponse,
    summary="Reject pending registration",
    tags=[ACTIVITY_REGISTRATION_TAG],
)
async def reject_pending_registration(
    activity_id: int,
    registration_id: int,
    request: RejectPendingRegistrationRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    verifier: Annotated[ActivityPermissionVerifier, Depends(get_activity_verifier)],
    session: Annotated[AsyncSession, Depends(get_session)],
):
    """
    Reject one pending registration application.

    **Permission**: President or Admin (activity owner)
    """
    await verifier.verify_modification_permission(activity_id)

    return await RegistrationService.reject_pending_registration(
        session=session,
        activity_id=activity_id,
        registration_id=registration_id,
        reviewer_user_id=current_user.id,
        request=request,
    )


# =============================================================================
# PUBLIC PARTICIPANT VIEW (FOR ANY AUTHENTICATED USER)
# =============================================================================

@router.get(
    "/{activity_id}/participants",
    response_model=ActivityParticipantsResponse,
    summary="View activity participants (public)",
    tags=[ACTIVITY_REGISTRATION_TAG],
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
    summary="Cancel a student's registration",
    tags=[ACTIVITY_REGISTRATION_TAG],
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
    summary="Get stamp eligibility overview for all students",
    tags=[ACTIVITY_TAG],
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
        - General rules evaluated independently (students may qualify for multiple)
        - Per-session stamp summary (one stamp per completed session)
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
    summary="View attendance progress",
    tags=[ACTIVITY_TAG],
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


# =============================================================================
# Member Invite Link Endpoints (President/Admin)
# =============================================================================

@router.post(
    "/{activity_id}/member-invite",
    response_model=MemberInviteResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Generate member invite link",
    tags=[ACTIVITY_REGISTRATION_TAG],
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
    summary="Get member invite link info",
    tags=[ACTIVITY_REGISTRATION_TAG],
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
    summary="Revoke member invite link",
    tags=[ACTIVITY_REGISTRATION_TAG],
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
