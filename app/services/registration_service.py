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
import json
import redis.asyncio as redis
from datetime import datetime, timezone, timedelta
from typing import Optional
from sqlmodel import select, func, col, update
from sqlmodel.ext.asyncio.session import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import settings
from app.core.lua_scripts import ATOMIC_REGISTRATION_SCRIPT
from app.core.constants import WITHDRAWAL_LOCKDOWN_HOURS
from app.models.activity import Activity
from app.models.registration_track import RegistrationTrack
from app.models.activity_registration import ActivityRegistration
from app.models.registration_evaluation import RegistrationEvaluation
from app.models.registration_waitlist import RegistrationWaitlist
from app.models.student import Student
from app.utils.datetime_utils import ensure_timezone_aware
from app.models.enums import (
    ActivityStatus,
    EvaluationJobStatus,
    RegistrationStatus,
    WaitlistStatus
)
from app.schemas.registration import (
    RegistrationResponse,
    RegisterForTrackRequest,
    UpdatePendingAnswersRequest,
    RegistrationTrackCreateRequest,
    RegistrationTrackUpdateRequest,
    RegistrationTrackResponse,
    PendingRegistrationInfo,
    PendingRegistrationsResponse,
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
    ApprovePendingRegistrationRequest,
    RejectPendingRegistrationRequest,
    # Public participant schemas
    ActivityParticipantsResponse,
    PublicParticipantInfo,
    PublicWaitlistEntry,
)
from app.exceptions import (
    NotFoundError,
    ValidationError,
    ConflictError
)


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


