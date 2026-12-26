"""
Registration service - Business logic for student activity registration.

Handles:
- Registration with pessimistic locking for race condition safety
- Waitlist management with FIFO promotion
- Withdrawal and cancellation
- Two-phase validation (quick checks first, then lock for capacity)

Design Decisions:
- Pessimistic locking (SELECT FOR UPDATE) for capacity checks
- No re-registration after withdrawal
- Lazy waitlist expiry (checked during promotion)
- Leave position gaps after promotion (simplicity)
"""
import re
import logging
import json
from enum import Enum
import redis.asyncio as redis
from datetime import datetime, timezone, timedelta
from typing import Optional
from sqlalchemy.exc import IntegrityError
from sqlmodel import select, func, col, update
from sqlmodel.ext.asyncio.session import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import settings
from app.core.lua_scripts import ATOMIC_REGISTRATION_SCRIPT
from app.core.constants import WITHDRAWAL_LOCKDOWN_HOURS
from app.models.activity import Activity
from app.models.activity_registration import ActivityRegistration
from app.models.registration_waitlist import RegistrationWaitlist
from app.models.student import Student
from app.services.priority_policy import final_position_at, waitlist_sort_key
from app.services.block_service import BlockService
from app.services.notification_service import notify_waitlist_promoted_background
from app.utils.datetime_utils import ensure_timezone_aware
from app.models.enums import (
    ActivityEntryMode,
    ActivityStatus,
    RegistrationStatus,
    WaitlistStatus
)
from app.schemas.registration import (
    RegistrationApplicationRequest,
    ApplicationReviewRequest,
    RegistrationResponse,
    WaitlistPositionResponse,
    RegistrationResultResponse,
    RegistrationAtomicResponse,
    MyRegistrationsResponse,
    ActivityRegistrationsResponse,
    ActivityRegistrationInfo,
    ActivityWaitlistInfo,
    WithdrawResponse,
    LeaveWaitlistResponse,
    CancelRegistrationResponse,
    # Public participant schemas
    ActivityParticipantsResponse,
    PublicParticipantInfo,
    PublicWaitlistEntry,
)
from app.exceptions import (
    AuthorizationError,
    NotFoundError,
    ValidationError,
    ConflictError
)
from app.services.activity_cluster_service import (
    assert_student_can_join_role,
    ensure_cluster_teams_current,
    find_other_active_role,
    has_manual_organizer_cancellation_in_siblings,
    lock_cluster_activity,
)


class AtomicSaveOutcome(str, Enum):
    """Tri-state persistence result for atomic registration worker events.

    Truthiness remains backward-compatible (`SAVED` is truthy; conflict/reject are falsy).
    """

    SAVED = "SAVED"
    OTHER_ROLE_CONFLICT = "OTHER_ROLE_CONFLICT"
    PERMANENT_REJECT = "PERMANENT_REJECT"

    def __bool__(self) -> bool:
        return self == AtomicSaveOutcome.SAVED


def is_student_priority(student_department: str, priority_departments: list[str]) -> bool:
    """
    Check if a student's department is in the priority list.
    
    Args:
        student_department: The student's department (e.g., 'AI', 'CST')
        priority_departments: List of departments that get priority
        
    Returns:
        True if the student's department is in the priority list (case-insensitive)
    """
    if not student_department or not priority_departments:
        return False
    return student_department.upper() in [d.upper() for d in priority_departments]


from app.services.registration_policy import require_advance_registration, require_individual, withdrawal_deadline


