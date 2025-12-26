"""
Activity management endpoints.
Allows presidents to create activities, add sessions, configure stamp rules, and publish.
Also includes student registration endpoints.
"""
from typing import Annotated, Optional
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, status, Query
from sqlmodel.ext.asyncio.session import AsyncSession
import redis.asyncio as redis

from app.api.dependencies.core import get_session, get_redis
from app.core.config import settings
from app.api.dependencies.auth import get_current_user, get_student_profile
from app.api.dependencies.activities import get_activity_verifier, ActivityPermissionVerifier
from app.models.user import User
from app.models.student import Student
from app.models.activity import Activity
from app.models.enums import ActivityStatus, RegistrationStatus, UserRegistrationState, ActivityRegistrationState
from app.schemas import registration
from app.services.activity_service import ActivityService
from app.services.registration_service import RegistrationService
from app.utils.datetime_utils import ensure_timezone_aware
from app.schemas.activity import (
    ActivityCreateRequest,
    ActivitySessionCreateRequest,
    StampRuleCreateRequest,
    ActivityResponse,
    ActivitySessionResponse,
    StampRuleResponse,
    ActivityDetailResponse,
    StudentRegistrationStatusResponse,
    ActivityDetailWithStatusResponse
)
from app.schemas.registration import (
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
from app.exceptions import ConflictError, ValidationError, NotFoundError


router = APIRouter()

    
@router.get("", response_model=list[ActivityResponse])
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
        org_id=org_id
    )
    return activities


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


@router.post("/{activity_id}/sessions", response_model=ActivitySessionResponse, status_code=status.HTTP_201_CREATED)
async def add_session(
    activity_id: int,
    request: ActivitySessionCreateRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    verifier: Annotated[ActivityPermissionVerifier, Depends(get_activity_verifier)],
    session: Annotated[AsyncSession, Depends(get_session)]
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
    return activity_session


@router.post("/{activity_id}/stamp-rules", response_model=StampRuleResponse, status_code=status.HTTP_201_CREATED)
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


@router.patch("/{activity_id}/publish", response_model=ActivityResponse)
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


@router.get("/{activity_id}", response_model=ActivityDetailResponse)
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
    summary="Get activity details with student's registration status"
)
async def get_activity_for_student(
    activity_id: int,
    student: Annotated[Student, Depends(get_student_profile)],
    session: Annotated[AsyncSession, Depends(get_session)],
    redis_client: Annotated[redis.Redis, Depends(get_redis)]
):
    """
    Get activity details along with the current student's registration status.
    
    **Permission**: Student only
    
    Returns complete activity information (sessions, stamp rules) plus
    an enhanced registration status containing:
    
    **user_state** (student's personal state):
    - `NOT_REGISTERED` → Can register (if activity allows)
    - `REGISTERED` → Active registration (frontend shows "Completed" if activity_state=ACTIVITY_ENDED)
    - `WAITLISTED` → On waitlist (includes position)
    - `PREVIOUSLY_WITHDRAWN` → Cannot re-register
    
    **activity_state** (activity's registration period state):
    - `REGISTRATION_OPEN` → Registration is open
    - `REGISTRATION_CLOSED` → Registration deadline passed
    - `CAPACITY_FULL` → Full but waitlist available
    - `WAITLIST_FULL` → Both activity and waitlist full
    - `ACTIVITY_ENDED` → Activity end_date passed
    - `NOT_AVAILABLE` → Activity not published
    
    **actions** (explicit booleans for UI):
    - `can_register`, `can_join_waitlist`, `can_withdraw`, `can_leave_waitlist`
    
    **deadlines**:
    - `withdrawal_deadline` → ISO 8601 datetime for countdown
    
    **is_pending**:
    - `true` if registration is queued in Redis and being processed
    """
    # Fetch activity with details
    activity = await ActivityService.get_activity_with_details(
        session=session,
        activity_id=activity_id
    )
    
    if not activity:
        raise NotFoundError(f"Activity with id {activity_id} not found")
    
    # Get student's registration status from DB
    assert student.id is not None, "Student must have an ID"
    registration_status_response = await ActivityService.get_student_registration_status(
        session=session,
        activity_id=activity_id,
        student_id=student.id,
        activity=activity  # Pass pre-fetched activity to avoid duplicate query
    )
    
    # PHASE 2: Check for Redis Receipt (Override DB if Redis is more recent)
    # This covers the "Data Gap" before the background worker saves to Postgres.
    receipt = await RegistrationService.get_registration_receipt(
        redis_client=redis_client,
        activity_id=activity_id,
        student_id=student.id
    )
    
    if receipt:
        # Override the status from DB with the atomic truth from Redis
        if receipt["status"] == "REGISTERED":
            registration_status_response.user_state = UserRegistrationState.REGISTERED
        elif receipt["status"] == "WAITLIST":
            registration_status_response.user_state = UserRegistrationState.WAITLISTED
            registration_status_response.waitlist_position = receipt["ticket_number"] - (activity.max_participants or 0)
        
        # SAFETY LOCK: Disable actions that depend on the Database record.
        # Since the background worker might not have finished, POST /withdraw would 404.
        # We tell the frontend "You are in, but wait for sync."
        registration_status_response.actions.can_withdraw = False
        registration_status_response.actions.can_leave_waitlist = False
        registration_status_response.actions.can_register = False
        registration_status_response.actions.can_join_waitlist = False
        
        # UI Indicator: Set is_pending to True so frontend can show "Syncing..." or similar.
        registration_status_response.is_pending = True
    
    # Build response: convert activity to dict, add registration_status
    activity_dict = ActivityDetailResponse.model_validate(activity).model_dump()
    activity_dict["registration_status"] = registration_status_response
    
    result = ActivityDetailWithStatusResponse(**activity_dict)
    return result