class RegistrationService:
    """Service for managing activity registrations."""

    @staticmethod
    async def _enqueue_pending_evaluation(
        session: AsyncSession,
        redis_client: Optional[redis.Redis],
        registration_id: int,
    ) -> None:
        """
        Queue AI evaluation for a pending registration.

        This is best-effort: registration creation should not fail if queueing fails.
        """
        if redis_client is None:
            return

        try:
            from app.services.registration_evaluation_llm_service import (
                RegistrationEvaluationLLMService,
            )
            from app.services.registration_evaluation_queue_service import (
                RegistrationEvaluationQueueService,
            )
            from app.services.registration_evaluation_service import (
                RegistrationEvaluationService,
            )

            evaluation_input = (
                await RegistrationEvaluationLLMService.build_evaluation_input_from_registration(
                    session=session,
                    registration_id=registration_id,
                )
            )

            await RegistrationEvaluationService.upsert_evaluation(
                session=session,
                registration_id=registration_id,
                evaluation_input=evaluation_input,
                job_status=EvaluationJobStatus.PENDING,
                score=None,
                recommendation=None,
                confidence_score=None,
                reasoning=None,
                model_name=settings.AI_EVALUATION_MODEL,
                prompt_version=settings.AI_EVALUATION_PROMPT_VERSION,
                evaluated_at=None,
                error_log=None,
            )

            await RegistrationEvaluationQueueService.enqueue_evaluation(
                redis_client=redis_client,
                registration_id=registration_id,
                evaluation_input=evaluation_input,
                model_name=settings.AI_EVALUATION_MODEL,
                prompt_version=settings.AI_EVALUATION_PROMPT_VERSION,
            )
        except Exception as exc:
            print(
                "AI evaluation queueing failed for pending registration "
                f"{registration_id}: {exc}"
            )

    @staticmethod
    async def _get_default_track_id(
        session: AsyncSession,
        activity_id: int,
    ) -> int:
        """Resolve default track id for legacy activity-level registration flow."""
        stmt = (
            select(RegistrationTrack)
            .where(
                RegistrationTrack.activity_id == activity_id,
                RegistrationTrack.name == "General",
            )
            .limit(1)
        )
        result = await session.exec(stmt)
        track = result.first()

        # Backward compatibility for legacy test fixtures / direct inserts.
        if not track:
            activity = await session.get(Activity, activity_id)
            if not activity:
                raise NotFoundError(f"Activity with id {activity_id} not found")

            track = RegistrationTrack(
                activity_id=activity_id,
                name="General",
                description="Auto-created default track",
                display_order=1,
                is_active=True,
                requires_approval=False,
                max_participants=activity.max_participants,
                has_waitlist=activity.has_waitlist,
                waitlist_max=activity.waitlist_max,
                questionnaire_schema={},
                created_at=datetime.now(timezone.utc),
                updated_at=datetime.now(timezone.utc),
            )
            session.add(track)
            await session.flush()

        if track.id is None:
            raise ValidationError("No default registration track configured for this activity.")
        return track.id

    @staticmethod
    def _validate_questionnaire_answers(
        questionnaire_schema: dict,
        answers: dict,
    ) -> None:
        """Validate submitted answers against track questionnaire schema."""
        if not questionnaire_schema:
            if answers:
                raise ValidationError("This track does not accept questionnaire answers.")
            return

        questions = questionnaire_schema.get("questions", [])
        if not isinstance(questions, list):
            raise ValidationError("Invalid questionnaire schema: questions must be a list.")

        if not isinstance(answers, dict):
            raise ValidationError("Invalid questionnaire submission: answers must be an object.")

        question_map = {}
        for item in questions:
            if not isinstance(item, dict):
                raise ValidationError("Invalid questionnaire schema: each question must be an object.")
            qid = item.get("id")
            if not qid:
                raise ValidationError("Invalid questionnaire schema: question id is required.")
            question_map[str(qid)] = item

        # Required-field check.
        missing_required = []
        for qid, q in question_map.items():
            if q.get("required") and (qid not in answers or answers.get(qid) in (None, "", [])):
                missing_required.append(qid)
        if missing_required:
            raise ValidationError(
                f"Missing required questionnaire answers: {', '.join(missing_required)}"
            )

        # Validate answer keys and basic type compatibility.
        for qid, value in answers.items():
            if qid not in question_map:
                raise ValidationError(f"Unknown questionnaire field: {qid}")

            field_type = question_map[qid].get("type")
            options = question_map[qid].get("options") or []

            if field_type in ("text", "long_text"):
                if value is not None and not isinstance(value, str):
                    raise ValidationError(f"Answer for '{qid}' must be a string.")
            elif field_type == "number":
                if value is not None and not isinstance(value, (int, float)):
                    raise ValidationError(f"Answer for '{qid}' must be a number.")
            elif field_type == "boolean":
                if value is not None and not isinstance(value, bool):
                    raise ValidationError(f"Answer for '{qid}' must be a boolean.")
            elif field_type == "single_choice":
                if value is not None and not isinstance(value, str):
                    raise ValidationError(f"Answer for '{qid}' must be a string option.")
                if value is not None and options and value not in options:
                    raise ValidationError(f"Invalid option for '{qid}'.")
            elif field_type == "multi_choice":
                if value is not None and not isinstance(value, list):
                    raise ValidationError(f"Answer for '{qid}' must be a list of options.")
                if isinstance(value, list) and options:
                    invalid_options = [opt for opt in value if opt not in options]
                    if invalid_options:
                        raise ValidationError(
                            f"Invalid options for '{qid}': {', '.join(map(str, invalid_options))}"
                        )

    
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
            
            async with async_session_maker() as session:
                activity = await session.get(Activity, activity_id)
                if not activity or activity.status != ActivityStatus.PUBLISHED:
                     raise ValidationError(
                        "Registration not available. Activity might not be published."
                    )
                
                # Warm up the cache
                await ActivityService.warm_activity_cache(
                    session=session,
                    redis_client=redis_client,
                    activity_id=activity_id
                )
            
            # Retry fetching config
            config = await redis_client.hgetall(config_key)
            if not config:
                raise ValidationError("Failed to initialize registration configuration.")
            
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

        # 2. Prepare keys and arguments
        count_key = f"activity:{activity_id}:count"
        participants_key = f"activity:{activity_id}:participants"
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
            keys=[count_key, participants_key, stream_key, ticket_seq_key],
            args=[
                script_max_p,
                script_wl_limit,
                student_id,
                activity_id,
                expiry_ttl,
                has_waitlist
            ]
        )

        result_data = json.loads(result_json)

        # 4. Handle Errors (e.g., FULL)
        if "error" in result_data:
            raise ValidationError(result_data["message"])

        # 4.5 Update Redis receipt with used_member_invite flag
        # The Lua script doesn't know about member invites, so we update the receipt
        # and push an updated payload to the stream for the background worker
        if used_member_invite:
            result_data["used_member_invite"] = True
            updated_payload = json.dumps(result_data)
            # Update the participant hash with the new payload
            await redis_client.hset(participants_key, str(student_id), updated_payload)
            # Push updated payload to stream (worker will use latest)
            await redis_client.xadd(stream_key, {"payload": updated_payload})

        # 5. Format for Response
        dt = datetime.fromtimestamp(
            result_data["registered_at_sec"], 
            tz=timezone.utc
        )
        
        status = result_data["status"]
        waitlist_position = None
        
        # Check if this is a priority activity
        priority_deps_json = config.get("priority_departments", "[]")
        priority_departments = json.loads(priority_deps_json) if priority_deps_json else []
        is_priority_activity = len(priority_departments) > 0
        
        # For priority activities, determine if student is in a priority department
        student_is_priority = False
        final_position_at = None
        
        if is_priority_activity and status == "REGISTERED":
            # Fetch student's department from database
            # This is acceptable because priority activities are rare
            # Local import to avoid circular dependency
            from app.core.database import async_session_maker
            
            async with async_session_maker() as db_session:
                student = await db_session.get(Student, student_id)
                if student:
                    student_is_priority = is_student_priority(
                        student.department, 
                        priority_departments
                    )
            
            # Parse registration close time for final position
            reg_close_str = config.get("registration_close", "")
            if reg_close_str:
                try:
                    final_position_at = datetime.fromisoformat(reg_close_str)
                except (ValueError, TypeError):
                    pass
        
        # Message logic - different for priority vs normal activities
        if status == "REGISTERED":
            if is_priority_activity:
                if final_position_at:
                    message = f"Registered! Final position determined at {final_position_at.strftime('%b %d, %Y %H:%M')} UTC."
                else:
                    message = "Registered! Final position determined when registration closes."
                # Use PENDING_PRIORITY status to indicate final position is pending
                status = "PENDING_PRIORITY"
            elif used_member_invite:
                message = "Successfully registered with organization member priority!"
            else:
                message = "Successfully registered!"
        else:
            # Waitlist message (same for both activity types)
            if script_max_p != -1:
                pos = result_data['ticket_number'] - script_max_p
                waitlist_position = pos
                if used_member_invite:
                    message = f"Activity is full. You are #{pos} on the waitlist (with member priority)."
                else:
                    message = f"Activity is full. You are #{pos} on the waitlist."
            else:
                message = "Added to waitlist."

        return RegistrationAtomicResponse(
            status=status,
            ticket_number=result_data["ticket_number"],
            waitlist_position=waitlist_position,
            registered_at=dt,
            activity_id=result_data["activity_id"],
            student_id=result_data["student_id"],
            message=message,
            is_priority_activity=is_priority_activity,
            is_student_priority=student_is_priority,
            final_position_at=final_position_at,
            used_member_invite=used_member_invite
        )

    @staticmethod
    async def register_with_track(
        session: AsyncSession,
        activity_id: int,
        student_id: int,
        request: RegisterForTrackRequest,
        invite_token: Optional[str] = None,
        redis_client: Optional[redis.Redis] = None,
    ) -> RegistrationAtomicResponse:
        """
        Register a student for a specific track.

        Track policy:
        - requires_approval=True: creates PENDING_APPROVAL application.
        - requires_approval=False: direct REGISTERED or WAITLIST decision in DB.

        NOTE: This path is track-accurate and uses DB locking. It intentionally
        bypasses Redis Lua atomic script until track-aware Redis keys are added.
        """
        now = datetime.now(timezone.utc)

        # 1. Activity-level eligibility checks.
        activity = await session.get(Activity, activity_id)
        if not activity:
            raise NotFoundError(f"Activity with id {activity_id} not found")

        if activity.status != ActivityStatus.PUBLISHED:
            raise ValidationError(
                f"Cannot register for activity with status '{activity.status.value}'. "
                "Only PUBLISHED activities accept registrations."
            )

        if activity.registration_open and now < ensure_timezone_aware(activity.registration_open):
            raise ValidationError(
                f"Registration opens on {activity.registration_open.strftime('%Y-%m-%d %H:%M')}. "
                "Please try again later."
            )
        if activity.registration_close and now > ensure_timezone_aware(activity.registration_close):
            raise ValidationError(
                f"Registration closed on {activity.registration_close.strftime('%Y-%m-%d %H:%M')}."
            )

        # 2. Validate selected track.
        track = await session.get(RegistrationTrack, request.track_id)
        if not track or track.activity_id != activity_id:
            raise NotFoundError(f"Registration track {request.track_id} not found for this activity.")
        if not track.is_active:
            raise ValidationError("This registration track is not active.")
        if track.team_mode_enabled:
            raise ValidationError(
                "This track requires team registration. Use the team registration endpoints."
            )
        assert track.id is not None, "Track ID should not be None for persisted track"

        # 3. Idempotency and re-registration rules.
        existing_reg = await RegistrationService._get_existing_registration(
            session, activity_id, student_id
        )
        if existing_reg:
            if existing_reg.status == RegistrationStatus.WITHDRAWN:
                raise ValidationError(
                    "You previously withdrew from this activity. Re-registration is not allowed."
                )
            if existing_reg.status == RegistrationStatus.REGISTERED:
                raise ConflictError("You are already registered for this activity.")
            if existing_reg.status == RegistrationStatus.PENDING_APPROVAL:
                raise ConflictError("You already have a pending application for this activity.")
            if existing_reg.status == RegistrationStatus.REJECTED:
                raise ValidationError("Your previous application was rejected.")
            if existing_reg.status == RegistrationStatus.CANCELLED:
                raise ValidationError(
                    "Your registration was cancelled. Please contact organizers for support."
                )

        existing_waitlist = await RegistrationService._get_existing_waitlist_entry(
            session, activity_id, student_id
        )
        if existing_waitlist:
            if existing_waitlist.status == WaitlistStatus.WAITING:
                position = await RegistrationService._calculate_waitlist_position(
                    session,
                    activity_id,
                    student_id,
                    track_id=existing_waitlist.track_id,
                )
                raise ConflictError(
                    f"You are already on the waitlist at position {position}."
                )
            if existing_waitlist.status == WaitlistStatus.CANCELLED:
                raise ValidationError(
                    "You previously left the waitlist for this activity. Re-registration is not allowed."
                )

        # 4. Questionnaire validation.
        answers = request.answers or {}
        RegistrationService._validate_questionnaire_answers(
            track.questionnaire_schema or {},
            answers,
        )

        # 5. Optional member-invite validation (same behavior as atomic flow).
        used_member_invite = False
        if invite_token:
            from app.services.member_invite_service import MemberInviteService

            await MemberInviteService.validate_invite_for_registration(
                session=session,
                activity=activity,
                student_id=student_id,
                invite_token=invite_token,
            )
            used_member_invite = True

        # 6. Approval-required tracks go directly to pending.
        if track.requires_approval:
            registration = ActivityRegistration(
                activity_id=activity_id,
                student_id=student_id,
                track_id=track.id,
                status=RegistrationStatus.PENDING_APPROVAL,
                registered_at=now,
                questionnaire_answers=answers,
                questionnaire_submitted_at=now,
                questionnaire_updated_at=now,
                used_member_invite=used_member_invite,
            )
            session.add(registration)
            await session.commit()
            await session.refresh(registration)

            return RegistrationAtomicResponse(
                status=RegistrationStatus.PENDING_APPROVAL.value,
                ticket_number=registration.id or 0,
                waitlist_position=None,
                registered_at=registration.registered_at,
                activity_id=activity_id,
                student_id=student_id,
                message="Application submitted. Waiting for president approval.",
                is_priority_activity=False,
                is_student_priority=False,
                final_position_at=None,
                used_member_invite=used_member_invite,
            )

        # 7. Direct-registration track path with lock and per-track capacity.
        track_stmt = (
            select(RegistrationTrack)
            .where(RegistrationTrack.id == track.id)
            .with_for_update()
        )
        track_result = await session.exec(track_stmt)
        locked_track = track_result.first()
        assert locked_track is not None
        assert locked_track.id is not None, "Track ID should not be None for persisted track"

        registered_count_stmt = select(func.count(ActivityRegistration.id)).where(
            ActivityRegistration.activity_id == activity_id,
            ActivityRegistration.track_id == locked_track.id,
            ActivityRegistration.status == RegistrationStatus.REGISTERED,
        )
        registered_count = (await session.exec(registered_count_stmt)).one() or 0

        wait_count_stmt = select(func.count(RegistrationWaitlist.id)).where(
            RegistrationWaitlist.activity_id == activity_id,
            RegistrationWaitlist.track_id == locked_track.id,
            RegistrationWaitlist.status == WaitlistStatus.WAITING,
        )
        wait_count = (await session.exec(wait_count_stmt)).one() or 0

        can_register = (
            locked_track.max_participants is None
            or (registered_count < locked_track.max_participants and wait_count == 0)
        )

        if can_register:
            registration = ActivityRegistration(
                activity_id=activity_id,
                student_id=student_id,
                track_id=locked_track.id,
                status=RegistrationStatus.REGISTERED,
                registered_at=now,
                questionnaire_answers=answers,
                questionnaire_submitted_at=now,
                questionnaire_updated_at=now,
                used_member_invite=used_member_invite,
            )
            session.add(registration)
            await session.commit()
            await session.refresh(registration)

            return RegistrationAtomicResponse(
                status=RegistrationStatus.REGISTERED.value,
                ticket_number=registration.id or 0,
                waitlist_position=None,
                registered_at=registration.registered_at,
                activity_id=activity_id,
                student_id=student_id,
                message="Successfully registered.",
                is_priority_activity=False,
                is_student_priority=False,
                final_position_at=None,
                used_member_invite=used_member_invite,
            )

        if not locked_track.has_waitlist:
            raise ValidationError("This track is full and does not have a waitlist.")

        if locked_track.waitlist_max is not None and wait_count >= locked_track.waitlist_max:
            raise ValidationError("This track is full and the waitlist is also full.")

        waitlist_entry = RegistrationWaitlist(
            activity_id=activity_id,
            student_id=student_id,
            track_id=locked_track.id,
            status=WaitlistStatus.WAITING,
            joined_at=now,
        )
        session.add(waitlist_entry)
        await session.commit()
        await session.refresh(waitlist_entry)

        waitlist_position = await RegistrationService._calculate_waitlist_position(
            session,
            activity_id,
            student_id,
            track_id=locked_track.id,
        )

        return RegistrationAtomicResponse(
            status="WAITLIST",
            ticket_number=waitlist_entry.id or 0,
            waitlist_position=waitlist_position,
            registered_at=waitlist_entry.joined_at,
            activity_id=activity_id,
            student_id=student_id,
            message=f"Track is full. You are #{waitlist_position} on the waitlist.",
            is_priority_activity=False,
            is_student_priority=False,
            final_position_at=None,
            used_member_invite=used_member_invite,
        )

    @staticmethod
    async def list_tracks(
        session: AsyncSession,
        activity_id: int,
        include_inactive: bool = True,
    ) -> list[RegistrationTrackResponse]:
        """List registration tracks for an activity."""
        activity = await session.get(Activity, activity_id)
        if not activity:
            raise NotFoundError(f"Activity with id {activity_id} not found")

        stmt = select(RegistrationTrack).where(RegistrationTrack.activity_id == activity_id)
        if not include_inactive:
            stmt = stmt.where(RegistrationTrack.is_active.is_(True))
        stmt = stmt.order_by(
            col(RegistrationTrack.display_order).asc(),
            col(RegistrationTrack.created_at).asc(),
        )

        result = await session.exec(stmt)
        tracks = result.all()
        return [RegistrationTrackResponse.model_validate(track) for track in tracks]

    @staticmethod
    async def get_track(
        session: AsyncSession,
        activity_id: int,
        track_id: int,
    ) -> RegistrationTrackResponse:
        """Get a specific registration track for an activity."""
        activity = await session.get(Activity, activity_id)
        if not activity:
            raise NotFoundError(f"Activity with id {activity_id} not found")

        stmt = select(RegistrationTrack).where(
            RegistrationTrack.activity_id == activity_id,
            RegistrationTrack.id == track_id,
        )
        result = await session.exec(stmt)
        track = result.first()
        if not track:
            raise NotFoundError(f"Track with id {track_id} not found for activity {activity_id}")

        return RegistrationTrackResponse.model_validate(track)

    @staticmethod
    async def create_track(
        session: AsyncSession,
        activity_id: int,
        request: RegistrationTrackCreateRequest,
    ) -> RegistrationTrackResponse:
        """Create a registration track (DRAFT activities only)."""
        activity = await session.get(Activity, activity_id)
        if not activity:
            raise NotFoundError(f"Activity with id {activity_id} not found")

        if activity.status != ActivityStatus.DRAFT:
            raise ValidationError(
                f"Cannot modify tracks for activity status '{activity.status.value}'. "
                "Tracks are editable only in DRAFT."
            )

        duplicate_stmt = select(RegistrationTrack).where(
            RegistrationTrack.activity_id == activity_id,
            RegistrationTrack.name == request.name,
        )
        duplicate_result = await session.exec(duplicate_stmt)
        if duplicate_result.first():
            raise ConflictError(
                f"Track with name '{request.name}' already exists for this activity."
            )

        track = RegistrationTrack(
            activity_id=activity_id,
            name=request.name,
            description=request.description,
            display_order=request.display_order,
            is_active=request.is_active,
            requires_approval=request.requires_approval,
            max_participants=request.max_participants,
            has_waitlist=request.has_waitlist,
            waitlist_max=request.waitlist_max,
            questionnaire_schema=request.questionnaire_schema.model_dump(by_alias=True),
            team_mode_enabled=request.team_mode_enabled,
            team_size_min=request.team_size_min,
            team_size_max=request.team_size_max,
            team_questions_schema=request.team_questions_schema.model_dump(by_alias=True),
            member_questions_schema=request.member_questions_schema.model_dump(by_alias=True),
            created_at=datetime.now(timezone.utc),
            updated_at=datetime.now(timezone.utc),
        )
        session.add(track)
        await session.commit()
        await session.refresh(track)

        return RegistrationTrackResponse.model_validate(track)

    @staticmethod
    async def update_track(
        session: AsyncSession,
        activity_id: int,
        track_id: int,
        request: RegistrationTrackUpdateRequest,
    ) -> RegistrationTrackResponse:
        """Update a registration track (DRAFT activities only)."""
        activity = await session.get(Activity, activity_id)
        if not activity:
            raise NotFoundError(f"Activity with id {activity_id} not found")

        if activity.status != ActivityStatus.DRAFT:
            raise ValidationError(
                f"Cannot modify tracks for activity status '{activity.status.value}'. "
                "Tracks are editable only in DRAFT."
            )

        track = await session.get(RegistrationTrack, track_id)
        if not track or track.activity_id != activity_id:
            raise NotFoundError(f"Track with id {track_id} not found for this activity")

        if request.name is not None and request.name != track.name:
            duplicate_stmt = select(RegistrationTrack).where(
                RegistrationTrack.activity_id == activity_id,
                RegistrationTrack.name == request.name,
                RegistrationTrack.id != track_id,
            )
            duplicate_result = await session.exec(duplicate_stmt)
            if duplicate_result.first():
                raise ConflictError(
                    f"Track with name '{request.name}' already exists for this activity."
                )
            track.name = request.name

        if request.description is not None:
            track.description = request.description
        if request.display_order is not None:
            track.display_order = request.display_order
        if request.is_active is not None:
            track.is_active = request.is_active
        if request.requires_approval is not None:
            track.requires_approval = request.requires_approval
        if request.max_participants is not None:
            track.max_participants = request.max_participants
        if request.has_waitlist is not None:
            track.has_waitlist = request.has_waitlist
        if request.waitlist_max is not None:
            track.waitlist_max = request.waitlist_max
        if request.questionnaire_schema is not None:
            track.questionnaire_schema = request.questionnaire_schema.model_dump(by_alias=True)
        if request.team_mode_enabled is not None:
            track.team_mode_enabled = request.team_mode_enabled
            if not request.team_mode_enabled:
                track.team_size_min = None
                track.team_size_max = None
                track.team_questions_schema = {}
                track.member_questions_schema = {}
        if request.team_size_min is not None:
            track.team_size_min = request.team_size_min
        if request.team_size_max is not None:
            track.team_size_max = request.team_size_max
        if request.team_questions_schema is not None:
            track.team_questions_schema = request.team_questions_schema.model_dump(by_alias=True)
        if request.member_questions_schema is not None:
            track.member_questions_schema = request.member_questions_schema.model_dump(by_alias=True)

        if track.team_mode_enabled:
            if track.team_size_min is None or track.team_size_max is None:
                raise ValidationError(
                    "team_size_min and team_size_max are required when team_mode_enabled is true."
                )
            if track.team_size_min > track.team_size_max:
                raise ValidationError("team_size_min cannot exceed team_size_max.")

        track.updated_at = datetime.now(timezone.utc)
        session.add(track)
        await session.commit()
        await session.refresh(track)

        return RegistrationTrackResponse.model_validate(track)

    @staticmethod
    async def update_my_pending_answers(
        session: AsyncSession,
        activity_id: int,
        student_id: int,
        request: UpdatePendingAnswersRequest,
    ) -> RegistrationResponse:
        """Allow student to update answers while status is PENDING_APPROVAL."""
        stmt = (
            select(ActivityRegistration)
            .options(
                selectinload(ActivityRegistration.activity),  # type: ignore[arg-type]
                selectinload(ActivityRegistration.track),  # type: ignore[arg-type]
            )
            .where(
                ActivityRegistration.activity_id == activity_id,
                ActivityRegistration.student_id == student_id,
                ActivityRegistration.status == RegistrationStatus.PENDING_APPROVAL,
            )
            .limit(1)
        )
        result = await session.exec(stmt)
        registration = result.first()
        if not registration:
            raise NotFoundError("No pending registration found for this activity.")

        track = registration.track
        if not track:
            raise ValidationError("Pending registration track is missing.")

        activity = registration.activity
        if activity and activity.registration_close:
            now = datetime.now(timezone.utc)
            if now > ensure_timezone_aware(activity.registration_close):
                raise ValidationError("Cannot edit answers after registration close.")

        answers = request.answers or {}
        RegistrationService._validate_questionnaire_answers(
            track.questionnaire_schema or {},
            answers,
        )

        registration.questionnaire_answers = answers
        registration.questionnaire_updated_at = datetime.now(timezone.utc)
        session.add(registration)
        await session.commit()
        await session.refresh(registration)

        return RegistrationResponse(
            id=registration.id or 0,
            activity_id=registration.activity_id,
            student_id=registration.student_id,
            track_id=registration.track_id,
            track_name=track.name,
            status=registration.status,
            registered_at=registration.registered_at,
            withdrawn_at=registration.withdrawn_at,
            cancelled_at=registration.cancelled_at,
            cancellation_reason=registration.cancellation_reason,
            questionnaire_answers=registration.questionnaire_answers,
            used_member_invite=registration.used_member_invite,
            activity_title=activity.title if activity else None,
            activity_status=activity.status if activity else None,
            activity_start_date=activity.start_date if activity else None,
            activity_end_date=activity.end_date if activity else None,
        )

    @staticmethod
    async def get_pending_registrations(
        session: AsyncSession,
        activity_id: int,
        track_id: Optional[int] = None,
    ) -> PendingRegistrationsResponse:
        """Get pending approval registrations for president/admin review."""
        activity = await session.get(Activity, activity_id)
        if not activity:
            raise NotFoundError(f"Activity with id {activity_id} not found")

        stmt = (
            select(ActivityRegistration, RegistrationEvaluation)
            .options(
                selectinload(ActivityRegistration.student)  # type: ignore[arg-type]
                .selectinload(Student.user),  # type: ignore[arg-type]
                selectinload(ActivityRegistration.track),  # type: ignore[arg-type]
            )
            .join(
                RegistrationEvaluation,
                RegistrationEvaluation.registration_id == ActivityRegistration.id,
                isouter=True,
            )
            .where(
                ActivityRegistration.activity_id == activity_id,
                ActivityRegistration.status == RegistrationStatus.PENDING_APPROVAL,
            )
            .order_by(col(ActivityRegistration.registered_at).asc())
        )
        if track_id is not None:
            stmt = stmt.where(ActivityRegistration.track_id == track_id)

        result = await session.exec(stmt)
        rows = result.all()

        items = [
            PendingRegistrationInfo(
                registration_id=reg.id or 0,
                activity_id=reg.activity_id,
                track_id=reg.track_id,
                track_name=reg.track.name if reg.track else "Unknown",
                student_id=reg.student_id,
                student_name=reg.student.user.name if reg.student and reg.student.user else "Unknown",
                student_university_id=reg.student.student_id if reg.student else None,
                student_department=reg.student.department if reg.student else "Unknown",
                submitted_at=reg.questionnaire_submitted_at or reg.registered_at,
                answers=reg.questionnaire_answers or {},
                evaluation_status=evaluation.job_status if evaluation else None,
                evaluation_score=evaluation.score if evaluation else None,
                evaluation_recommendation=evaluation.recommendation if evaluation else None,
                evaluation_confidence_score=evaluation.confidence_score if evaluation else None,
                evaluation_reasoning=evaluation.reasoning if evaluation else None,
                evaluation_updated_at=evaluation.updated_at if evaluation else None,
            )
            for reg, evaluation in rows
        ]

        return PendingRegistrationsResponse(
            activity_id=activity_id,
            track_id=track_id,
            total_pending=len(items),
            items=items,
        )

    @staticmethod
    async def approve_pending_registration(
        session: AsyncSession,
        activity_id: int,
        registration_id: int,
        reviewer_user_id: str,
        request: ApprovePendingRegistrationRequest,
    ) -> RegistrationResponse:
        """Approve a pending registration and enforce capacity by REGISTERED only."""
        stmt = (
            select(ActivityRegistration)
            .options(
                selectinload(ActivityRegistration.activity),  # type: ignore[arg-type]
                selectinload(ActivityRegistration.track),  # type: ignore[arg-type]
            )
            .where(
                ActivityRegistration.id == registration_id,
                ActivityRegistration.activity_id == activity_id,
                ActivityRegistration.status == RegistrationStatus.PENDING_APPROVAL,
            )
            .limit(1)
        )
        result = await session.exec(stmt)
        registration = result.first()
        if not registration:
            raise NotFoundError("Pending registration not found.")

        track = registration.track
        if not track:
            raise ValidationError("Registration track not found.")

        registered_count_stmt = select(func.count(ActivityRegistration.id)).where(
            ActivityRegistration.activity_id == activity_id,
            ActivityRegistration.track_id == track.id,
            ActivityRegistration.status == RegistrationStatus.REGISTERED,
        )
        registered_count = (await session.exec(registered_count_stmt)).one() or 0

        if track.max_participants is not None and registered_count >= track.max_participants:
            raise ValidationError(
                "Track is at capacity. Reject an existing registration or use waitlist flow first."
            )

        registration.status = RegistrationStatus.REGISTERED
        registration.reviewed_by = reviewer_user_id
        registration.reviewed_at = datetime.now(timezone.utc)
        registration.review_note = request.note
        session.add(registration)
        await session.commit()
        await session.refresh(registration)

        activity = registration.activity
        return RegistrationResponse(
            id=registration.id or 0,
            activity_id=registration.activity_id,
            student_id=registration.student_id,
            track_id=registration.track_id,
            track_name=track.name,
            status=registration.status,
            registered_at=registration.registered_at,
            withdrawn_at=registration.withdrawn_at,
            cancelled_at=registration.cancelled_at,
            cancellation_reason=registration.cancellation_reason,
            questionnaire_answers=registration.questionnaire_answers,
            used_member_invite=registration.used_member_invite,
            activity_title=activity.title if activity else None,
            activity_status=activity.status if activity else None,
            activity_start_date=activity.start_date if activity else None,
            activity_end_date=activity.end_date if activity else None,
        )

    @staticmethod
    async def reject_pending_registration(
        session: AsyncSession,
        activity_id: int,
        registration_id: int,
        reviewer_user_id: str,
        request: RejectPendingRegistrationRequest,
    ) -> RegistrationResponse:
        """Reject a pending registration application."""
        stmt = (
            select(ActivityRegistration)
            .options(
                selectinload(ActivityRegistration.activity),  # type: ignore[arg-type]
                selectinload(ActivityRegistration.track),  # type: ignore[arg-type]
            )
            .where(
                ActivityRegistration.id == registration_id,
                ActivityRegistration.activity_id == activity_id,
                ActivityRegistration.status == RegistrationStatus.PENDING_APPROVAL,
            )
            .limit(1)
        )
        result = await session.exec(stmt)
        registration = result.first()
        if not registration:
            raise NotFoundError("Pending registration not found.")

        registration.status = RegistrationStatus.REJECTED
        registration.reviewed_by = reviewer_user_id
        registration.reviewed_at = datetime.now(timezone.utc)
        registration.review_note = request.reason
        session.add(registration)
        await session.commit()
        await session.refresh(registration)

        track = registration.track
        activity = registration.activity
        return RegistrationResponse(
            id=registration.id or 0,
            activity_id=registration.activity_id,
            student_id=registration.student_id,
            track_id=registration.track_id,
            track_name=track.name if track else None,
            status=registration.status,
            registered_at=registration.registered_at,
            withdrawn_at=registration.withdrawn_at,
            cancelled_at=registration.cancelled_at,
            cancellation_reason=registration.cancellation_reason,
            questionnaire_answers=registration.questionnaire_answers,
            used_member_invite=registration.used_member_invite,
            activity_title=activity.title if activity else None,
            activity_status=activity.status if activity else None,
            activity_start_date=activity.start_date if activity else None,
            activity_end_date=activity.end_date if activity else None,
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
    async def save_atomic_registration(
        session: AsyncSession,
        payload: dict
    ) -> bool:
        """
        Saves the atomic registration result from Redis to PostgreSQL.
        This is called by the background worker.
        
        **Final Validator**: This method checks the DB state one last time.
        If a conflict occurs (e.g. DB full despite Redis saying OK), it
        returns False to signal the worker to stop or log.
        """
        status = payload["status"]
        activity_id = payload["activity_id"]
        student_id = payload["student_id"]
        payload_track_id = payload.get("track_id")
        
        # Convert raw microsecond time to timezone-aware datetime
        dt = datetime.fromtimestamp(
            payload["registered_at_sec"], 
            tz=timezone.utc
        ).replace(microsecond=payload.get("registered_at_micro", 0))

        try:
            # 1. Final Safety Check: Is there still space in DB?
            # We fetch activity and count active registrations
            stmt = select(Activity).where(Activity.id == activity_id).with_for_update()
            result = await session.exec(stmt)
            activity = result.first()
            
            if not activity:
                return False # Activity gone?

            if payload_track_id is None:
                track_id = await RegistrationService._get_default_track_id(session, activity_id)
            else:
                track_id = int(payload_track_id)

            track = await session.get(RegistrationTrack, track_id)
            if not track or track.activity_id != activity_id:
                return False
                
            if status == "REGISTERED":
                count_stmt = select(func.count(ActivityRegistration.id)).where(
                    ActivityRegistration.activity_id == activity_id,
                    ActivityRegistration.track_id == track_id,
                    ActivityRegistration.status == RegistrationStatus.REGISTERED
                )
                count_result = await session.exec(count_stmt)
                current_count = count_result.one() or 0
                
                if track.max_participants is not None and current_count >= track.max_participants:
                    # DB is actually full! (Redis drift)
                    # We "silently ignore" by returning False
                    return False
                
                # Save to confirmed registrations
                registration = ActivityRegistration(
                    activity_id=activity_id,
                    student_id=student_id,
                    track_id=track_id,
                    status=RegistrationStatus.REGISTERED,
                    registered_at=dt,
                    used_member_invite=payload.get("used_member_invite", False)
                )
                session.add(registration)
            
            elif status in ["WITHDRAWN", "CANCELLED"]:
                # AUDIT TRAIL: User registered but cancelled via Fast Path
                # We save the record as Withdrawn/Cancelled immediately
                
                # Map string status to Enum
                reg_status = RegistrationStatus.WITHDRAWN if status == "WITHDRAWN" else RegistrationStatus.CANCELLED
                
                registration = ActivityRegistration(
                    activity_id=activity_id,
                    student_id=student_id,
                    track_id=track_id,
                    status=reg_status,
                    registered_at=dt,
                    withdrawn_at=dt if reg_status == RegistrationStatus.WITHDRAWN else None,
                    cancelled_at=dt if reg_status == RegistrationStatus.CANCELLED else None,
                    cancellation_reason="Fast-path cancellation during burst"
                )
                session.add(registration)

            elif status == "WAITLIST_CANCELLED" or status == "LEFT_WAITLIST":
                # WAITLIST_CANCELLED is for backward compatibility
                # AUDIT TRAIL: User was waitlisted but left via Fast Path
                waitlist_entry = RegistrationWaitlist(
                    activity_id=activity_id,
                    student_id=student_id,
                    track_id=track_id,
                    status=WaitlistStatus.CANCELLED,
                    joined_at=dt
                )
                session.add(waitlist_entry)

            elif status == "WAITLIST":
                # Save to waitlist (normal WAITLIST status)
                # We also check waitlist capacity as safety
                wait_count_stmt = select(func.count(RegistrationWaitlist.id)).where(
                    RegistrationWaitlist.activity_id == activity_id,
                    RegistrationWaitlist.track_id == track_id,
                    RegistrationWaitlist.status == WaitlistStatus.WAITING
                )
                wait_count_result = await session.exec(wait_count_stmt)
                wait_count = wait_count_result.one() or 0
                
                if track.waitlist_max is not None and wait_count >= track.waitlist_max:
                    return False
                    
                waitlist_entry = RegistrationWaitlist(
                    activity_id=activity_id,
                    student_id=student_id,
                    track_id=track_id,
                    status=WaitlistStatus.WAITING,
                    joined_at=dt
                )
                session.add(waitlist_entry)

            else:
                # Unknown payload status should not be persisted as waitlist.
                # Returning False lets the worker log and correct Redis drift.
                return False
            
            await session.commit()
            return True
            
        except Exception as e:
            await session.rollback()
            # If it already exists, we consider it a success (idempotency)
            if "unique constraint" in str(e).lower() or "duplicate key" in str(e).lower():
                return True
            # For other errors, return False to retry/log
            return False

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

        default_track_id = await RegistrationService._get_default_track_id(session, activity_id)
        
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
        
        # =====================================================================
        # PHASE 2: Capacity Check (WITH LOCK)
        # Only reached if all quick checks pass
        # =====================================================================
        
        # 6. Lock activity row - serializes concurrent registrations
        stmt = select(Activity).where(Activity.id == activity_id).with_for_update()
        result = await session.exec(stmt)
        locked_activity = result.first()
        
        assert locked_activity is not None, "Activity should exist after Phase 1 check"
        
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
                track_id=default_track_id,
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
                session,
                activity_id,
                student_id,
                track_id=default_track_id,
            )
            
            # Calculate position dynamically based on joined_at ordering
            position = await RegistrationService._calculate_waitlist_position(
                session,
                activity_id,
                student_id,
                track_id=default_track_id,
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
    async def withdraw_registration(
        session: AsyncSession,
        redis_client: redis.Redis,
        activity_id: int,
        student_id: int
    ) -> WithdrawResponse:
        """
        Withdraw a student's registration from an activity.
        
        **Fast Path (Redis)**: If the registration is still pending in Redis, 
        we cancel it there to provide instant feedback and avoid DB hits.
        
        **Standard Path (DB)**: If already synced to DB, we perform a standard 
        withdrawal with waitlist promotion.
        """
        # 1. FAST PATH: Check Redis first
        participants_key = f"activity:{activity_id}:participants"
        receipt_json = await redis_client.hget(participants_key, str(student_id))
        
        if receipt_json:
            receipt = json.loads(receipt_json)
            # If status is REGISTERED or WAITLIST in Redis, we might be in the burst window
            # Check if it exists in DB first to be sure
            stmt = select(ActivityRegistration).where(
                ActivityRegistration.activity_id == activity_id,
                ActivityRegistration.student_id == student_id,
                ActivityRegistration.status == RegistrationStatus.REGISTERED
            )
            result = await session.exec(stmt)
            registration = result.first()
            
            if not registration:
                # IT'S PENDING! (In Redis but not in DB)
                # Mark as WITHDRAWN in Redis so the worker ignores it
                receipt["status"] = "WITHDRAWN"
                await redis_client.hset(participants_key, str(student_id), json.dumps(receipt))
                
                # Decrement Redis count to open up a spot immediately
                count_key = f"activity:{activity_id}:count"
                await redis_client.decr(count_key)
                
                return WithdrawResponse(
                    success=True,
                    message="Registration cancelled successfully (fast path).",
                    registration_id=0
                )

        # 2. STANDARD PATH: Authority DB Withdrawal
        # Fetch activity and validate status
        activity = await session.get(Activity, activity_id)
        if not activity:
            raise NotFoundError(f"Activity with id {activity_id} not found")
        
        # Validate activity status and deadline
        if activity.status != ActivityStatus.PUBLISHED and activity.status != ActivityStatus.ACTIVE:
            raise ValidationError(f"Cannot withdraw from activity with status '{activity.status.value}'.")
        
        if activity.start_date:
            now = datetime.now(timezone.utc)
            deadline = activity.start_date - timedelta(hours=WITHDRAWAL_LOCKDOWN_HOURS)
            if now >= ensure_timezone_aware(deadline):
                raise ValidationError(f"Withdrawal deadline has passed.")
        
        # Find active registration (if not already found in fast path check)
        stmt = select(ActivityRegistration).where(
            ActivityRegistration.activity_id == activity_id,
            ActivityRegistration.student_id == student_id,
            ActivityRegistration.status == RegistrationStatus.REGISTERED
        )
        result = await session.exec(stmt)
        registration = result.first()
        
        if not registration:
            raise NotFoundError("No active registration found for this activity.")
        
        # Update registration
        registration.status = RegistrationStatus.WITHDRAWN
        registration.withdrawn_at = datetime.now(timezone.utc)
        session.add(registration)
        
        # Promote from waitlist (DB handles promotion logic + Redis sync)
        await RegistrationService._promote_from_waitlist(
            session,
            activity_id,
            redis_client,
            track_id=registration.track_id,
        )
        await session.commit()
        
        # =========================================================
        # REDIS SYNC (Standard Path)
        # =========================================================
        # Update Redis hash to stay in sync
        receipt_data = {
            "status": "WITHDRAWN",
            "ticket_number": 0,
            "registered_at_sec": int(datetime.now(timezone.utc).timestamp()),
            "registered_at_micro": 0,
            "activity_id": activity_id,
            "student_id": student_id
        }
        await redis_client.hset(participants_key, str(student_id), json.dumps(receipt_data))
        
        # DECR count: Redis `count` tracks TOTAL people in the system (Registered + Waitlisted).
        # When someone withdraws, one person leaves the system entirely.
        # Even if waitlist promotion happens (B fills A's spot), the total decreases by 1:
        #   Before: 10 registered + 5 waitlist = 15
        #   After:  10 registered (A out, B promoted) + 4 waitlist = 14
        # So DECR is always correct on withdrawal.
        count_key = f"activity:{activity_id}:count"
        await redis_client.decr(count_key)
        
        return WithdrawResponse(
            success=True,
            message="Successfully withdrawn from the activity.",
            registration_id=registration.id or 0
        )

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
        # 1. FAST PATH: Check Redis first
        participants_key = f"activity:{activity_id}:participants"
        receipt_json = await redis_client.hget(participants_key, str(student_id))
        
        if receipt_json:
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

        # 2. STANDARD PATH: Authority DB Logic
        # Fetch activity and validate status
        activity = await session.get(Activity, activity_id)
        if not activity:
            raise NotFoundError(f"Activity with id {activity_id} not found")
            
        if activity.status != ActivityStatus.PUBLISHED:
            raise ValidationError(
                f"Cannot leave waitlist for activity with status '{activity.status.value}'."
            )
            
        # Validate deadline (same as withdrawal)
        if activity.start_date:
            now = datetime.now(timezone.utc)
            deadline = activity.start_date - timedelta(hours=WITHDRAWAL_LOCKDOWN_HOURS)
            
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
        # Find active registration
        stmt = select(ActivityRegistration).where(
            ActivityRegistration.activity_id == activity_id,
            ActivityRegistration.student_id == student_id,
            ActivityRegistration.status == RegistrationStatus.REGISTERED
        )
        result = await session.exec(stmt)
        registration = result.first()
        
        if not registration:
            raise NotFoundError(
                f"No active registration found for student {student_id} in this activity."
            )
        
        # Update registration
        registration.status = RegistrationStatus.CANCELLED
        registration.cancelled_at = datetime.now(timezone.utc)
        registration.cancelled_by = cancelled_by_user_id
        registration.cancellation_reason = reason
        
        session.add(registration)
        
        # Promote from waitlist (same transaction + Redis sync)
        await RegistrationService._promote_from_waitlist(
            session,
            activity_id,
            redis_client,
            track_id=registration.track_id,
        )
        
        # Single commit for both cancellation and promotion
        await session.commit()
        
        # =========================================================
        # REDIS SYNC: Update State Cache
        # =========================================================
        # Use the participants hash (same pattern as withdraw/leave_waitlist)
        participants_key = f"activity:{activity_id}:participants"
        receipt_data = {
            "status": "CANCELLED",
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
        track_id: Optional[int] = None,
        auto_commit: bool = False
    ) -> Optional[ActivityRegistration]:
        """
        Promote the next person from waitlist to registered.
        
        Uses FIFO ordering (joined_at ASC).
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
        # Lock activity to serialize promotions
        stmt = select(Activity).where(Activity.id == activity_id).with_for_update()
        result = await session.exec(stmt)
        activity = result.first()

        if not activity:
            return None
        
        
        # Get first waiting entry (FIFO by joined_at)
        stmt = (
            select(RegistrationWaitlist)
            .where(
                RegistrationWaitlist.activity_id == activity_id,
                RegistrationWaitlist.status == WaitlistStatus.WAITING
            )
            .order_by(col(RegistrationWaitlist.joined_at).asc())
            .limit(1)
        )
        if track_id is not None:
            stmt = stmt.where(RegistrationWaitlist.track_id == track_id)
        result = await session.exec(stmt)
        next_in_queue = result.first()
        
        if not next_in_queue:
            if track_id is not None:
                # If individual waitlist is empty, try to promote one waitlisted team.
                from app.services.team_registration_service import TeamRegistrationService

                await TeamRegistrationService.promote_waitlisted_team_if_possible(
                    session=session,
                    activity_id=activity_id,
                    track_id=track_id,
                )
            return None  # Waitlist is empty
        
        # Update waitlist entry
        next_in_queue.status = WaitlistStatus.PROMOTED
        next_in_queue.promoted_at = datetime.now(timezone.utc)
        session.add(next_in_queue)
        
        # Create registration for promoted student
        registration = ActivityRegistration(
            activity_id=activity_id,
            student_id=next_in_queue.student_id,
            track_id=next_in_queue.track_id,
            status=RegistrationStatus.REGISTERED,
            registered_at=datetime.now(timezone.utc)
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
            "ticket_number": 0,  # Promoted users don't have a ticket from burst
            "registered_at_sec": int(datetime.now(timezone.utc).timestamp()),
            "registered_at_micro": 0,
            "activity_id": activity_id,
            "student_id": next_in_queue.student_id,
            "track_id": next_in_queue.track_id,
        }
        await redis_client.hset(participants_key, str(next_in_queue.student_id), json.dumps(receipt_data))
        
        # NOTE: We do NOT decrement count here because:
        # - The withdrawing user's DECR already happened in the caller
        # - The promoted user was already counted as part of the system (as WAITLIST)
        # - Total stays: (registered - 1 + promoted) + (waitlist - 1) = same total - 1
        
        # NOTE: Future enhancement - emit notification event here
        # await event_bus.publish(WaitlistPromotedEvent(...))
        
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
        # Fetch registrations with activity info
        reg_stmt = (
            select(ActivityRegistration)
            .options(
                selectinload(ActivityRegistration.activity),  # type: ignore[arg-type]
                selectinload(ActivityRegistration.track),  # type: ignore[arg-type]
            )
            .where(ActivityRegistration.student_id == student_id)
        )
        
        if not include_withdrawn:
            reg_stmt = reg_stmt.where(
                col(ActivityRegistration.status).in_(
                    [
                        RegistrationStatus.REGISTERED,
                        RegistrationStatus.PENDING_APPROVAL,
                    ]
                )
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
                track_id=reg.track_id,
                track_name=reg.track.name if reg.track else None,
                status=reg.status,
                registered_at=reg.registered_at,
                withdrawn_at=reg.withdrawn_at,
                cancelled_at=reg.cancelled_at,
                cancellation_reason=reg.cancellation_reason,
                questionnaire_answers=reg.questionnaire_answers,
                used_member_invite=reg.used_member_invite,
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
                session,
                entry.activity_id,
                entry.student_id,
                track_id=entry.track_id,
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
            registrations=registration_responses,
            waitlist_entries=waitlist_responses,
            total_registered=len([r for r in registration_responses 
                                  if r.status == RegistrationStatus.REGISTERED]),
            total_waitlisted=len(waitlist_responses)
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
        # Fetch activity
        activity = await session.get(Activity, activity_id)
        if not activity:
            raise NotFoundError(f"Activity with id {activity_id} not found")
        
        # Fetch registrations with student info
        reg_stmt = (
            select(ActivityRegistration)
            .options(
                selectinload(ActivityRegistration.student)  # type: ignore[arg-type]
                .selectinload(Student.user),  # type: ignore[arg-type]
                selectinload(ActivityRegistration.track),  # type: ignore[arg-type]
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
                track_id=reg.track_id,
                track_name=reg.track.name if reg.track else None,
                status=reg.status,
                registered_at=reg.registered_at,
                withdrawn_at=reg.withdrawn_at,
                cancelled_at=reg.cancelled_at,
                cancellation_reason=reg.cancellation_reason,
                questionnaire_answers=reg.questionnaire_answers,
                used_member_invite=reg.used_member_invite,
            )
            for reg in registrations
        ]
        
        # Calculate positions for each waitlist entry
        waitlist_infos = []
        for entry in waitlist_entries:
            position = await RegistrationService._calculate_waitlist_position(
                session,
                activity_id,
                entry.student_id,
                track_id=entry.track_id,
            )
            waitlist_infos.append(
                ActivityWaitlistInfo(
                    id=entry.id,  # type: ignore
                    student_id=entry.student_id,
                    student_name=entry.student.user.name if entry.student and entry.student.user else "Unknown",
                    student_university_id=entry.student.student_id if entry.student else "Unknown",
                    student_department=entry.student.department if entry.student else "Unknown",
                    position=position or 1,  # Should never be None for WAITING entries, but provide fallback
                    status=entry.status,
                    joined_at=entry.joined_at
                )
            )
        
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
            activity_id=activity_id,
            activity_title=activity.title,
            max_participants=activity.max_participants,
            has_waitlist=activity.has_waitlist,
            waitlist_max=activity.waitlist_max,
            registrations=registration_infos,
            waitlist_entries=waitlist_infos,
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
        # Fetch activity
        activity = await session.get(Activity, activity_id)
        if not activity:
            raise NotFoundError(f"Activity with id {activity_id} not found")
        
        # Fetch REGISTERED participants only (not withdrawn/cancelled)
        reg_stmt = (
            select(ActivityRegistration)
            .options(
                selectinload(ActivityRegistration.student)  # type: ignore[arg-type]
                .selectinload(Student.user)  # type: ignore[arg-type]
            )
            .where(
                ActivityRegistration.activity_id == activity_id,
                ActivityRegistration.status == RegistrationStatus.REGISTERED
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
                registered_at=reg.registered_at
            )
            for reg in registrations
        ]
        
        # Fetch waitlist if enabled (WAITING status only)
        # Order by joined_at for true FIFO ordering (position can have gaps after promotions)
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
                    RegistrationWaitlist.status == WaitlistStatus.WAITING
                )
                .order_by(col(RegistrationWaitlist.joined_at).asc())
            )
            wait_result = await session.exec(wait_stmt)
            waitlist_data = wait_result.all()
            
            # Generate sequential positions based on FIFO order (joined_at)
            waitlist_entries = [
                PublicWaitlistEntry(
                    position=idx + 1,  # 1-based position from FIFO order
                    student_name=entry.student.user.name if entry.student and entry.student.user else "Unknown",
                    student_department=entry.student.department if entry.student else None,
                    joined_at=entry.joined_at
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
        
        return ActivityParticipantsResponse(
            activity_id=activity_id,
            activity_title=activity.title,
            max_participants=activity.max_participants,
            participants=participants,
            participant_count=participant_count,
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
        activity_id: int,
        track_id: Optional[int] = None,
    ) -> int:
        """Count registrations with REGISTERED status."""
        stmt = select(func.count(ActivityRegistration.id)).where(  # type: ignore[arg-type]
            ActivityRegistration.activity_id == activity_id,
            ActivityRegistration.status == RegistrationStatus.REGISTERED
        )
        if track_id is not None:
            stmt = stmt.where(ActivityRegistration.track_id == track_id)
        result = await session.exec(stmt)
        count = result.one()
        return count or 0
    
    @staticmethod
    async def _count_waiting_entries(
        session: AsyncSession,
        activity_id: int,
        track_id: Optional[int] = None,
    ) -> int:
        """Count waitlist entries with WAITING status."""
        stmt = select(func.count(RegistrationWaitlist.id)).where(  # type: ignore[arg-type]
            RegistrationWaitlist.activity_id == activity_id,
            RegistrationWaitlist.status == WaitlistStatus.WAITING
        )
        if track_id is not None:
            stmt = stmt.where(RegistrationWaitlist.track_id == track_id)
        result = await session.exec(stmt)
        count = result.one()
        return count or 0
    
    @staticmethod
    async def _calculate_waitlist_position(
        session: AsyncSession,
        activity_id: int,
        student_id: int,
        track_id: Optional[int] = None,
    ) -> Optional[int]:
        """
        Calculate a student's position in the waitlist based on FIFO ordering.
        
        Position = count of WAITING entries with earlier joined_at + 1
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
        if track_id is not None:
            stmt = stmt.where(RegistrationWaitlist.track_id == track_id)
        result = await session.exec(stmt)
        entry = result.first()
        
        if not entry:
            return None
        
        # Count how many WAITING entries have an earlier joined_at timestamp
        count_stmt = select(func.count(RegistrationWaitlist.id)).where(  # type: ignore[arg-type]
            RegistrationWaitlist.activity_id == activity_id,
            RegistrationWaitlist.status == WaitlistStatus.WAITING,
            RegistrationWaitlist.joined_at < entry.joined_at
        )
        if track_id is not None:
            count_stmt = count_stmt.where(RegistrationWaitlist.track_id == track_id)
        count_result = await session.exec(count_stmt)
        earlier_count = count_result.one() or 0
        
        # Position is 1-based (count of earlier entries + 1)
        return earlier_count + 1
    
    @staticmethod
    async def _add_to_waitlist(
        session: AsyncSession,
        activity_id: int,
        student_id: int,
        track_id: int,
    ) -> RegistrationWaitlist:
        """
        Add a student to the waitlist.
        
        Position is calculated dynamically based on joined_at ordering (FIFO).
        No position field is stored - it's computed on-demand when needed.
        """
        waitlist_entry = RegistrationWaitlist(
            activity_id=activity_id,
            student_id=student_id,
            track_id=track_id,
            status=WaitlistStatus.WAITING,
            joined_at=datetime.now(timezone.utc)
        )
        
        session.add(waitlist_entry)
        await session.commit()
        await session.refresh(waitlist_entry)
        
        return waitlist_entry


# Create singleton instance for convenience
registration_service = RegistrationService()