class RegistrationService:
    """Service for managing activity registrations."""
    
    # =========================================================================
    # APPLICATION REGISTRATION (QUESTIONNAIRE / REQUIRES APPROVAL)
    # =========================================================================

    @staticmethod
    async def get_application(
        session: AsyncSession,
        activity_id: int,
        student_id: int
    ) -> Optional[ActivityRegistration]:
        """Fetch a specific student's application (registration record)."""
        activity = await session.get(Activity, activity_id)
        if not activity:
            raise NotFoundError("Activity not found")
        require_individual(activity)
        statement = select(ActivityRegistration).where(
            (ActivityRegistration.activity_id == activity_id) &
            (ActivityRegistration.student_id == student_id)
        )
        result = await session.execute(statement)
        return result.scalar_one_or_none()

    @staticmethod
    def _validate_questionnaire_answers(schema: dict, answers: dict) -> None:
        """Validates incoming answers against the schema types and constraints."""
        if not schema or "questions" not in schema:
            return  # No questions to validate

        for q in schema["questions"]:
            q_id = q.get("id")
            if not q_id:
                continue
                
            q_type = q.get("type", "text")
            is_required = q.get("required", True)

            # 1. Check Requirement
            if q_id not in answers or answers[q_id] is None or answers[q_id] == "":
                if is_required:
                    raise ValidationError(f"Missing required answer for question: {q_id}")
                continue  # Skip type validation if not answered and not required

            answer = answers[q_id]

            # 2. Check Type & Constraints
            if q_type == "text":
                if not isinstance(answer, str):
                    raise ValidationError(f"Answer for {q_id} must be text.")
                max_length = q.get("max_length")
                if max_length and len(answer) > max_length:
                    raise ValidationError(f"Answer for {q_id} exceeds maximum length of {max_length} characters.")
            
            elif q_type == "single_choice":
                options = q.get("options", [])
                if answer not in options:
                    raise ValidationError(f"Answer for {q_id} must be one of: {', '.join(options)}")
            
            elif q_type == "multiple_choice":
                if not isinstance(answer, list):
                    raise ValidationError(f"Answer for {q_id} must be a list of choices.")
                valid_options = set(q.get("options", []))
                for item in answer:
                    if item not in valid_options:
                        raise ValidationError(f"Invalid option '{item}' for question {q_id}.")
                        
            elif q_type == "boolean":
                if not isinstance(answer, bool):
                    # Sometimes clients send strings "true"/"false" instead of actual booleans
                    if str(answer).lower() not in ["true", "false"]:
                        raise ValidationError(f"Answer for {q_id} must be true or false.")
                        
            elif q_type == "url":
                if not isinstance(answer, str):
                    raise ValidationError(f"Answer for {q_id} must be a text URL.")
                # Basic URL pattern validation (HTTP/HTTPS)
                url_pattern = re.compile(
                    r'^https?://'  # http:// or https://
                    r'(?:(?:[A-Z0-9](?:[A-Z0-9-]{0,61}[A-Z0-9])?\.)+[A-Z]{2,6}\.?|'  # domain...
                    r'localhost|'  # localhost...
                    r'\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3})' # ...or ip
                    r'(?::\d+)?'  # optional port
                    r'(?:/?|[/?]\S+)$', re.IGNORECASE)
                if not url_pattern.match(answer):
                    raise ValidationError(f"Answer for {q_id} must be a valid HTTP/HTTPS URL.")
                    
            elif q_type == "number":
                try:
                    num_val = float(answer)
                except (ValueError, TypeError):
                    raise ValidationError(f"Answer for {q_id} must be a number.")
                
                # Check optional min/max constraints if President provided them
                min_val = q.get("min")
                max_val = q.get("max")
                if min_val is not None and num_val < min_val:
                    raise ValidationError(f"Answer for {q_id} must be at least {min_val}.")
                if max_val is not None and num_val > max_val:
                    raise ValidationError(f"Answer for {q_id} must be at most {max_val}.")

    @staticmethod
    async def register_application(
        session: AsyncSession,
        activity_id: int,
        student_id: int,
        request: RegistrationApplicationRequest
    ) -> ActivityRegistration:
        """
        Submits a registration application for review.
        Uses standard DB locking since traffic is expected to be lower.
        """
        # Reconcile TEAM siblings before taking cluster root lock
        await ensure_cluster_teams_current(session, activity_id)
        # Lock cluster root first, then target activity
        _host, activity, _ = await lock_cluster_activity(session, activity_id)
        require_individual(activity)
        
        if activity.is_priority_activity:
            raise ValidationError("Priority allocation cannot be combined with manual approval.")

        if not activity.requires_approval:
            raise ValidationError("This activity does not require an application. Use standard registration.")
            
        if activity.status != ActivityStatus.PUBLISHED:
            raise ValidationError("Activity is not open for registration")
            
        now = datetime.now(timezone.utc)
        if activity.registration_open and now < activity.registration_open:
            raise ValidationError("Registration has not opened yet")
        if activity.registration_close and now > activity.registration_close:
            raise ValidationError("Registration has closed")
            
        # Check if already registered or pending
        existing = await session.scalar(
            select(ActivityRegistration)
            .where(ActivityRegistration.activity_id == activity_id)
            .where(ActivityRegistration.student_id == student_id)
        )
        if existing:
            if existing.status in [RegistrationStatus.REGISTERED, RegistrationStatus.PENDING_APPROVAL]:
                raise ConflictError("You have already submitted an application or are registered")
            elif existing.status == RegistrationStatus.WITHDRAWN:
                raise ValidationError("You cannot re-register after withdrawing")
            elif existing.status == RegistrationStatus.CANCELLED:
                raise ValidationError("Your registration was cancelled")
            elif existing.status == RegistrationStatus.REJECTED:
                raise ValidationError("Your application was rejected")

        # Enforce strict single active role per cluster & manual-cancel block
        await assert_student_can_join_role(session, activity_id, student_id)

        # Organization block (DB check: applications are low-traffic, so no Redis needed)
        await BlockService.assert_not_blocked_db(session, activity.org_id, student_id)

        # Validate answers
        RegistrationService._validate_questionnaire_answers(activity.questionnaire_schema, request.questionnaire_answers)

        # Create Pending Registration
        registration = ActivityRegistration(
            activity_id=activity_id,
            student_id=student_id,
            status=RegistrationStatus.PENDING_APPROVAL,
            questionnaire_answers=request.questionnaire_answers
        )
        session.add(registration)
        await session.commit()
        await session.refresh(registration)
        
        return registration

    @staticmethod
    async def get_student_questionnaire_answers(
        session: AsyncSession,
        activity_id: int,
        student_id: int
    ) -> Optional[dict]:
        """Get the questionnaire answers submitted by a student for an activity."""
        activity = await session.get(Activity, activity_id)
        if not activity:
            raise NotFoundError("Activity not found")
        require_individual(activity)
        # Check active registration first
        registration = await session.scalar(
            select(ActivityRegistration)
            .where(ActivityRegistration.activity_id == activity_id)
            .where(ActivityRegistration.student_id == student_id)
        )
        if registration:
            return registration.questionnaire_answers
            
        # Check waitlist if registration not found
        waitlist = await session.scalar(
            select(RegistrationWaitlist)
            .where(RegistrationWaitlist.activity_id == activity_id)
            .where(RegistrationWaitlist.student_id == student_id)
        )
        if waitlist:
            return waitlist.questionnaire_answers
            
        raise NotFoundError("Registration not found")

    @staticmethod
    async def update_student_questionnaire_answers(
        session: AsyncSession,
        activity_id: int,
        student_id: int,
        answers: dict
    ) -> dict:
        """Update the questionnaire answers submitted by a student for an activity."""
        # 1. Fetch activity to get schema
        activity = await session.get(Activity, activity_id)
        if not activity:
            raise NotFoundError("Activity not found")
        require_individual(activity)
            
        if not activity.requires_approval:
            raise ValidationError("This activity does not require a questionnaire.")
            
        # 2. Validate new answers against schema
        RegistrationService._validate_questionnaire_answers(activity.questionnaire_schema, answers)
        
        # 3. Update registration or waitlist
        registration = await session.scalar(
            select(ActivityRegistration)
            .where(ActivityRegistration.activity_id == activity_id)
            .where(ActivityRegistration.student_id == student_id)
        )
        if registration:
            registration.questionnaire_answers = answers
            await session.commit()
            return answers
            
        waitlist = await session.scalar(
            select(RegistrationWaitlist)
            .where(RegistrationWaitlist.activity_id == activity_id)
            .where(RegistrationWaitlist.student_id == student_id)
        )
        if waitlist:
            waitlist.questionnaire_answers = answers
            await session.commit()
            return answers
            
        raise NotFoundError("Registration not found")

    @staticmethod
    async def review_application(
        session: AsyncSession,
        activity_id: int,
        registration_id: int,
        reviewer_id: str,
        request: ApplicationReviewRequest
    ) -> ActivityRegistration:
        """
        President explicitly approves or rejects an application.
        Approval means checking capacity and officially registering them.
        """
        # Reconcile TEAM siblings before taking cluster root lock
        await ensure_cluster_teams_current(session, activity_id)
        # Lock cluster root first, then target activity
        _host, activity, _ = await lock_cluster_activity(session, activity_id)
        require_individual(activity)
        if activity.is_priority_activity:
            raise ValidationError("Priority allocation cannot be combined with manual approval.")

        registration = await session.scalar(
            select(ActivityRegistration)
            .where(ActivityRegistration.id == registration_id)
            .where(ActivityRegistration.activity_id == activity_id)
            .with_for_update(of=ActivityRegistration)
        )
        if not registration:
            raise NotFoundError("Registration not found")

        if registration.status != RegistrationStatus.PENDING_APPROVAL:
            raise ValidationError(f"Cannot review registration with status {registration.status}")

        now = datetime.now(timezone.utc)
        
        if request.is_approved:
            # Re-verify single-role exclusivity under the Host root lock before approving
            await assert_student_can_join_role(session, activity_id, registration.student_id)
            if activity.max_participants is not None:
                # Count current registered
                current_registered = await session.scalar(
                    select(func.count(ActivityRegistration.id))
                    .where(ActivityRegistration.activity_id == activity_id)
                    .where(ActivityRegistration.status == RegistrationStatus.REGISTERED)
                )
                if current_registered >= activity.max_participants:
                    # Capacity is full, check if waitlist is enabled
                    if activity.has_waitlist:
                        # Convert to waitlist entry
                        waitlist_entry = RegistrationWaitlist(
                            activity_id=activity_id,
                            student_id=registration.student_id,
                            status=WaitlistStatus.WAITING,
                            joined_at=now,
                            questionnaire_answers=registration.questionnaire_answers
                        )
                        session.add(waitlist_entry)
                        
                        # We delete the pending application since it's now officially tracked in the Waitlist table
                        # and we no longer need the duplicate trace!
                        await session.delete(registration)
                        await session.commit()
                        
                        return waitlist_entry
                    else:
                        raise ValidationError("Cannot approve: Activity has reached maximum participants capacity and waitlist is not enabled")

            registration.status = RegistrationStatus.REGISTERED
        else:
            registration.status = RegistrationStatus.REJECTED

        registration.reviewed_by = reviewer_id
        registration.reviewed_at = now
        registration.review_note = request.review_note

        await session.commit()
        await session.refresh(registration)

        return registration

    # =========================================================================
    # ATOMIC REGISTRATION (REDIS-FIRST)
    # =========================================================================

    @staticmethod
    async def register_atomic(
        redis_client: redis.Redis,
        activity_id: int,
        student_id: int,
        session: Optional[AsyncSession] = None,
        invite_token: Optional[str] = None
    ) -> RegistrationAtomicResponse:
        """
        Performs high-concurrency atomic registration using Redis Lua.
        Decides REGISTERED vs WAITLIST status instantly using cached config.
        
        **Zero-DB Design**: This method does NOT query the database for normal registration.
        It relies on:
        1. Config cached in Redis (activity:{id}:config)
        2. Student ID from JWT (passed in)
        3. Receipt check for idempotency/status (handled by Lua)
        
        **Member Invite Flow** (optional):
        If invite_token is provided, validates org membership (requires DB query).
        """
        # Track if member invite is being used
        used_member_invite = False
        # Reuse the caller session for checks that need PostgreSQL.
        caller_session = session
        # 1. Fetch Activity Config from Redis
        # This replaces the DB query for Activity + Checks
        config_key = f"activity:{activity_id}:config"
        config = await redis_client.hgetall(config_key)
        
        if not config:
            # CACHE MISS / COLD START
            # Attempt to auto-warm the cache. This handles cases where Redis was flushed
            # or the cache expired but registration is still technically open.
            
            # Use local import to avoid circular dependency
            from app.services.activity_service import ActivityService
            from app.core.database import async_session_maker
            
            async with async_session_maker() as warm_session:
                activity = await warm_session.get(Activity, activity_id)
                if not activity or activity.status != ActivityStatus.PUBLISHED:
                     raise ValidationError(
                        "Registration not available. Activity might not be published."
                    )
                require_advance_registration(activity.entry_mode)
                
                # Warm up the cache
                await ActivityService.warm_activity_cache(
                    session=warm_session,
                    redis_client=redis_client,
                    activity_id=activity_id
                )
            
            # Retry fetching config
            config = await redis_client.hgetall(config_key)
            if not config:
                raise ValidationError("Failed to initialize registration configuration.")
            
        require_advance_registration(config.get("entry_mode", ActivityEntryMode.REGISTERED))
        if config.get("registration_mode", "INDIVIDUAL") == "TEAM":
            raise ValidationError("Use the team registration endpoint.", details={"code": "TEAM_REGISTRATION_REQUIRED"})

        # Parse Config (Stored as strings)
        max_p = int(config["max_participants"])
        wl_max = int(config["waitlist_max"])
        has_waitlist = int(config.get("has_waitlist", 1))  # Default to enabled for backward compatibility
        
        # Check registration close time (if set)
        if config.get("registration_close"):
            try:
                reg_close = datetime.fromisoformat(config["registration_close"])
                if datetime.now(timezone.utc) > reg_close:
                    raise ValidationError("Registration has closed.")
            except (ValueError, TypeError):
                pass

        # Check registration open time (if set)
        if config.get("registration_open"):
            try:
                reg_open = datetime.fromisoformat(config["registration_open"])
                if datetime.now(timezone.utc) < reg_open:
                    raise ValidationError(f"Registration has not opened yet. Opens at {reg_open.strftime('%Y-%m-%d %H:%M %Z')}.")
            except (ValueError, TypeError):
                pass

        # =================================================================
        # ORGANIZATION BLOCK CHECK
        # Students already holding a receipt keep their registration (blocks never
        # touch existing registrations), so only check students without one.
        # Hot path stays Redis-only; a cold org cache falls back to Postgres.
        # =================================================================
        if not await redis_client.hexists(f"activity:{activity_id}:participants", str(student_id)):
            cached_org_id = config.get("org_id")
            org_id = (
                int(cached_org_id)
                if cached_org_id
                else await BlockService.get_activity_org_id(redis_client, activity_id)
            )
            await BlockService.assert_not_blocked(
                caller_session, redis_client, org_id, student_id
            )

        # =================================================================
        # MEMBER INVITE VALIDATION (Optional)
        # If invite_token is provided, validate it before proceeding
        # =================================================================
        if invite_token:
            # Import here to avoid circular dependency
            from app.services.member_invite_service import MemberInviteService
            from app.core.database import async_session_maker
            
            # We need a DB session for membership validation
            # If session wasn't provided, create one
            if session is None:
                async with async_session_maker() as db_session:
                    activity = await db_session.get(Activity, activity_id)
                    if not activity:
                        raise ValidationError("Activity not found.")
                    
                    # Validate invite token and org membership
                    await MemberInviteService.validate_invite_for_registration(
                        session=db_session,
                        activity=activity,
                        student_id=student_id,
                        invite_token=invite_token
                    )
                    used_member_invite = True
            else:
                activity = await session.get(Activity, activity_id)
                if not activity:
                    raise ValidationError("Activity not found.")
                
                # Validate invite token and org membership
                await MemberInviteService.validate_invite_for_registration(
                    session=session,
                    activity=activity,
                    student_id=student_id,
                    invite_token=invite_token
                )
                used_member_invite = True

        # =================================================================
        # COMPETITION PLATFORM VALIDATION (Zero-DB)
        # =================================================================
        # Redis hget might return bytes. Standardize to str.
        req_platform = config.get("required_platform_for_competition")
        if isinstance(req_platform, bytes):
            req_platform = req_platform.decode("utf-8")
            
        if req_platform and req_platform.strip():
            platform_name = req_platform.strip()
            
            # Check student platforms in Redis (no DB hit)
            student_platforms_key = f"student:{student_id}:platforms"
            has_platform = await redis_client.hexists(student_platforms_key, platform_name)
            
            if not has_platform:
                raise ValidationError(
                    f"This activity requires a {platform_name} profile. "
                    "Please link your account in your profile settings before registering."
                )

        priority_departments = json.loads(config.get("priority_departments", "[]") or "[]")
        priority_levels = json.loads(config.get("priority_academic_levels", "[]") or "[]")
        is_priority_activity = bool(priority_departments or priority_levels)
        major_match = level_match = False
        if is_priority_activity:
            from app.core.database import async_session_maker
            async def read_snapshot(db):
                student = await db.get(Student, student_id)
                if not student:
                    raise ValidationError("Student profile not found.")
                activity = await db.get(Activity, activity_id)
                if activity and activity.requires_approval:
                    raise ValidationError("Priority allocation cannot be combined with manual approval.")
                return (is_student_priority(student.department, priority_departments),
                        student.academic_level in priority_levels if student.academic_level else False)
            if caller_session is not None:
                major_match, level_match = await read_snapshot(caller_session)
            else:
                async with async_session_maker() as db:
                    major_match, level_match = await read_snapshot(db)

        # =================================================================
        # CLUSTER SINGLE-ROLE EXCLUSIVITY PREFLIGHT (Redis + DB siblings)
        # Standalone activities have cluster_host_id == "" and pay zero cost.
        # =================================================================
        participants_key = f"activity:{activity_id}:participants"
        cluster_host_id = (config.get("cluster_host_id") or "").strip()
        has_db_siblings = (config.get("has_db_siblings") or "0") == "1"
        sibling_keys: list[str] = []
        already_has_receipt = bool(await redis_client.hexists(participants_key, str(student_id)))

        if cluster_host_id and not already_has_receipt:
            member_ids_raw = await redis_client.smembers(f"cluster:{cluster_host_id}:members")
            sibling_ids_sorted = sorted(
                int(mid) for mid in member_ids_raw if str(mid).isdigit() and int(mid) != activity_id
            )
            sibling_keys = [f"activity:{sid}:participants" for sid in sibling_ids_sorted]
            any_cold_sibling = False
            if not has_db_siblings:
                for sid in sibling_ids_sorted:
                    if not await redis_client.exists(f"activity:{sid}:warmed"):
                        any_cold_sibling = True
                        break
            if has_db_siblings or any_cold_sibling:
                from app.core.database import async_session_maker
                if caller_session is not None:
                    await ensure_cluster_teams_current(caller_session, activity_id)
                    await assert_student_can_join_role(
                        caller_session, activity_id, student_id, redis_client=redis_client
                    )
                else:
                    async with async_session_maker() as db:
                        await ensure_cluster_teams_current(db, activity_id)
                        await assert_student_can_join_role(
                            db, activity_id, student_id, redis_client=redis_client
                        )

        # 2. Prepare keys and arguments
        count_key = f"activity:{activity_id}:count"
        stream_key = settings.REDIS_REGISTRATION_STREAM
        ticket_seq_key = f"activity:{activity_id}:ticket_seq"

        # Calculate Waitlist Limit for the script
        script_max_p = max_p
        script_wl_limit = -1 # Default unlimited
        
        if max_p != -1:
            if wl_max != -1:
                script_wl_limit = max_p + wl_max
            else:
                script_wl_limit = -1
        else:
            script_wl_limit = -1

        # 3. Execute Lua Script
        script = redis_client.register_script(ATOMIC_REGISTRATION_SCRIPT)
        
        # TTL for expiration (not used by Lua HSET but passed for compatibility)
        expiry_ttl = 60 * 60 * 24
        
        result_json = await script(
            keys=[count_key, participants_key, stream_key, ticket_seq_key, *sibling_keys],
            args=[
                script_max_p,
                script_wl_limit,
                student_id,
                activity_id,
                expiry_ttl,
                has_waitlist,
                int(is_priority_activity), int(major_match), int(level_match), int(used_member_invite),
                datetime.fromisoformat(config["registration_close"]).timestamp() if config.get("registration_close") else 0,
                datetime.fromisoformat(config["registration_open"]).timestamp() if config.get("registration_open") else 0,
            ]
        )

        result_data = json.loads(result_json)

        # 4. Handle Errors (e.g., FULL, ALREADY_IN_OTHER_ROLE, CANCELLED_FROM_EVENT)
        if "error" in result_data:
            err_code = result_data["error"]
            if err_code == "ALREADY_IN_OTHER_ROLE":
                active_aid = result_data.get("active_activity_id")
                active_label = None
                if active_aid is not None:
                    active_label = await redis_client.hget(f"activity:{active_aid}:config", "role_label")
                raise ConflictError(
                    result_data["message"],
                    details={
                        "error_code": "ALREADY_IN_OTHER_ROLE",
                        "code": "ALREADY_IN_OTHER_ROLE",
                        "active_activity_id": active_aid,
                        "active_role_label": active_label or "Participant",
                    },
                )
            if err_code == "CANCELLED_FROM_EVENT":
                raise AuthorizationError(
                    result_data["message"],
                    details={
                        "error_code": "CANCELLED_FROM_EVENT",
                        "code": "CANCELLED_FROM_EVENT",
                    },
                )
            raise ValidationError(result_data["message"])

        # Lua returns the original receipt on a duplicate, including immutable flags.
        dt = datetime.fromtimestamp(result_data["registered_at_sec"], tz=timezone.utc).replace(
            microsecond=result_data.get("registered_at_micro", 0))
        status = result_data["status"]
        waitlist_position = None
        scheduled_at = None
        if is_priority_activity and config.get("registration_close"):
            scheduled_at = datetime.fromisoformat(config["registration_close"]) + timedelta(seconds=60)
        if status == "PENDING_PRIORITY":
            message = "Application accepted. Allocation is scheduled for registration close + 60 seconds."
        elif status == "REGISTERED":
            message = ("Successfully registered with organization member priority!"
                       if result_data.get("used_member_invite", False) else "Successfully registered!")
        elif status == "WAITLIST":
            if script_max_p != -1:
                waitlist_position = result_data["ticket_number"] - script_max_p
                message = f"Activity is full. You are #{waitlist_position} on the waitlist."
            else:
                message = "Added to waitlist."
        else:
            message = "This application is no longer active; reapplication is not allowed."
        return RegistrationAtomicResponse(
            status=status, ticket_number=result_data["ticket_number"],
            waitlist_position=waitlist_position, registered_at=dt,
            activity_id=result_data["activity_id"], student_id=result_data["student_id"],
            message=message, is_priority_activity=is_priority_activity,
            is_student_priority=result_data.get("is_priority", False),
            is_student_level_priority=result_data.get("is_level_priority", False),
            final_position_at=scheduled_at,
            used_member_invite=result_data.get("used_member_invite", False),
        )

    @staticmethod
    async def get_registration_receipt(
        redis_client: redis.Redis,
        activity_id: int,
        student_id: int
    ) -> Optional[dict]:
        """
        Retrieves the registration receipt from Redis participants hash.
        Used to provide instant feedback while the DB worker is still processing.
        """
        participants_key = f"activity:{activity_id}:participants"
        receipt_json = await redis_client.hget(participants_key, str(student_id))
        
        if receipt_json:
            return json.loads(receipt_json)
        return None

    @staticmethod
    async def save_atomic_registration(session: AsyncSession, payload: dict) -> bool:
        """Backward-compatible bool wrapper around `save_atomic_registration_outcome`."""
        outcome = await RegistrationService.save_atomic_registration_outcome(
            session, payload
        )
        return outcome == AtomicSaveOutcome.SAVED

    @staticmethod
    async def save_atomic_registration_outcome(
        session: AsyncSession, payload: dict
    ) -> AtomicSaveOutcome:
        """Persist one accepted event.

        Returns tri-state AtomicSaveOutcome:
        - SAVED: persisted or idempotently present
        - OTHER_ROLE_CONFLICT: raced with another active role in the cluster
          (worker must HDEL + DECR with no permanent CANCELLED tombstone)
        - PERMANENT_REJECT: permanently invalid (block, full, wrong mode, manual cancel)
        """
        status = payload["status"]
        activity_id, student_id = payload["activity_id"], payload["student_id"]
        dt = datetime.fromtimestamp(payload["registered_at_sec"], tz=timezone.utc).replace(
            microsecond=payload.get("registered_at_micro", 0))
        try:
            try:
                _host, activity, _ = await lock_cluster_activity(session, activity_id)
            except NotFoundError:
                await session.rollback()
                return AtomicSaveOutcome.PERMANENT_REJECT
            if activity.registration_mode == "TEAM" or activity.entry_mode == ActivityEntryMode.WALK_IN:
                await session.rollback()
                return AtomicSaveOutcome.PERMANENT_REJECT
            existing = (await session.exec(select(ActivityRegistration).where(
                ActivityRegistration.activity_id == activity_id,
                ActivityRegistration.student_id == student_id))).first()
            waitlist = (await session.exec(select(RegistrationWaitlist).where(
                RegistrationWaitlist.activity_id == activity_id,
                RegistrationWaitlist.student_id == student_id))).first()
            if existing or waitlist:
                await session.commit()
                return AtomicSaveOutcome.SAVED
            if not await session.get(Student, student_id):
                await session.rollback()
                return AtomicSaveOutcome.PERMANENT_REJECT
            active_event = status in ("REGISTERED", "WAITLIST", "PENDING_PRIORITY")
            if active_event:
                other_role = await find_other_active_role(session, activity_id, student_id)
                if other_role is not None:
                    await session.rollback()
                    return AtomicSaveOutcome.OTHER_ROLE_CONFLICT
                if await has_manual_organizer_cancellation_in_siblings(
                    session, activity_id, student_id
                ):
                    await session.rollback()
                    return AtomicSaveOutcome.PERMANENT_REJECT
                reason = await BlockService.get_block_reason_from_db(
                    session, activity.org_id, student_id, at=dt)
                if reason:
                    await session.rollback()
                    return AtomicSaveOutcome.PERMANENT_REJECT
            snapshots = dict(
                is_priority=payload.get("is_priority", False),
                is_level_priority=payload.get("is_level_priority", False),
                used_member_invite=payload.get("used_member_invite", False),
                ticket_number=payload.get("ticket_number"),
            )
            if active_event and activity.is_priority_activity:
                # Acceptance time, not worker time, determines deadline eligibility.
                registration = ActivityRegistration(
                    activity_id=activity_id, student_id=student_id,
                    status=RegistrationStatus.PENDING_PRIORITY, registered_at=dt, **snapshots)
                session.add(registration)
                if activity.priority_finalized_at:
                    logging.getLogger(__name__).error(
                        "Late priority application retained for reconciliation: activity=%s student=%s ticket=%s",
                        activity_id, student_id, payload.get("ticket_number"))
            elif status == "REGISTERED":
                count = (await session.exec(select(func.count(ActivityRegistration.id)).where(
                    ActivityRegistration.activity_id == activity_id,
                    ActivityRegistration.status == RegistrationStatus.REGISTERED))).one()
                if activity.max_participants is not None and count >= activity.max_participants:
                    await session.rollback()
                    return AtomicSaveOutcome.PERMANENT_REJECT
                session.add(ActivityRegistration(activity_id=activity_id, student_id=student_id,
                    status=RegistrationStatus.REGISTERED, registered_at=dt, **snapshots))
            elif status == "WAITLIST":
                count = (await session.exec(select(func.count(RegistrationWaitlist.id)).where(
                    RegistrationWaitlist.activity_id == activity_id,
                    RegistrationWaitlist.status == WaitlistStatus.WAITING))).one()
                if not activity.has_waitlist or (activity.waitlist_max is not None and count >= activity.waitlist_max):
                    await session.rollback()
                    return AtomicSaveOutcome.PERMANENT_REJECT
                session.add(RegistrationWaitlist(activity_id=activity_id, student_id=student_id,
                    joined_at=dt, **snapshots))
            elif status in ("WITHDRAWN", "CANCELLED"):
                withdrawn = status == "WITHDRAWN"
                session.add(ActivityRegistration(activity_id=activity_id, student_id=student_id,
                    status=RegistrationStatus(status), registered_at=dt,
                    withdrawn_at=dt if withdrawn else None, cancelled_at=None if withdrawn else dt,
                    cancellation_reason="Fast-path cancellation during burst", **snapshots))
            elif status in ("WAITLIST_CANCELLED", "LEFT_WAITLIST"):
                session.add(RegistrationWaitlist(activity_id=activity_id, student_id=student_id,
                    status=WaitlistStatus.CANCELLED, joined_at=dt, **snapshots))
            else:
                # Unknown/new payload versions must remain recoverable, never discarded.
                raise ValueError(f"Unsupported registration event status: {status}")
            await session.commit()
            return AtomicSaveOutcome.SAVED
        except IntegrityError as exc:
            await session.rollback()
            orig = getattr(exc, "orig", None)
            constraint_name = (
                getattr(orig, "constraint_name", None)
                or getattr(getattr(orig, "__cause__", None), "constraint_name", None)
                or getattr(getattr(orig, "diag", None), "constraint_name", None)
                or ""
            )
            if (
                str(constraint_name) == "ck_cluster_single_active_role"
                or "ck_cluster_single_active_role" in str(orig)
            ):
                return AtomicSaveOutcome.OTHER_ROLE_CONFLICT
            raise
        except Exception:
            await session.rollback()
            raise

    # =========================================================================
    # MAIN REGISTRATION FLOW (LEGACY/FALLBACK)
    # =========================================================================
    
    @staticmethod
    async def register_for_activity(
        session: AsyncSession,
        activity_id: int,
        student_id: int
    ) -> RegistrationResultResponse:
        """
        Register a student for an activity.
        
        Uses two-phase approach:
        - Phase 1: Quick validation (no lock) - fail fast for common errors
        - Phase 2: Capacity check with lock - ensures accurate count
        
        Args:
            session: Database session
            activity_id: Activity to register for
            student_id: Student registering
            
        Returns:
            RegistrationResultResponse with registration or waitlist entry
            
        Raises:
            NotFoundError: Activity doesn't exist
            ValidationError: Activity not published, window closed, etc.
            ConflictError: Already registered
        """
        # =====================================================================
        # PHASE 1: Quick Validation (NO LOCK)
        # Fail fast for common errors without acquiring expensive locks
        # =====================================================================
        
        # 1. Fetch activity (simple SELECT)
        activity = await session.get(Activity, activity_id)
        if not activity:
            raise NotFoundError(f"Activity with id {activity_id} not found")
        require_individual(activity)
        
        if activity.is_priority_activity:
            raise ValidationError("Priority activities must use the shared atomic registration endpoint.")

        # 2. Check activity is published
        if activity.status != ActivityStatus.PUBLISHED:
            raise ValidationError(
                f"Cannot register for activity with status '{activity.status.value}'. "
                "Only PUBLISHED activities accept registrations."
            )
        
        # 3. Check registration window
        now = datetime.now(timezone.utc)
        if activity.registration_open and now < ensure_timezone_aware(activity.registration_open): # type: ignore
            raise ValidationError(
                f"Registration opens on {activity.registration_open.strftime('%Y-%m-%d %H:%M')}. "
                "Please try again later."
            )
        if activity.registration_close and now > ensure_timezone_aware(activity.registration_close): # type: ignore
            raise ValidationError(
                f"Registration closed on {activity.registration_close.strftime('%Y-%m-%d %H:%M')}."
            )
        
        # 4. Check for existing registration (including withdrawn)
        existing_reg = await RegistrationService._get_existing_registration(
            session, activity_id, student_id
        )
        if existing_reg:
            if existing_reg.status == RegistrationStatus.WITHDRAWN:
                raise ValidationError(
                    "You previously withdrew from this activity. "
                    "Re-registration is not allowed."
                )
            if existing_reg.status == RegistrationStatus.REGISTERED:
                raise ConflictError("You are already registered for this activity.")
            if existing_reg.status == RegistrationStatus.CANCELLED:
                raise ValidationError(
                    "Your registration was cancelled. "
                    "Please contact the organizers for more information."
                )
        
        # 5. Check if already on waitlist (only if waitlist is enabled)
        # Since has_waitlist is set at creation and never changes, we can skip
        # the query entirely if waitlist is disabled (no entries can exist).
        if activity.has_waitlist:
            existing_waitlist = await RegistrationService._get_existing_waitlist_entry(
                session, activity_id, student_id
            )
            if existing_waitlist:
                if existing_waitlist.status == WaitlistStatus.WAITING:
                    # Calculate position dynamically
                    position = await RegistrationService._calculate_waitlist_position(
                        session, activity_id, student_id
                    )
                    raise ConflictError(
                        f"You are already on the waitlist at position {position}."
                    )
                if existing_waitlist.status == WaitlistStatus.CANCELLED:
                    raise ValidationError(
                        "You previously left the waitlist for this activity. "
                        "Re-registration is not allowed."
                    )
        
        # 5b. Organization block (covers both registering and joining the waitlist)
        await BlockService.assert_not_blocked_db(session, activity.org_id, student_id)
        
        # =====================================================================
        # PHASE 2: Capacity Check (WITH LOCK)
        # Only reached if all quick checks pass
        # =====================================================================
        
        # 6. Reconcile TEAM siblings before lock, then lock cluster root first
        await ensure_cluster_teams_current(session, activity_id)
        _host, locked_activity, _ = await lock_cluster_activity(session, activity_id)
        await assert_student_can_join_role(session, activity_id, student_id)
        
        # 7. Count current registrations (accurate because we hold the lock)
        current_count = await RegistrationService._count_active_registrations(
            session, activity_id
        )

        # 8. Check waitlist status
        # If there are people waiting, new users must join the waitlist (FIFO),
        # even if there is a spot available (it belongs to the first person in line).
        waitlist_count = await RegistrationService._count_waiting_entries(
            session, activity_id
        )
        
        # 9. Make decision based on capacity and waitlist
        # Can register if:
        # 1. Unlimited capacity OR
        # 2. Has capacity AND No one is waiting
        can_register = (
            locked_activity.max_participants is None or 
            (current_count < locked_activity.max_participants and waitlist_count == 0)
        )
        
        if can_register:
            # ✅ Spot available - register the student
            registration = ActivityRegistration(
                activity_id=activity_id,
                student_id=student_id,
                status=RegistrationStatus.REGISTERED,
                registered_at=datetime.now(timezone.utc)
            )
            session.add(registration)
            await session.commit()
            await session.refresh(registration)
            
            return RegistrationResultResponse(
                success=True,
                message="Successfully registered for the activity!",
                is_registered=True,
                registration=RegistrationResponse(
                    id=registration.id,  # type: ignore
                    activity_id=registration.activity_id,
                    student_id=registration.student_id,
                    status=registration.status,
                    registered_at=registration.registered_at,
                    activity_title=locked_activity.title,
                    activity_status=locked_activity.status,
                    activity_start_date=locked_activity.start_date,
                    activity_end_date=locked_activity.end_date
                )
            )
        else:
            # Activity is full - check waitlist
            if not locked_activity.has_waitlist:
                raise ValidationError(
                    "This activity is full and does not have a waitlist."
                )
            
            # Check waitlist capacity (reuse waitlist_count from step 8)
            if locked_activity.waitlist_max is not None:
                if waitlist_count >= locked_activity.waitlist_max:
                    raise ValidationError(
                        "This activity is full and the waitlist is also full."
                    )
            
            # Add to waitlist
            waitlist_entry = await RegistrationService._add_to_waitlist(
                session, activity_id, student_id
            )
            
            # Calculate position dynamically based on joined_at ordering
            position = await RegistrationService._calculate_waitlist_position(
                session, activity_id, student_id
            )
            
            return RegistrationResultResponse(
                success=True,
                message=f"Activity is full. You have been added to the waitlist at position {position}.",
                is_registered=False,
                waitlist_entry=WaitlistPositionResponse(
                    id=waitlist_entry.id,  # type: ignore
                    activity_id=waitlist_entry.activity_id,
                    student_id=waitlist_entry.student_id,
                    position=position or 1,  # Should never be None after adding, but provide fallback
                    status=waitlist_entry.status,
                    joined_at=waitlist_entry.joined_at,
                    activity_title=locked_activity.title,
                    activity_status=locked_activity.status
                )
            )
    
    # =========================================================================
    # WITHDRAWAL
    # =========================================================================
    
    @staticmethod
    async def withdraw_registration(session: AsyncSession, redis_client: redis.Redis,
                                    activity_id: int, student_id: int) -> WithdrawResponse:
        # Lock cluster root first so withdrawal serializes cleanly with Host cascades & persistence
        _host, activity, _ = await lock_cluster_activity(session, activity_id)
        require_individual(activity)
        if activity.status not in (ActivityStatus.PUBLISHED, ActivityStatus.ACTIVE):
            raise ValidationError(f"Cannot withdraw from activity with status '{activity.status.value}'.")
        now = datetime.now(timezone.utc)
        if activity.start_date and now >= withdrawal_deadline(activity.start_date):
            raise ValidationError("Withdrawal deadline has passed.")
        participants_key = f"activity:{activity_id}:participants"
        receipt_json = await redis_client.hget(participants_key, str(student_id))
        receipt = json.loads(receipt_json) if receipt_json else None
        registration = (await session.exec(select(ActivityRegistration).where(
            ActivityRegistration.activity_id == activity_id,
            ActivityRegistration.student_id == student_id))).first()
        was_registered = registration is not None and registration.status == RegistrationStatus.REGISTERED
        fast_path = False
        if registration:
            if registration.status not in (RegistrationStatus.REGISTERED, RegistrationStatus.PENDING_PRIORITY):
                raise NotFoundError("No active registration found for this activity.")
            registration.status = RegistrationStatus.WITHDRAWN
            registration.withdrawn_at = now
        elif (not activity.priority_finalized_at and receipt
              and receipt.get("status") in ("REGISTERED", "PENDING_PRIORITY")):
            fast_path = True
            accepted_at = datetime.fromtimestamp(receipt["registered_at_sec"], tz=timezone.utc).replace(
                microsecond=receipt.get("registered_at_micro", 0))
            # Tombstone also covers withdrawal before the original stream event persists.
            registration = ActivityRegistration(
                activity_id=activity_id, student_id=student_id,
                status=RegistrationStatus.WITHDRAWN, registered_at=accepted_at, withdrawn_at=now,
                ticket_number=receipt.get("ticket_number"), is_priority=receipt.get("is_priority", False),
                is_level_priority=receipt.get("is_level_priority", False),
                used_member_invite=receipt.get("used_member_invite", False),
            )
            session.add(registration)
        else:
            raise NotFoundError("No active registration found for this activity.")
        promoted = (await RegistrationService._promote_from_waitlist(session, activity_id, redis_client)
                    if was_registered else None)
        await session.commit()
        if promoted:
            notify_waitlist_promoted_background(promoted.student_id, activity_id)
        receipt = receipt or {
            "ticket_number": registration.ticket_number or 0,
            "registered_at_sec": int(ensure_timezone_aware(registration.registered_at).timestamp()),
            "registered_at_micro": registration.registered_at.microsecond,
            "activity_id": activity_id, "student_id": student_id,
        }
        receipt["status"] = "WITHDRAWN"
        await redis_client.hset(participants_key, str(student_id), json.dumps(receipt))
        await redis_client.decr(f"activity:{activity_id}:count")
        return WithdrawResponse(registration_id=0 if fast_path else registration.id or 0)

    @staticmethod
    async def leave_waitlist(
        session: AsyncSession,
        redis_client: redis.Redis,
        activity_id: int,
        student_id: int
    ) -> LeaveWaitlistResponse:
        """
        Remove a student from the waitlist.
        
        **Fast Path (Redis)**: If the waitlist entry is still pending in Redis,
        we cancel it there to provide instant feedback.
        """
        _host, activity, _ = await lock_cluster_activity(session, activity_id)
        require_individual(activity)

        # 1. FAST PATH: Check Redis first
        participants_key = f"activity:{activity_id}:participants"
        receipt_json = await redis_client.hget(participants_key, str(student_id))
        
        if receipt_json and not activity.priority_finalized_at:
            receipt = json.loads(receipt_json)
            # Only intercept if it's currently WAITLIST status
            if receipt.get("status") == "WAITLIST":
                # Check DB to confirm it's not already there (Race condition safety)
                stmt = select(RegistrationWaitlist).where(
                    RegistrationWaitlist.activity_id == activity_id,
                    RegistrationWaitlist.student_id == student_id,
                    RegistrationWaitlist.status == WaitlistStatus.WAITING
                )
                result = await session.exec(stmt)
                waitlist_entry = result.first()
                
                if not waitlist_entry:
                    # IT'S PENDING! Mark as LEFT_WAITLIST in Redis
                    receipt["status"] = "LEFT_WAITLIST"
                    await redis_client.hset(participants_key, str(student_id), json.dumps(receipt))
                    
                    # Decrement count (Leaving the system)
                    count_key = f"activity:{activity_id}:count"
                    await redis_client.decr(count_key)
                    
                    return LeaveWaitlistResponse(
                        success=True,
                        message="Removed from waitlist successfully (fast path).",
                        waitlist_entry_id=0
                    )

        # 2. STANDARD PATH: Authority DB Logic (activity already locked above)
        if activity.status != ActivityStatus.PUBLISHED:
            raise ValidationError(
                f"Cannot leave waitlist for activity with status '{activity.status.value}'."
            )
            
        # Validate deadline (same as withdrawal)
        if activity.start_date:
            now = datetime.now(timezone.utc)
            deadline = withdrawal_deadline(activity.start_date)
            
            if now >= ensure_timezone_aware(deadline):
                raise ValidationError(
                    f"Deadline has passed. "
                    f"You cannot leave the waitlist less than {WITHDRAWAL_LOCKDOWN_HOURS} hour(s) before the activity starts."
                )
        
        # Find waitlist entry
        stmt = select(RegistrationWaitlist).where(
            RegistrationWaitlist.activity_id == activity_id,
            RegistrationWaitlist.student_id == student_id,
            RegistrationWaitlist.status == WaitlistStatus.WAITING
        )
        result = await session.exec(stmt)
        waitlist_entry = result.first()
        
        if not waitlist_entry:
            raise NotFoundError(
                "You are not currently on the waitlist for this activity."
            )
            
        # Update status
        waitlist_entry.status = WaitlistStatus.CANCELLED
        session.add(waitlist_entry)
        await session.commit()
        
        # =========================================================
        # REDIS SYNC
        # =========================================================
        receipt_data = {
            "status": "LEFT_WAITLIST",
            "ticket_number": 0,
            "registered_at_sec": int(datetime.now(timezone.utc).timestamp()),
            "registered_at_micro": 0,
            "activity_id": activity_id,
            "student_id": student_id
        }
        await redis_client.hset(participants_key, str(student_id), json.dumps(receipt_data))
        
        # Decrement count
        count_key = f"activity:{activity_id}:count"
        await redis_client.decr(count_key)
        
        assert waitlist_entry.id is not None
        return LeaveWaitlistResponse(
            success=True,
            message="Successfully removed from the waitlist.",
            waitlist_entry_id=waitlist_entry.id
        )
    
    # =========================================================================
    # CANCELLATION (President/Admin)
    # =========================================================================
    
    @staticmethod
    async def cancel_registration(
        session: AsyncSession,
        redis_client: redis.Redis,
        activity_id: int,
        student_id: int,
        cancelled_by_user_id: str,
        reason: str
    ) -> CancelRegistrationResponse:
        """
        Cancel a student's registration (by president/admin).
        
        Args:
            session: Database session
            redis_client: Redis client for state sync
            activity_id: Activity ID
            student_id: Student whose registration to cancel
            cancelled_by_user_id: User ID of the person cancelling
            reason: Reason for cancellation
            
        Returns:
            CancelRegistrationResponse confirming cancellation
            
        Raises:
            NotFoundError: No active registration found
        """
        _host, activity, _ = await lock_cluster_activity(session, activity_id)
        require_individual(activity)
        # Find active registration
        stmt = select(ActivityRegistration).where(
            ActivityRegistration.activity_id == activity_id,
            ActivityRegistration.student_id == student_id,
            ActivityRegistration.status.in_([RegistrationStatus.REGISTERED, RegistrationStatus.PENDING_PRIORITY])
        )
        result = await session.exec(stmt)
        registration = result.first()
        
        if not registration:
            raise NotFoundError(
                f"No active registration found for student {student_id} in this activity."
            )
        
        was_registered = registration.status == RegistrationStatus.REGISTERED
        # Update registration
        registration.status = RegistrationStatus.CANCELLED
        registration.cancelled_at = datetime.now(timezone.utc)
        registration.cancelled_by = cancelled_by_user_id
        registration.cancellation_reason = reason
        
        session.add(registration)
        
        # Promote from waitlist (same transaction + Redis sync)
        promoted = await RegistrationService._promote_from_waitlist(session, activity_id, redis_client) if was_registered else None
        promoted_student_id = promoted.student_id if promoted else None
        
        # Single commit for both cancellation and promotion
        await session.commit()

        # Notify only after the commit succeeded (never SMS about a rolled-back promotion)
        if promoted_student_id is not None:
            notify_waitlist_promoted_background(promoted_student_id, activity_id)
        
        # =========================================================
        # REDIS SYNC: Update State Cache
        # =========================================================
        # Use the participants hash (same pattern as withdraw/leave_waitlist)
        participants_key = f"activity:{activity_id}:participants"
        receipt_data = {
            "status": "CANCELLED",
            "cancelled_by": cancelled_by_user_id,
            "ticket_number": 0,
            "registered_at_sec": int(datetime.now(timezone.utc).timestamp()),
            "registered_at_micro": 0,
            "activity_id": activity_id,
            "student_id": student_id
        }
        await redis_client.hset(participants_key, str(student_id), json.dumps(receipt_data))
        
        # DECR count: One person leaves the system (same logic as withdrawal)
        count_key = f"activity:{activity_id}:count"
        await redis_client.decr(count_key)
        
        assert registration.id is not None
        return CancelRegistrationResponse(
            success=True,
            message=f"Registration cancelled for student {student_id}.",
            registration_id=registration.id,
            student_id=student_id,
            cancelled_by=cancelled_by_user_id,
            reason=reason
        )
    
    # =========================================================================
    # WAITLIST PROMOTION (Internal Helper)
    # =========================================================================
    
    @staticmethod
    async def _promote_from_waitlist(
        session: AsyncSession,
        activity_id: int,
        redis_client: redis.Redis,
        auto_commit: bool = False
    ) -> Optional[ActivityRegistration]:
        """
        Promote the next person from waitlist to registered.
        
        Ordinary activities use FIFO; priority activities use final allocation rank.
        Also updates Redis participant hash to keep it in sync with DB.
        
        Args:
            session: Database session
            activity_id: Activity to promote for
            redis_client: Redis client for syncing participant status
            auto_commit: If True, commits changes. If False, caller is responsible for commit.
                         Default False to support atomic transactions with caller.
        
        ACQUIRES LOCK: Locks the Activity row to serialize promotions
        and prevent race conditions with concurrent registrations/withdrawals.
        """
        # Lock cluster root first, then target activity
        try:
            _host, activity, _ = await lock_cluster_activity(session, activity_id)
        except NotFoundError:
            return None
        require_individual(activity)
        
        
        # Get next waiting entry.
        #
        # Normal activities are FIFO. Priority activities must keep department
        # priority when backfilling seats after finalization; otherwise a
        # demoted non-priority student with an early timestamp can leapfrog
        # priority-department students still waiting.
        priority_departments = activity.priority_departments or []
        waitlist_stmt = (
            select(RegistrationWaitlist, Student.department)
            .join(Student, RegistrationWaitlist.student_id == Student.id)
            .where(
                RegistrationWaitlist.activity_id == activity_id,
                RegistrationWaitlist.status == WaitlistStatus.WAITING
            )
            .order_by(col(RegistrationWaitlist.joined_at).asc())
        )
        result = await session.exec(waitlist_stmt)
        waiting_rows = list(result.all())

        if not waiting_rows:
            return None  # Waitlist is empty

        if activity.is_priority_activity:
            ordered_candidates = sorted(
                waiting_rows,
                key=lambda row: waitlist_sort_key(row[0], row[1], activity),
            )
        else:
            ordered_candidates = waiting_rows

        next_in_queue = None
        next_department = None
        for candidate, cand_dept in ordered_candidates:
            # Skip any student who holds an active sibling role or was manually cancelled in sibling
            if await find_other_active_role(session, activity_id, candidate.student_id) is not None:
                continue
            if await has_manual_organizer_cancellation_in_siblings(
                session, activity_id, candidate.student_id
            ):
                continue
            next_in_queue, next_department = candidate, cand_dept
            break

        if next_in_queue is None:
            return None

        effective_registered_at = (
            ensure_timezone_aware(next_in_queue.joined_at)
            or datetime.now(timezone.utc)
        )
        promoted_at = datetime.now(timezone.utc)
        is_priority_registration = bool(
            priority_departments
            and is_student_priority(next_department, priority_departments)
        )
        
        # Update waitlist entry
        next_in_queue.status = WaitlistStatus.PROMOTED
        next_in_queue.promoted_at = promoted_at
        session.add(next_in_queue)
        
        # Create registration for promoted student
        registration = ActivityRegistration(
            activity_id=activity_id,
            student_id=next_in_queue.student_id,
            status=RegistrationStatus.REGISTERED,
            registered_at=effective_registered_at,
            is_priority=next_in_queue.is_priority if next_in_queue.ticket_number is not None else is_priority_registration,
            is_level_priority=next_in_queue.is_level_priority,
            used_member_invite=next_in_queue.used_member_invite,
            ticket_number=next_in_queue.ticket_number,
            questionnaire_answers=next_in_queue.questionnaire_answers
        )
        session.add(registration)
        
        if auto_commit:
            await session.commit()
            await session.refresh(registration)
        
        # =========================================================
        # REDIS SYNC: Update promoted user's status in Redis
        # =========================================================
        # This is CRITICAL. Without this, the endpoint sees:
        # - Redis: "WAITLIST" (stale)
        # - DB: "REGISTERED" (correct)
        # And incorrectly assumes Redis is more recent (pending sync).
        participants_key = f"activity:{activity_id}:participants"
        receipt_data = {
            "status": "REGISTERED",
            "ticket_number": next_in_queue.ticket_number or 0,
            "registered_at_sec": int(effective_registered_at.timestamp()),
            "registered_at_micro": effective_registered_at.microsecond,
            "activity_id": activity_id,
            "student_id": next_in_queue.student_id
        }
        await redis_client.hset(participants_key, str(next_in_queue.student_id), json.dumps(receipt_data))
        
        # NOTE: We do NOT decrement count here because:
        # - The withdrawing user's DECR already happened in the caller
        # - The promoted user was already counted as part of the system (as WAITLIST)
        # - Total stays: (registered - 1 + promoted) + (waitlist - 1) = same total - 1
        
        # NOTE: The promotion SMS is NOT sent here. This helper runs before the
        # caller's commit, so callers notify after commit using the returned
        # registration (see notify_waitlist_promoted_background).
        
        return registration
    
    # =========================================================================
    # QUERY METHODS
    # =========================================================================
    
    @staticmethod
    async def get_student_registrations(
        session: AsyncSession,
        student_id: int,
        include_withdrawn: bool = False
    ) -> MyRegistrationsResponse:
        """
        Get all registrations and waitlist entries for a student.
        
        Args:
            session: Database session
            student_id: Student ID
            include_withdrawn: Include withdrawn/cancelled registrations
            
        Returns:
            MyRegistrationsResponse with registrations and waitlist entries
        """
        from app.services.team_registration_service import TeamRegistrationService
        team_history = await TeamRegistrationService.student_teams(session, student_id, include_withdrawn)

        # Fetch registrations with activity info
        reg_stmt = (
            select(ActivityRegistration)
            .options(selectinload(ActivityRegistration.activity))  # type: ignore
            .where(ActivityRegistration.student_id == student_id)
        )
        
        if not include_withdrawn:
            reg_stmt = reg_stmt.where(
                ActivityRegistration.status.in_([RegistrationStatus.REGISTERED, RegistrationStatus.PENDING_PRIORITY, RegistrationStatus.NOT_SELECTED])
            )
        
        reg_stmt = reg_stmt.order_by(col(ActivityRegistration.registered_at).desc())
        
        reg_result = await session.exec(reg_stmt)
        registrations = reg_result.all()
        
        # Fetch waitlist entries with activity info
        wait_stmt = (
            select(RegistrationWaitlist)
            .options(selectinload(RegistrationWaitlist.activity))  # type: ignore
            .where(
                RegistrationWaitlist.student_id == student_id,
                RegistrationWaitlist.status == WaitlistStatus.WAITING
            )
            .order_by(col(RegistrationWaitlist.joined_at).desc())
        )
        
        wait_result = await session.exec(wait_stmt)
        waitlist_entries = wait_result.all()
        
        # Build response
        registration_responses = [
            RegistrationResponse(
                id=reg.id,  # type: ignore
                activity_id=reg.activity_id,
                student_id=reg.student_id,
                status=reg.status, ticket_number=reg.ticket_number,
                final_position_at=final_position_at(reg.activity) if reg.activity else None,
                allocation_finalized=bool(reg.activity and reg.activity.priority_finalized_at),
                priority_finalized_at=reg.activity.priority_finalized_at if reg.activity else None,
                used_member_invite=reg.used_member_invite,
                registered_at=reg.registered_at,
                withdrawn_at=reg.withdrawn_at,
                cancelled_at=reg.cancelled_at,
                cancellation_reason=reg.cancellation_reason,
                activity_title=reg.activity.title if reg.activity else None,
                activity_status=reg.activity.status if reg.activity else None,
                activity_start_date=reg.activity.start_date if reg.activity else None,
                activity_end_date=reg.activity.end_date if reg.activity else None
            )
            for reg in registrations
        ]
        
        # Calculate positions for each waitlist entry
        waitlist_responses = []
        for entry in waitlist_entries:
            position = await RegistrationService._calculate_waitlist_position(
                session, entry.activity_id, entry.student_id
            )
            waitlist_responses.append(
                WaitlistPositionResponse(
                    id=entry.id,  # type: ignore
                    activity_id=entry.activity_id,
                    student_id=entry.student_id,
                    position=position or 1,  # Should never be None for WAITING entries, but provide fallback
                    status=entry.status,
                    joined_at=entry.joined_at,
                    promoted_at=entry.promoted_at,
                    activity_title=entry.activity.title if entry.activity else None,
                    activity_status=entry.activity.status if entry.activity else None
                )
            )
        
        return MyRegistrationsResponse(
            team_registrations=team_history,
            registrations=registration_responses,
            waitlist_entries=waitlist_responses,
            total_registered=len([r for r in registration_responses 
                                  if r.status == RegistrationStatus.REGISTERED]),
            total_waitlisted=len(waitlist_responses),
            total_pending_priority=sum(r.status == RegistrationStatus.PENDING_PRIORITY for r in registrations)
        )
    
    @staticmethod
    async def get_activity_registrations(
        session: AsyncSession,
        activity_id: int,
        status_filter: Optional[RegistrationStatus] = None
    ) -> ActivityRegistrationsResponse:
        """
        Get all registrations for an activity (president/admin view).
        
        Args:
            session: Database session
            activity_id: Activity ID
            status_filter: Optional filter by status
            
        Returns:
            ActivityRegistrationsResponse with all registrations and stats
        """
        from app.services.team_registration_service import ensure_team_registration_current
        await ensure_team_registration_current(session, activity_id)

        # Fetch activity
        activity = await session.get(Activity, activity_id)
        if not activity:
            raise NotFoundError(f"Activity with id {activity_id} not found")
        
        # Fetch registrations with student info
        reg_stmt = (
            select(ActivityRegistration)
            .options(
                selectinload(ActivityRegistration.student)  # type: ignore[arg-type]
                .selectinload(Student.user)  # type: ignore[arg-type]
            )
            .where(ActivityRegistration.activity_id == activity_id)
        )
        
        if status_filter:
            reg_stmt = reg_stmt.where(ActivityRegistration.status == status_filter)
        
        reg_stmt = reg_stmt.order_by(col(ActivityRegistration.registered_at).asc())
        
        reg_result = await session.exec(reg_stmt)
        registrations = reg_result.all()
        
        # Fetch waitlist entries with student info
        wait_stmt = (
            select(RegistrationWaitlist)
            .options(
                selectinload(RegistrationWaitlist.student)  # type: ignore[arg-type]
                .selectinload(Student.user)  # type: ignore[arg-type]
            )
            .where(
                RegistrationWaitlist.activity_id == activity_id,
                RegistrationWaitlist.status == WaitlistStatus.WAITING
            )
            .order_by(col(RegistrationWaitlist.joined_at).asc())
        )
        
        wait_result = await session.exec(wait_stmt)
        waitlist_entries = wait_result.all()
        
        # Build response
        registration_infos = [
            ActivityRegistrationInfo(
                id=reg.id,  # type: ignore
                student_id=reg.student_id,
                student_name=reg.student.user.name if reg.student and reg.student.user else "Unknown",
                student_university_id=reg.student.student_id if reg.student else "Unknown",
                student_department=reg.student.department if reg.student else "Unknown",
                student_academic_level=reg.student.academic_level if reg.student else None,
                status=reg.status,
                registered_at=reg.registered_at,
                withdrawn_at=reg.withdrawn_at,
                cancelled_at=reg.cancelled_at,
                cancellation_reason=reg.cancellation_reason,
                questionnaire_answers=reg.questionnaire_answers,
                used_member_invite=reg.used_member_invite
            )
            for reg in registrations
        ]
        
        # Calculate positions for each waitlist entry
        waitlist_infos = []
        for entry in waitlist_entries:
            position = await RegistrationService._calculate_waitlist_position(
                session, activity_id, entry.student_id
            )
            waitlist_infos.append(
                ActivityWaitlistInfo(
                    id=entry.id,  # type: ignore
                    student_id=entry.student_id,
                    student_name=entry.student.user.name if entry.student and entry.student.user else "Unknown",
                    student_university_id=entry.student.student_id if entry.student else "Unknown",
                    student_department=entry.student.department if entry.student else "Unknown",
                    student_academic_level=entry.student.academic_level if entry.student else None,
                    position=position or 1,  # Should never be None for WAITING entries, but provide fallback
                    status=entry.status,
                    joined_at=entry.joined_at,
                    questionnaire_answers=entry.questionnaire_answers
                )
            )
        
        waitlist_infos.sort(key=lambda entry: entry.position)

        # Calculate counts
        registered_count = len([r for r in registrations 
                                if r.status == RegistrationStatus.REGISTERED])
        withdrawn_count = len([r for r in registrations 
                               if r.status == RegistrationStatus.WITHDRAWN])
        cancelled_count = len([r for r in registrations 
                               if r.status == RegistrationStatus.CANCELLED])
        
        # Calculate available spots
        available_spots = None
        if activity.max_participants is not None:
            available_spots = max(0, activity.max_participants - registered_count)
        
        return ActivityRegistrationsResponse(
            registration_mode=activity.registration_mode,
            activity_id=activity_id,
            activity_title=activity.title,
            max_participants=activity.max_participants,
            has_waitlist=activity.has_waitlist,
            waitlist_max=activity.waitlist_max,
            questionnaire_schema=activity.questionnaire_schema,
            registrations=registration_infos,
            waitlist_entries=waitlist_infos,
            pending_priority_count=sum(r.status == RegistrationStatus.PENDING_PRIORITY for r in registrations),
            allocation_finalized=activity.priority_finalized_at is not None,
            priority_finalized_at=activity.priority_finalized_at,
            final_position_at=final_position_at(activity),
            registered_count=registered_count,
            withdrawn_count=withdrawn_count,
            cancelled_count=cancelled_count,
            waitlist_count=len(waitlist_infos),
            available_spots=available_spots
        )
    
    # =========================================================================
    # PUBLIC PARTICIPANT VIEW (FOR ANY AUTHENTICATED USER)
    # =========================================================================
    
    @staticmethod
    async def get_activity_participants(
        session: AsyncSession,
        activity_id: int
    ) -> ActivityParticipantsResponse:
        """
        Get public participant list for an activity.
        
        This is the student-facing view of participants - returns minimal data
        for privacy while maintaining transparency (especially for testing phase).
        
        Differences from get_activity_registrations (president view):
        - No student_university_id (privacy)
        - No registration timestamps (not needed)
        - No withdrawn/cancelled registrations
        - Accessible by ANY authenticated user, not just presidents
        
        Args:
            session: Database session
            activity_id: Activity to view participants for
            
        Returns:
            ActivityParticipantsResponse with minimal participant data
            
        Raises:
            NotFoundError: Activity doesn't exist
        """
        from app.services.team_registration_service import ensure_team_registration_current
        await ensure_team_registration_current(session, activity_id)

        # Fetch activity
        activity = await session.get(Activity, activity_id)
        if not activity:
            raise NotFoundError(f"Activity with id {activity_id} not found")
        
        # Fetch confirmed participants and pending priority applications separately.
        reg_stmt = (
            select(ActivityRegistration)
            .options(
                selectinload(ActivityRegistration.student)  # type: ignore[arg-type]
                .selectinload(Student.user)  # type: ignore[arg-type]
            )
            .where(
                ActivityRegistration.activity_id == activity_id,
                ActivityRegistration.status.in_([
                    RegistrationStatus.REGISTERED, RegistrationStatus.PENDING_PRIORITY
                ])
            )
            .order_by(col(ActivityRegistration.registered_at).asc())
        )
        reg_result = await session.exec(reg_stmt)
        registrations = reg_result.all()
        
        # Build public participant list (minimal data)
        participants = [
            PublicParticipantInfo(
                student_name=reg.student.user.name if reg.student and reg.student.user else "Unknown",
                student_department=reg.student.department if reg.student else None,
                student_academic_level=reg.student.academic_level if reg.student else None,
                registered_at=reg.registered_at
            )
            for reg in registrations
            if reg.status == RegistrationStatus.REGISTERED
        ]

        pending_priority = [
            PublicParticipantInfo(
                student_name=reg.student.user.name if reg.student and reg.student.user else "Unknown",
                student_department=reg.student.department if reg.student else None,
                student_academic_level=reg.student.academic_level if reg.student else None,
                registered_at=reg.registered_at,
            )
            for reg in registrations
            if reg.status == RegistrationStatus.PENDING_PRIORITY and activity.is_priority_activity
        ]
        
        # Fetch waitlist if enabled (WAITING and EXPIRED statuses)
        # Order by joined_at for true FIFO ordering
        waitlist_entries: list[PublicWaitlistEntry] = []
        if activity.has_waitlist:
            wait_stmt = (
                select(RegistrationWaitlist)
                .options(
                    selectinload(RegistrationWaitlist.student)  # type: ignore[arg-type]
                    .selectinload(Student.user)  # type: ignore[arg-type]
                )
                .where(
                    RegistrationWaitlist.activity_id == activity_id,
                    RegistrationWaitlist.status.in_([WaitlistStatus.WAITING, WaitlistStatus.EXPIRED])
                )
                .order_by(col(RegistrationWaitlist.joined_at).asc())
            )
            wait_result = await session.exec(wait_stmt)
            waitlist_data = wait_result.all()
            
            if activity.is_priority_activity:
                waitlist_data = sorted(waitlist_data, key=lambda entry:
                    waitlist_sort_key(entry, entry.student.department if entry.student else None, activity))

            # Generate sequential positions based on chronological FIFO order (joined_at) for everyone
            waitlist_entries = [
                PublicWaitlistEntry(
                    position=idx + 1,
                    student_name=entry.student.user.name if entry.student and entry.student.user else "Unknown",
                    student_department=entry.student.department if entry.student else None,
                    student_academic_level=entry.student.academic_level if entry.student else None,
                    joined_at=entry.joined_at,
                    status=entry.status.value
                )
                for idx, entry in enumerate(waitlist_data)
            ]
        
        # Calculate capacity info
        participant_count = len(participants)
        available_spots = None
        is_full = False
        
        if activity.max_participants is not None:
            available_spots = max(0, activity.max_participants - participant_count)
            is_full = participant_count >= activity.max_participants
        
        team_counts = {}
        if activity.registration_mode == "TEAM":
            from app.services.activity_service import ActivityService
            await ActivityService._team_counts(session, activity)
            team_counts = {k: getattr(activity, k) for k in ("confirmed_team_count", "waitlisted_team_count", "registered_member_count", "capacity_unit", "max_teams", "max_waitlisted_teams")}
        return ActivityParticipantsResponse(
            **team_counts,
            registration_mode=activity.registration_mode,
            activity_id=activity_id,
            activity_title=activity.title,
            max_participants=activity.max_participants,
            participants=participants,
            participant_count=participant_count,
            is_priority_activity=activity.is_priority_activity,
            pending_priority=pending_priority,
            pending_priority_count=len(pending_priority),
            waitlist_enabled=activity.has_waitlist,
            waitlist=waitlist_entries,
            waitlist_count=len(waitlist_entries),
            available_spots=available_spots,
            is_full=is_full
        )
    
    # =========================================================================
    # PRIVATE HELPERS
    # =========================================================================
    
    @staticmethod
    async def _get_existing_registration(
        session: AsyncSession,
        activity_id: int,
        student_id: int
    ) -> Optional[ActivityRegistration]:
        """Get any existing registration (any status) for student/activity."""
        stmt = select(ActivityRegistration).where(
            ActivityRegistration.activity_id == activity_id,
            ActivityRegistration.student_id == student_id
        )
        result = await session.exec(stmt)
        return result.first()
    
    @staticmethod
    async def _get_existing_waitlist_entry(
        session: AsyncSession,
        activity_id: int,
        student_id: int
    ) -> Optional[RegistrationWaitlist]:
        """Get any existing waitlist entry for student/activity."""
        stmt = select(RegistrationWaitlist).where(
            RegistrationWaitlist.activity_id == activity_id,
            RegistrationWaitlist.student_id == student_id
        )
        result = await session.exec(stmt)
        return result.first()
    
    @staticmethod
    async def _count_active_registrations(
        session: AsyncSession,
        activity_id: int
    ) -> int:
        """Count registrations with REGISTERED status."""
        stmt = select(func.count(ActivityRegistration.id)).where(  # type: ignore[arg-type]
            ActivityRegistration.activity_id == activity_id,
            ActivityRegistration.status == RegistrationStatus.REGISTERED
        )
        result = await session.exec(stmt)
        count = result.one()
        return count or 0
    
    @staticmethod
    async def _count_waiting_entries(
        session: AsyncSession,
        activity_id: int
    ) -> int:
        """Count waitlist entries with WAITING status."""
        stmt = select(func.count(RegistrationWaitlist.id)).where(  # type: ignore[arg-type]
            RegistrationWaitlist.activity_id == activity_id,
            RegistrationWaitlist.status == WaitlistStatus.WAITING
        )
        result = await session.exec(stmt)
        count = result.one()
        return count or 0
    
    @staticmethod
    async def _calculate_waitlist_position(
        session: AsyncSession,
        activity_id: int,
        student_id: int
    ) -> Optional[int]:
        """
        Calculate position among active waiters using the shared queue order.

        Priority activities preserve final allocation rank; ordinary activities use FIFO.
        Returns None if student is not on waitlist or not WAITING.
        
        Args:
            session: Database session
            activity_id: Activity ID
            student_id: Student ID
            
        Returns:
            Position in queue (1-based), or None if not on waitlist
        """
        # Get the student's waitlist entry
        stmt = select(RegistrationWaitlist).where(
            RegistrationWaitlist.activity_id == activity_id,
            RegistrationWaitlist.student_id == student_id,
            RegistrationWaitlist.status == WaitlistStatus.WAITING
        )
        result = await session.exec(stmt)
        entry = result.first()
        
        if not entry:
            return None

        activity = await session.get(Activity, activity_id)
        rows = (await session.exec(select(RegistrationWaitlist, Student.department)
            .join(Student, RegistrationWaitlist.student_id == Student.id)
            .where(RegistrationWaitlist.activity_id == activity_id,
                   RegistrationWaitlist.status == WaitlistStatus.WAITING))).all()
        if activity and activity.is_priority_activity:
            ordered = sorted(rows, key=lambda row: waitlist_sort_key(row[0], row[1], activity))
        else:
            ordered = sorted(rows, key=lambda row: (ensure_timezone_aware(row[0].joined_at), row[0].id))
        return next((index for index, (waiting, _) in enumerate(ordered, 1) if waiting.id == entry.id), None)

    @staticmethod
    async def _add_to_waitlist(
        session: AsyncSession,
        activity_id: int,
        student_id: int
    ) -> RegistrationWaitlist:
        """
        Add a student to the waitlist.
        
        Position is calculated dynamically based on joined_at ordering (FIFO).
        No position field is stored - it's computed on-demand when needed.
        """
        guarded_activity = await session.get(Activity, activity_id)
        if guarded_activity:
            require_individual(guarded_activity)

        waitlist_entry = RegistrationWaitlist(
            activity_id=activity_id,
            student_id=student_id,
            status=WaitlistStatus.WAITING,
            joined_at=datetime.now(timezone.utc)
        )
        
        session.add(waitlist_entry)
        await session.commit()
        await session.refresh(waitlist_entry)
        
        return waitlist_entry


# Create singleton instance for convenience
registration_service = RegistrationService()