# =============================================================================
# REGISTRATION ENDPOINTS (Student)
# =============================================================================

@router.post(
    "/{activity_id}/register",
    response_model=RegistrationAtomicResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Register for an activity (Atomic)"
)
async def register_for_activity(
    activity_id: int,
    student: Annotated[Student, Depends(get_student_profile)],
    session: Annotated[AsyncSession, Depends(get_session)],
    redis_client: Annotated[redis.Redis, Depends(get_redis)]
):
    """
    Register for an activity using high-concurrency atomic logic.
    
    **Permission**: Student only
    
    **Mechanism**:
    1. Performs fast validation (activity status, registration window)
    2. Checks DB for withdrawal/cancellation history (cannot re-register)
    3. Executes Lua script in Redis for atomic spot allocation
    4. Returns final status (REGISTERED/WAITLIST) instantly
    """
    assert student.id is not None, "Student must have an ID"
    
    # PHASE 1: Fast Validation (Synchronous)
    activity = await session.get(Activity, activity_id)
    if not activity:
        raise NotFoundError(f"Activity with id {activity_id} not found")
    
    if activity.status != ActivityStatus.PUBLISHED:
        raise ValidationError(
            f"Cannot register for activity with status '{activity.status.value}'. "
            "Only PUBLISHED activities accept registrations."
        )
    
    # Check registration window
    now = datetime.now(timezone.utc)
    if activity.registration_open and now < ensure_timezone_aware(activity.registration_open):
        raise ValidationError(
            f"Registration opens on {activity.registration_open.strftime('%Y-%m-%d %H:%M')}. "
            "Please try again later."
        )
    if activity.registration_close and now > ensure_timezone_aware(activity.registration_close):
        raise ValidationError(
            f"Registration closed on {activity.registration_close.strftime('%Y-%m-%d %H:%M')}."
        )

    # PHASE 2: Check DB for restricted states (Withdrawal/Cancellation)
    # This ensures business rules are respected even if Redis doesn't know the history.
    existing_reg = await RegistrationService._get_existing_registration(
        session, activity_id, student.id
    )
    if existing_reg:
        if existing_reg.status == RegistrationStatus.WITHDRAWN:
            raise ValidationError("You previously withdrew. Re-registration is not allowed.")
        if existing_reg.status == RegistrationStatus.REGISTERED:
            # Redis Lua also handles this, but DB check is a good first line of defense
            raise ConflictError("You are already registered.")
        if existing_reg.status == RegistrationStatus.CANCELLED:
            raise ValidationError("Your registration was cancelled.")

    # PHASE 3: Atomic Registration in Redis
    return await RegistrationService.register_atomic(
        redis_client=redis_client,
        activity=activity,
        student_id=student.id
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
    session: Annotated[AsyncSession, Depends(get_session)]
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
    return await RegistrationService.get_activity_participants(
        session=session,
        activity_id=activity_id
    )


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
