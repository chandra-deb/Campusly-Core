"""
Activity service - Business logic for activity creation and management.
Handles draft creation, sessions, stamp rules, and publishing.
"""
import json
import redis.asyncio as redis
from datetime import datetime, date, timezone, timedelta
from typing import Any, Optional
from uuid import uuid4
from sqlmodel import select, col, func
from sqlmodel.ext.asyncio.session import AsyncSession
from sqlalchemy.orm import selectinload
from sqlalchemy import literal_column

from app.models.organization import Organization
from app.models.activity import Activity
from app.models.activity_session import ActivitySession
from app.models.activity_registration import ActivityRegistration
from app.models.student import Student
from app.models.session_volunteer import SessionVolunteer
from app.models.registration_waitlist import RegistrationWaitlist
from app.models.stamp_rule import StampRule
from app.models.competition import CompetitionProfile
from app.utils.datetime_utils import ensure_timezone_aware
from app.models.enums import (
    ActivityEntryMode,
    ActivityStatus,
    SessionStatus,
    RegistrationStatus,
    WaitlistStatus,
    UserRegistrationState,
    ActivityRegistrationState,
)
from app.schemas.activity import (
    ActivityCreateRequest,
    ActivitySessionCreateRequest,
    ActivitySessionUpdateRequest,
    ActivityUpdateRequest,
    StampRuleCreateRequest,
    StudentRegistrationStatusResponse,
    RegistrationStatusActions,
    RegistrationStatusDeadlines,
)
from app.schemas.ai_tools_v2 import validate_questionnaire_schema
from app.core.constants import REGISTRATION_LOCKDOWN_DAYS, WITHDRAWAL_LOCKDOWN_HOURS
from app.exceptions import ConflictError, ValidationError, NotFoundError
from app.services.activity_cluster_service import (
    LIVE_CLUSTER_STATUSES,
    PUBLIC_CLUSTER_STATUSES,
    cancel_activity_jobs,
    cascade_host_status_in_tx,
    compute_member_redis_cluster_fields,
    ensure_cluster_teams_current,
    find_other_active_role,
    get_cluster_members,
    get_eligible_sessions,
    get_session_eligible_activity_ids_batch,
    has_manual_organizer_cancellation_in_siblings,
    lock_cluster_activity,
    reschedule_activity_jobs,
    reschedule_cluster_member_jobs,
    resolve_host_id,
    sync_activity_dates_from_eligible_sessions,
    sync_cluster_dates_in_tx,
    sync_cluster_redis_caches,
    validate_host_session_change_for_cluster,
)
from app.services.scheduler_service import (
    schedule_waitlist_expiration,
    schedule_attendance_reminder,
    schedule_priority_finalization,
    schedule_block_consumption,
)
from app.services.block_service import BlockService
from app.services.priority_policy import final_position_at
from app.services.registration_policy import withdrawal_deadline
from app.services.notification_service import notify_activity_published_background
from app.core.config import settings


class ActivityService:
    """Service for managing activities."""
    
    @staticmethod
    async def create_activity(
        session: AsyncSession,
        request: ActivityCreateRequest,
        created_by_user_id: str
    ) -> Activity:
       
        """
        Create a new activity in DRAFT status.
        
        Args:
            session: Database session
            request: Activity creation data
            created_by_user_id: ID of the user creating the activity
            
        Returns:
            Created Activity object
        """
        # 1. Validate Organization Exists
        org = await session.get(Organization, request.org_id)
        if not org:
            raise NotFoundError(f"Organization with id {request.org_id} not found")

        activity = Activity(
            org_id=request.org_id,
            created_by=created_by_user_id,
            title=request.title,
            description=request.description,
            category=request.category,
            type=request.type,
            requires_approval=request.requires_approval,
            reviewer_emails=request.reviewer_emails,
            questionnaire_schema=request.questionnaire_schema,
            entry_mode=request.entry_mode,
            registration_mode=request.registration_mode,
            team_size_min=request.team_size_min, team_size_max=request.team_size_max,
            max_teams=request.max_teams, max_waitlisted_teams=request.max_waitlisted_teams,
            team_grace_seconds=(settings.TEAM_MEMBERSHIP_GRACE_MINUTES * 60 if
                request.registration_mode == "TEAM" and settings.TEAM_MEMBERSHIP_GRACE_MINUTES else None),
            max_participants=request.max_participants,
            has_waitlist=request.has_waitlist,
            waitlist_max=request.waitlist_max,
            registration_open=request.registration_open,
            registration_close=request.registration_close,
            start_date=request.start_date,
            end_date=request.end_date,
            priority_departments=request.priority_departments,
            priority_academic_levels=request.priority_academic_levels,
            required_platform_for_competition=request.required_platform_for_competition,
            status=ActivityStatus.DRAFT,
            created_at=datetime.now(timezone.utc),
            updated_at=datetime.now(timezone.utc)
        )
        
        ActivityService.validate_walk_in_settings(activity)
        ActivityService.validate_team_settings(activity, enabling=True)
        ActivityService.validate_priority_settings(activity)
        session.add(activity)
        await session.commit()
        await session.refresh(activity)
        
        return activity
    
    @staticmethod
    async def add_session(
        session: AsyncSession,
        activity_id: int,
        request: ActivitySessionCreateRequest,
        activity: Activity | None = None 
    ) -> ActivitySession:
        """
        Add a session (specific date) to an activity.
        Validates that the date falls within activity's start/end range.
        Prevents duplicate sessions on the same date.
        
        Args:
            session: Database session
            activity_id: Activity ID
            request: Session creation data
            activity: Optional pre-fetched activity object (optimization)
            
        Returns:
            Created ActivitySession object
            
        Raises:
            NotFoundError: If activity doesn't exist
            ValidationError: If session date is invalid or duplicate
        """
        # Only fetch if not provided
        if not activity:
            activity = await session.get(Activity, activity_id)
            if not activity:
                raise NotFoundError(f"Activity with id {activity_id} not found")
        
        if activity.parent_activity_id is not None:
            raise ValidationError(
                "Manage sessions on the Host activity.",
                details={
                    "error_code": "CHILD_SESSIONS_MANAGED_ON_HOST",
                    "code": "CHILD_SESSIONS_MANAGED_ON_HOST",
                },
            )

        activity, _children = await ActivityService._prepare_cluster_schedule_edit(session, activity)
        if activity.parent_activity_id is not None:
            raise ValidationError(
                "Manage sessions on the Host activity.",
                details={
                    "error_code": "CHILD_SESSIONS_MANAGED_ON_HOST",
                    "code": "CHILD_SESSIONS_MANAGED_ON_HOST",
                },
            )

        # Check for duplicate session on same date
        stmt = select(ActivitySession).where(
            ActivitySession.activity_id == activity_id,
            ActivitySession.session_date == request.session_date
        )
        result = await session.exec(stmt)
        existing = result.first()
        
        if existing:
            raise ValidationError(
                f"A session already exists for {request.session_date}. "
                f"Cannot add duplicate sessions on the same date."
            )
        
        # Validate registration_close is at least N days before earliest session start datetime
        if activity.registration_close and activity.registration_mode != "TEAM":
            min_start_stmt = select(func.min(ActivitySession.start_time)).where(
                ActivitySession.activity_id == activity_id
            )
            min_start_result = await session.exec(min_start_stmt)
            earliest_existing_start = min_start_result.one()

            requested_start = ensure_timezone_aware(request.start_time)
            earliest_session_start = requested_start
            if earliest_existing_start is not None:
                earliest_existing_start = ensure_timezone_aware(earliest_existing_start)
                if earliest_existing_start < requested_start:
                    earliest_session_start = earliest_existing_start

            registration_close = ensure_timezone_aware(activity.registration_close)
            latest_allowed_close = earliest_session_start - timedelta(days=REGISTRATION_LOCKDOWN_DAYS)

            if registration_close > latest_allowed_close:
                raise ValidationError(
                    f"Registration must close at least {REGISTRATION_LOCKDOWN_DAYS} day(s) before the first session starts. "
                    f"Earliest session start is {earliest_session_start.isoformat()}, "
                    f"so registration must close on or before {latest_allowed_close.isoformat()}. "
                    f"Current registration_close is {registration_close.isoformat()}."
                )
        
        # Calculate session number (next in sequence)
        stmt = select(ActivitySession).where(
            ActivitySession.activity_id == activity_id
        ).order_by(col(ActivitySession.session_number).desc())
        result = await session.exec(stmt)
        last_session = result.first()
        
        next_session_number = 1 if not last_session else last_session.session_number + 1
        
        # Create session
        activity_session = ActivitySession(
            activity_id=activity_id,
            session_number=next_session_number,
            session_date=request.session_date,
            location=request.location,
            start_time=request.start_time,
            end_time=request.end_time,
            status=SessionStatus.SCHEDULED,
            created_at=datetime.now(timezone.utc)
        )
        
        session.add(activity_session)
        await session.flush()  # Flush so the new session is included in the aggregation

        # Business rule: the activity creator (president) is a default volunteer
        # of every session they create.
        await ActivityService._assign_creator_as_volunteer(
            session=session,
            activity=activity,
            activity_session=activity_session,
        )

        await sync_cluster_dates_in_tx(session, activity_id)
        await session.flush()
        from app.services.scheduled_action_service import (
            reconcile_scheduled_actions_for_activity_tx,
        )
        for member_id in (activity_id, *(c.id for c in _children if c.id is not None)):
            await reconcile_scheduled_actions_for_activity_tx(
                session,
                member_id,
                event_kind="session_added",
            )
        await session.commit()
        await session.refresh(activity_session)
        await reschedule_cluster_member_jobs(session, activity_id)
        
        return activity_session

    @staticmethod
    async def _assign_creator_as_volunteer(
        session: AsyncSession,
        activity: Activity,
        activity_session: ActivitySession,
    ) -> Optional[SessionVolunteer]:
        """
        Assign the activity creator (president) as a volunteer of a new session.

        This is best-effort and never blocks session creation:
        - Skips if the creator has no student profile (e.g. an admin created
          the activity).
        - Skips if the creator is already assigned to this session.

        Args:
            session: Database session (not committed here; caller commits)
            activity: Activity being created under
            activity_session: The freshly flushed ActivitySession

        Returns:
            The created SessionVolunteer, or None if skipped
        """
        assert activity_session.id is not None, "Session must be flushed before assigning volunteers"

        if not activity.created_by:
            return None

        # Resolve creator's user ID -> student profile
        student_stmt = select(Student).where(Student.user_id == activity.created_by)
        student_result = await session.exec(student_stmt)
        creator_student = student_result.first()
        if not creator_student or creator_student.id is None:
            # Admin (or non-student) created this activity - no volunteer to add
            return None

        # Idempotency: skip if already assigned
        existing_stmt = select(SessionVolunteer).where(
            SessionVolunteer.session_id == activity_session.id,
            SessionVolunteer.student_id == creator_student.id,
        )
        existing_result = await session.exec(existing_stmt)
        if existing_result.first():
            return None

        volunteer = SessionVolunteer(
            session_id=activity_session.id,
            student_id=creator_student.id,
            assigned_by_user_id=activity.created_by,
            is_active=True,
        )
        session.add(volunteer)
        await session.flush()

        return volunteer
    
    @staticmethod
    async def update_session(
        session: AsyncSession,
        activity_id: int,
        session_id: int,
        request: ActivitySessionUpdateRequest
    ) -> ActivitySession:
        """
        Update an existing session.
        Sessions can only be updated if they are in the future (start_time > now).
        
        Args:
            session: Database session
            activity_id: Activity ID
            session_id: Session ID to update
            request: Updated session data
            
        Returns:
            Updated ActivitySession object
            
        Raises:
            NotFoundError: If activity or session doesn't exist
            ValidationError: If session is live/past or validation fails
        """
        # Fetch activity
        activity = await session.get(Activity, activity_id)
        if not activity:
            raise NotFoundError(f"Activity with id {activity_id} not found")
        if activity.parent_activity_id is not None:
            raise ValidationError(
                "Manage sessions on the Host activity.",
                details={
                    "error_code": "CHILD_SESSIONS_MANAGED_ON_HOST",
                    "code": "CHILD_SESSIONS_MANAGED_ON_HOST",
                },
            )
        
        activity, _children = await ActivityService._prepare_cluster_schedule_edit(session, activity)
        if activity.parent_activity_id is not None:
            raise ValidationError(
                "Manage sessions on the Host activity.",
                details={
                    "error_code": "CHILD_SESSIONS_MANAGED_ON_HOST",
                    "code": "CHILD_SESSIONS_MANAGED_ON_HOST",
                },
            )

        # Fetch session
        activity_session = await session.get(ActivitySession, session_id)
        if not activity_session:
            raise NotFoundError(f"Session with id {session_id} not found")
        
        # Verify session belongs to activity
        if activity_session.activity_id != activity_id:
            raise NotFoundError(f"Session {session_id} does not belong to activity {activity_id}")
        
        # Check if session is in future (can only edit future sessions)
        now = datetime.now(timezone.utc)
        if activity_session.start_time <= now:
            raise ValidationError(
                "Cannot modify a session that is live or has already occurred"
            )
        
        # Check for duplicate session on same date (excluding current session)
        stmt = select(ActivitySession).where(
            ActivitySession.activity_id == activity_id,
            ActivitySession.session_date == request.session_date,
            ActivitySession.id != session_id
        )
        result = await session.exec(stmt)
        existing = result.first()
        
        if existing:
            raise ValidationError(
                f"A session already exists for {request.session_date}. "
                f"Cannot have duplicate sessions on the same date."
            )

        # Validate registration_close is at least N days before earliest session start datetime
        if activity.registration_close and activity.registration_mode != "TEAM":
            min_start_stmt = select(func.min(ActivitySession.start_time)).where(
                ActivitySession.activity_id == activity_id,
                ActivitySession.id != session_id
            )
            min_start_result = await session.exec(min_start_stmt)
            earliest_other_start = min_start_result.one()

            requested_start = ensure_timezone_aware(request.start_time)
            earliest_session_start = requested_start
            if earliest_other_start is not None:
                earliest_other_start = ensure_timezone_aware(earliest_other_start)
                if earliest_other_start < requested_start:
                    earliest_session_start = earliest_other_start

            registration_close = ensure_timezone_aware(activity.registration_close)
            latest_allowed_close = earliest_session_start - timedelta(days=REGISTRATION_LOCKDOWN_DAYS)

            if registration_close > latest_allowed_close:
                raise ValidationError(
                    f"Registration must close at least {REGISTRATION_LOCKDOWN_DAYS} day(s) before the first session starts. "
                    f"Earliest session start is {earliest_session_start.isoformat()}, "
                    f"so registration must close on or before {latest_allowed_close.isoformat()}. "
                    f"Current registration_close is {registration_close.isoformat()}."
                )
        
        # Update session
        activity_session.session_date = request.session_date
        activity_session.location = request.location
        activity_session.start_time = request.start_time
        activity_session.end_time = request.end_time
        
        session.add(activity_session)
        await session.flush()  # Flush so the updated session is included in the aggregation
        await sync_cluster_dates_in_tx(session, activity_id)
        await session.flush()
        from app.services.scheduled_action_service import (
            reconcile_scheduled_actions_for_activity_tx,
        )
        for member_id in (activity_id, *(c.id for c in _children if c.id is not None)):
            await reconcile_scheduled_actions_for_activity_tx(
                session,
                member_id,
                event_kind="session_updated",
            )
        await session.commit()
        await session.refresh(activity_session)
        await reschedule_cluster_member_jobs(session, activity_id)
        
        return activity_session
    
    @staticmethod
    async def delete_session(
        session: AsyncSession,
        activity_id: int,
        session_id: int
    ) -> dict:
        """
        Delete a session.
        Sessions can only be deleted if they are in the future (start_time > now).
        
        Args:
            session: Database session
            activity_id: Activity ID
            session_id: Session ID to delete
            
        Returns:
            Dict with deletion confirmation
            
        Raises:
            NotFoundError: If activity or session doesn't exist
            ValidationError: If session is live/past
        """
        # Fetch activity
        activity = await session.get(Activity, activity_id)
        if not activity:
            raise NotFoundError(f"Activity with id {activity_id} not found")
        if activity.parent_activity_id is not None:
            raise ValidationError(
                "Manage sessions on the Host activity.",
                details={
                    "error_code": "CHILD_SESSIONS_MANAGED_ON_HOST",
                    "code": "CHILD_SESSIONS_MANAGED_ON_HOST",
                },
            )
        
        activity, children = await ActivityService._prepare_cluster_schedule_edit(session, activity)
        if activity.parent_activity_id is not None:
            raise ValidationError(
                "Manage sessions on the Host activity.",
                details={
                    "error_code": "CHILD_SESSIONS_MANAGED_ON_HOST",
                    "code": "CHILD_SESSIONS_MANAGED_ON_HOST",
                },
            )

        # Fetch session
        activity_session = await session.get(ActivitySession, session_id)
        if not activity_session:
            raise NotFoundError(f"Session with id {session_id} not found")
        
        # Verify session belongs to activity
        if activity_session.activity_id != activity_id:
            raise NotFoundError(f"Session {session_id} does not belong to activity {activity_id}")
        
        # Check if session is in future (can only delete future sessions)
        now = datetime.now(timezone.utc)
        if activity_session.start_time <= now:
            raise ValidationError(
                "Cannot delete a session that is live or has already occurred"
            )

        await validate_host_session_change_for_cluster(
            session, activity, children, deleting_session_id=session_id
        )
        
        # Delete session
        await session.delete(activity_session)
        await session.flush()  # Flush so the deleted session is removed from the aggregation
        await sync_cluster_dates_in_tx(session, activity_id)
        await session.flush()
        from app.services.scheduled_action_service import (
            reconcile_scheduled_actions_for_activity_tx,
        )
        for member_id in (activity_id, *(c.id for c in children if c.id is not None)):
            await reconcile_scheduled_actions_for_activity_tx(
                session,
                member_id,
                event_kind="session_deleted",
                deleted_session_id=session_id,
            )
        await session.commit()
        
        await reschedule_cluster_member_jobs(session, activity_id)

        return {
            "session_id": session_id,
            "activity_id": activity_id,
            "status": "deleted",
            "message": f"Session {session_id} deleted successfully"
        }
    
    @staticmethod
    async def add_stamp_rule(
        session: AsyncSession,
        activity_id: int,
        request: StampRuleCreateRequest,
        activity: Activity | None = None
    ) -> StampRule:
        """
        Add a stamp rule to an activity.
        
        Args:
            session: Database session
            activity_id: Activity ID
            request: Stamp rule creation data
            activity: Optional pre-fetched activity object (optimization)
            
        Returns:
            Created StampRule object
            
        Raises:
            NotFoundError: If activity doesn't exist
            ValidationError: If rule configuration is invalid
        """
        # Only fetch if not provided
        if not activity:
            activity = await session.get(Activity, activity_id)
            if not activity:
                raise NotFoundError(f"Activity with id {activity_id} not found")
        
        # Validate activity is still in DRAFT status
        if activity.status != ActivityStatus.DRAFT:
            raise ValidationError(
                f"Cannot add stamp rules to activity with status '{activity.status.value}'. "
                "Only DRAFT activities can be modified."
            )
        
        # =====================================================================
        # Check Maximum Stamp Rules Limit (based on session count)
        # =====================================================================
        # Rule: max_rules = min(session_count, 4)
        # - 1 session  → max 1 rule (only one thing to attend)
        # - 2 sessions → max 2 rules (could have "attend 1" and "attend both")
        # - 3 sessions → max 3 rules (tiered rules)
        # - 4+ sessions → max 4 rules (e.g., 2 range rules + attendance + manual)
        MAX_STAMP_RULES = 4
        
        # Count existing sessions
        session_count_stmt = select(ActivitySession).where(
            ActivitySession.activity_id == activity_id
        )
        session_count_result = await session.exec(session_count_stmt)
        session_count = len(session_count_result.all())
        
        if session_count == 0:
            raise ValidationError(
                "Cannot add stamp rules: activity has no sessions. "
                "Add at least one session first."
            )
        
        # Calculate max allowed rules based on session count
        max_rules = min(session_count, MAX_STAMP_RULES)
        
        # Count existing rules
        existing_rules_stmt = select(StampRule).where(StampRule.activity_id == activity_id)
        existing_rules_result = await session.exec(existing_rules_stmt)
        existing_rules_count = len(existing_rules_result.all())
        
        if existing_rules_count >= max_rules:
            raise ValidationError(
                f"Activity has {session_count} session(s) and already has {existing_rules_count} stamp rule(s). "
                f"Maximum allowed for {session_count} session(s) is {max_rules} rule(s)."
            )
        
        # =====================================================================
        # Check for Duplicate Rule Name
        # =====================================================================
        # Each stamp rule within an activity must have a unique name
        duplicate_name_stmt = select(StampRule).where(
            StampRule.activity_id == activity_id,
            StampRule.name == request.name
        )
        duplicate_name_result = await session.exec(duplicate_name_stmt)
        if duplicate_name_result.first():
            raise ValidationError(
                f"A stamp rule with name '{request.name}' already exists for this activity. "
                "Each stamp rule must have a unique name."
            )
        
        # =====================================================================
        # Rule-Type-Specific Validation
        # =====================================================================
        await ActivityService._validate_stamp_rule_by_type(
            session=session,
            activity_id=activity_id,
            request=request
        )
        
        # If there's a dependency, validate it exists and check for circular dependencies
        if request.dependent_on_rule_id:
            parent_rule = await session.get(StampRule, request.dependent_on_rule_id)
            if not parent_rule:
                raise NotFoundError(
                    f"Dependent rule with id {request.dependent_on_rule_id} not found"
                )
            # Verify parent rule belongs to the same activity
            if parent_rule.activity_id != activity_id:
                raise ValidationError(
                    "Dependent rule must belong to the same activity"
                )
            
            # Check for circular dependencies
            # Walk up the dependency chain to ensure no cycles
            await ActivityService._check_circular_dependency(
                session=session,
                parent_rule_id=request.dependent_on_rule_id,
                visited_ids=set()
            )
        
        # =====================================================================
        # Calculate Next Display Order (Auto-increment)
        # =====================================================================
        # Similar to session_number, we auto-calculate display_order to prevent conflicts
        display_order_stmt = select(StampRule).where(
            StampRule.activity_id == activity_id
        ).order_by(col(StampRule.display_order).desc())
        display_order_result = await session.exec(display_order_stmt)
        last_rule = display_order_result.first()
        
        next_display_order = 1 if not last_rule else last_rule.display_order + 1
        
        # Create rule
        stamp_rule = StampRule(
            activity_id=activity_id,
            rule_type=request.rule_type,
            name=request.name,
            description=request.description,
            required_sessions=request.required_sessions,
            from_session_number=request.from_session_number,
            to_session_number=request.to_session_number,
            dependent_on_rule_id=request.dependent_on_rule_id,
            display_order=next_display_order,
            created_at=datetime.now(timezone.utc)
        )
        
        session.add(stamp_rule)
        await session.commit()
        await session.refresh(stamp_rule)
        
        return stamp_rule
    
    @staticmethod
    async def _validate_stamp_rule_by_type(
        session: AsyncSession,
        activity_id: int,
        request: StampRuleCreateRequest
    ) -> None:
        """
        Validate stamp rule configuration based on rule type.
        
        📚 LEARNING NOTE:
        Different rule types have different requirements:
        - SESSION_RANGE: Needs session range and required count
        - ALL_SESSIONS: No extra params needed
        - PER_SESSION: No extra params needed  
        - MANUAL: No extra params needed
        
        Args:
            session: Database session
            activity_id: Activity ID
            request: Stamp rule creation data
            
        Raises:
            ValidationError: If rule configuration is invalid for its type
        """
        from app.models.enums import StampRuleType
        
        if request.rule_type == StampRuleType.SESSION_RANGE:
            # SESSION_RANGE requires: from, to, and required_sessions
            if request.from_session_number is None:
                raise ValidationError(
                    "SESSION_RANGE rules require 'from_session_number'"
                )
            if request.to_session_number is None:
                raise ValidationError(
                    "SESSION_RANGE rules require 'to_session_number'"
                )
            if request.required_sessions is None:
                raise ValidationError(
                    "SESSION_RANGE rules require 'required_sessions'"
                )
            
            # Validate range makes sense
            range_size = request.to_session_number - request.from_session_number + 1
            if request.required_sessions > range_size:
                raise ValidationError(
                    f"required_sessions ({request.required_sessions}) cannot exceed "
                    f"the session range size ({range_size} sessions from {request.from_session_number} to {request.to_session_number})"
                )
            
            # Validate sessions exist in activity
            stmt = select(ActivitySession).where(
                ActivitySession.activity_id == activity_id,
                ActivitySession.session_number >= request.from_session_number,
                ActivitySession.session_number <= request.to_session_number
            )
            result = await session.exec(stmt)
            existing_sessions = result.all()
            
            if len(existing_sessions) < range_size:
                existing_numbers = [s.session_number for s in existing_sessions]
                raise ValidationError(
                    f"Session range {request.from_session_number}-{request.to_session_number} references "
                    f"sessions that don't exist. Existing sessions in range: {existing_numbers or 'none'}. "
                    "Add sessions first before creating stamp rules."
                )
        
        elif request.rule_type == StampRuleType.ALL_SESSIONS:
            # ALL_SESSIONS: No extra validation needed here.
            # We already verified sessions exist in the max-rules check above.
            pass
        
        elif request.rule_type == StampRuleType.PER_SESSION:
            # PER_SESSION: one stamp per attended session
            # Session range params are optional (can limit to specific sessions)
            pass
        
        elif request.rule_type == StampRuleType.MANUAL:
            # MANUAL: no validation needed, president issues manually
            pass
    
    @staticmethod
    async def _check_circular_dependency(
        session: AsyncSession,
        parent_rule_id: int,
        visited_ids: set[int]
    ) -> None:
        """
        Walk up the dependency chain to detect circular dependencies.
        
        📚 LEARNING NOTE:
        This prevents scenarios like:
        - Rule A depends on Rule B, Rule B depends on Rule A (direct cycle)
        - Rule A → Rule B → Rule C → Rule A (indirect cycle)
        
        We use a visited set to track which rules we've seen while walking up.
        If we encounter a rule we've already visited, we have a cycle.
        
        Args:
            session: Database session
            parent_rule_id: The ID of the parent rule to start checking from
            visited_ids: Set of rule IDs already visited in this chain
            
        Raises:
            ValidationError: If a circular dependency is detected
        """
        current_id = parent_rule_id
        
        while current_id is not None:
            if current_id in visited_ids:
                raise ValidationError(
                    "Circular dependency detected in stamp rules. "
                    "A rule cannot depend on itself or create a dependency loop."
                )
            
            visited_ids.add(current_id)
            
            # Fetch the current rule to check its parent
            current_rule = await session.get(StampRule, current_id)
            if not current_rule:
                break  # Rule not found, chain ends
            
            current_id = current_rule.dependent_on_rule_id
    
    @staticmethod
    async def _sync_activity_dates(session: AsyncSession, activity_id: int) -> None:
        """
        Dynamically calculate and update the activity start_date and end_date
        from its eligible Host sessions. When called on a Host, also syncs all children.
        """
        activity = await session.get(Activity, activity_id)
        if not activity:
            return
        if activity.parent_activity_id is None:
            await sync_cluster_dates_in_tx(session, activity_id)
        else:
            await sync_activity_dates_from_eligible_sessions(session, activity)

    @staticmethod
    def validate_priority_settings(activity: Activity, first_session_start=None) -> None:
        if not activity.is_priority_activity:
            return
        if activity.requires_approval:
            raise ValidationError("Priority allocation cannot be combined with manual approval.")
        opening = ensure_timezone_aware(activity.registration_open)
        closing = ensure_timezone_aware(activity.registration_close)
        if not opening or not closing or opening >= closing:
            raise ValidationError("Priority activities require valid registration opening and closing times.")
        start = ensure_timezone_aware(first_session_start or activity.start_date)
        if start:
            if (closing > start - timedelta(days=REGISTRATION_LOCKDOWN_DAYS)
                    or closing >= start - timedelta(hours=WITHDRAWAL_LOCKDOWN_HOURS)):
                raise ValidationError("Priority registration must close before the activity/withdrawal deadline.")

    @staticmethod
    async def publish_activity(
        session: AsyncSession,
        redis_client: redis.Redis,
        activity_id: int,
        activity: Activity | None = None,
        *,
        publish_children: bool = False,
        notify_students: Optional[bool] = None,
    ) -> Activity:
        """
        Publish an activity, making it visible to students.
        Validates that activity has at least one eligible session before publishing.
        For child roles, requires Host to be PUBLISHED or ACTIVE.
        """
        await ensure_cluster_teams_current(session, activity_id)
        host, target, children = await lock_cluster_activity(
            session, activity_id, lock_all_children=True
        )
        # Validate current status
        if target.status != ActivityStatus.DRAFT:
            raise ValidationError(
                f"Only DRAFT activities can be published. Current status: {target.status}"
            )

        is_child = target.parent_activity_id is not None
        if is_child and host.status not in LIVE_CLUSTER_STATUSES:
            raise ValidationError(
                "Host activity must be published before publishing a linked role."
            )

        eligible_sessions = await get_eligible_sessions(
            session, target.id, include_cancelled=False
        )
        if not eligible_sessions:
            raise ValidationError(
                "Cannot publish activity without any sessions. Add at least one session first."
            )

        first_start = min(s.start_time for s in eligible_sessions)
        target.start_date = first_start
        target.end_date = max(s.end_time for s in eligible_sessions)

        ActivityService.validate_walk_in_settings(target)
        ActivityService.validate_team_settings(
            target, first_session_start=first_start, publishing=True, enabling=True
        )
        ActivityService.validate_priority_settings(target, first_start)

        if target.entry_mode == ActivityEntryMode.WALK_IN:
            await ActivityService.warm_activity_cache(session, redis_client, activity_id)
        elif target.registration_mode == "TEAM":
            await redis_client.hset(
                f"activity:{activity_id}:config", mapping={"registration_mode": "TEAM"}
            )

        now_utc = datetime.now(timezone.utc)
        target.status = ActivityStatus.PUBLISHED
        target.published_at = now_utc
        target.updated_at = now_utc
        session.add(target)

        published_list: list[Activity] = [target]
        if publish_children and not is_child:
            for child in children:
                if child.id is None or child.status != ActivityStatus.DRAFT:
                    continue
                child_sessions = await get_eligible_sessions(
                    session, child.id, include_cancelled=False
                )
                if not child_sessions:
                    raise ValidationError(
                        f"Cannot publish child role '{child.role_label}' without any eligible sessions."
                    )
                child_first = min(s.start_time for s in child_sessions)
                child.start_date = child_first
                child.end_date = max(s.end_time for s in child_sessions)
                ActivityService.validate_walk_in_settings(child)
                ActivityService.validate_team_settings(
                    child, first_session_start=child_first, publishing=True, enabling=True
                )
                ActivityService.validate_priority_settings(child, child_first)
                if child.registration_mode == "TEAM":
                    await redis_client.hset(
                        f"activity:{child.id}:config", mapping={"registration_mode": "TEAM"}
                    )
                child.status = ActivityStatus.PUBLISHED
                child.published_at = now_utc
                child.updated_at = now_utc
                session.add(child)
                published_list.append(child)

        await session.flush()
        from app.services.scheduled_action_service import (
            reconcile_scheduled_actions_for_activity_tx,
        )
        for act in published_list:
            if act.id is not None:
                await reconcile_scheduled_actions_for_activity_tx(
                    session,
                    act.id,
                    event_kind="activity_published",
                )
        await session.commit()
        for act in published_list:
            await session.refresh(act)

        # Ensure organization is loaded on target for ActivityResponse.org_name
        target_loaded = (
            await session.exec(
                select(Activity)
                .options(selectinload(Activity.organization))  # type: ignore[arg-type]
                .where(Activity.id == target.id)
            )
        ).one()

        for act in published_list:
            assert act.id is not None
            await reschedule_activity_jobs(act)
            try:
                await ActivityService.warm_activity_cache(
                    session=session,
                    redis_client=redis_client,
                    activity_id=act.id,
                )
            except Exception:
                import logging
                logging.getLogger(__name__).exception(
                    "Post-publish cache warm failed for activity=%s", act.id
                )

        assert host.id is not None
        await sync_cluster_redis_caches(session, redis_client, host.id)

        # Global push policy: Host/standalone broadcasts by default; child roles default False.
        should_notify = (not is_child) if notify_students is None else bool(notify_students)
        if should_notify and target_loaded.id is not None:
            notify_activity_published_background(target_loaded.id, target_loaded.title)

        return target_loaded

    @staticmethod
    async def cancel_activity(
        session: AsyncSession,
        redis_client: Optional[redis.Redis],
        activity_id: int,
        *,
        reason: Optional[str] = None,
        actor=None,
    ) -> Activity:
        """Cancel a standalone, Host (cascading to all children), or single child activity."""
        await ensure_cluster_teams_current(session, activity_id)
        host, target, children = await lock_cluster_activity(
            session, activity_id, lock_all_children=True
        )
        if target.status in (ActivityStatus.CANCELLED, ActivityStatus.COMPLETED, ActivityStatus.ARCHIVED):
            raise ValidationError(
                f"Cannot cancel activity with status '{target.status.value}'."
            )
        now_utc = datetime.now(timezone.utc)
        cancelled_ids: list[int] = [int(target.id)]  # type: ignore[arg-type]

        if target.registration_mode == "TEAM":
            from app.models.team_registration import ActivityTeam, ACTIVE_TEAM_STATUSES
            from app.services.team_registration_service import TeamRegistrationService

            teams = list(
                (
                    await session.exec(
                        select(ActivityTeam)
                        .where(ActivityTeam.activity_id == target.id)
                        .order_by(ActivityTeam.id.asc())
                        .with_for_update()
                        .execution_options(populate_existing=True)
                    )
                ).all()
            )
            svc = TeamRegistrationService(session, actor)
            svc.activity = target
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
            active_regs = list(
                (
                    await session.exec(
                        select(ActivityRegistration).where(
                            ActivityRegistration.activity_id == target.id,
                            ActivityRegistration.status.in_(
                                (
                                    RegistrationStatus.REGISTERED,
                                    RegistrationStatus.PENDING_APPROVAL,
                                    RegistrationStatus.PENDING_PRIORITY,
                                )
                            ),
                        )
                    )
                ).all()
            )
            for reg in active_regs:
                reg.status = RegistrationStatus.CANCELLED
                reg.cancelled_at = now_utc
                reg.cancelled_by = None
                reg.cancellation_reason = reason or "Activity cancelled"
                session.add(reg)
            active_wls = list(
                (
                    await session.exec(
                        select(RegistrationWaitlist).where(
                            RegistrationWaitlist.activity_id == target.id,
                            RegistrationWaitlist.status == WaitlistStatus.WAITING,
                        )
                    )
                ).all()
            )
            for wl in active_wls:
                wl.status = WaitlistStatus.CANCELLED
                session.add(wl)

        target.status = ActivityStatus.CANCELLED
        target.updated_at = now_utc
        session.add(target)

        if target.parent_activity_id is None and children:
            child_ids = await cascade_host_status_in_tx(
                session,
                host,
                children,
                ActivityStatus.CANCELLED,
                now=now_utc,
                actor=actor,
                reason=reason,
            )
            cancelled_ids.extend(child_ids)

        await session.flush()
        from app.services.scheduled_action_service import (
            reconcile_scheduled_actions_for_activity_tx,
        )
        for cid in cancelled_ids:
            await reconcile_scheduled_actions_for_activity_tx(
                session,
                cid,
                event_kind="activity_cancelled",
                now_utc=now_utc,
            )

        await session.commit()
        await session.refresh(target)

        for cid in cancelled_ids:
            cancel_activity_jobs(cid)
        assert host.id is not None
        from app.services.activity_cluster_service import clear_cancelled_activity_redis

        await clear_cancelled_activity_redis(redis_client, cancelled_ids)
        await sync_cluster_redis_caches(session, redis_client, host.id)
        return target

    @staticmethod
    async def transition_activity_status(
        session: AsyncSession,
        redis_client: Optional[redis.Redis],
        activity_id: int,
        new_status: ActivityStatus,
        *,
        reason: Optional[str] = None,
        actor=None,
    ) -> Activity:
        """Transition an activity's status, cascading Host transitions to non-terminal children."""
        if new_status == ActivityStatus.CANCELLED:
            return await ActivityService.cancel_activity(
                session, redis_client, activity_id, reason=reason, actor=actor
            )
        await ensure_cluster_teams_current(session, activity_id)
        host, target, children = await lock_cluster_activity(
            session, activity_id, lock_all_children=True
        )
        now_utc = datetime.now(timezone.utc)
        target.status = new_status
        target.updated_at = now_utc
        session.add(target)
        affected_ids = [int(target.id)]  # type: ignore[arg-type]
        if target.parent_activity_id is None and children:
            cascaded = await cascade_host_status_in_tx(
                session, host, children, new_status, now=now_utc, actor=actor, reason=reason
            )
            affected_ids.extend(cascaded)
        await session.flush()
        from app.services.scheduled_action_service import (
            reconcile_scheduled_actions_for_activity_tx,
        )
        for aid in affected_ids:
            await reconcile_scheduled_actions_for_activity_tx(
                session,
                aid,
                event_kind="activity_status_changed",
                now_utc=now_utc,
            )
        await session.commit()
        await session.refresh(target)
        if new_status in (ActivityStatus.COMPLETED, ActivityStatus.ARCHIVED):
            for aid in affected_ids:
                cancel_activity_jobs(aid)
        assert host.id is not None
        await sync_cluster_redis_caches(session, redis_client, host.id)
        return target
    
    @staticmethod
    async def warm_activity_cache(
        session: AsyncSession,
        redis_client: redis.Redis,
        activity_id: int
    ) -> None:
        """
        Warms up the Redis cache for an activity to handle high-concurrency registration.
        Populates config, details, count, ticket_seq, and participants hash.
        """
        # 1. Fetch Activity with counts
        stmt = (
            select(Activity)
            .where(Activity.id == activity_id)
            .options(
                selectinload(Activity.organization),  # type: ignore[arg-type]
                selectinload(Activity.sessions),
                selectinload(Activity.stamp_rules)
            )
        )
        result = await session.exec(stmt)
        activity = result.first()
        
        if not activity:
            return

        cluster_host_id, live_member_ids, cluster_fields = await compute_member_redis_cluster_fields(
            session, activity
        )
        if cluster_host_id is not None:
            cluster_key = f"cluster:{cluster_host_id}:members"
            await redis_client.delete(cluster_key)
            if len(live_member_ids) >= 2:
                await redis_client.sadd(cluster_key, *[str(mid) for mid in live_member_ids])

        if activity.entry_mode == ActivityEntryMode.WALK_IN:
            await redis_client.hset(
                f"activity:{activity_id}:config",
                mapping={"entry_mode": activity.entry_mode, **cluster_fields},
            )
            await redis_client.delete(f"activity:{activity_id}:details", f"activity:{activity_id}:warmed")
            return

        if activity.registration_mode == "TEAM":
            await redis_client.hset(
                f"activity:{activity_id}:config",
                mapping={"registration_mode": "TEAM", **cluster_fields},
            )
            await redis_client.delete(f"activity:{activity_id}:details", f"activity:{activity_id}:warmed")
            return

        # Fetch current registrations and waitlist entries
        reg_stmt = select(ActivityRegistration.student_id).where(
            ActivityRegistration.activity_id == activity_id,
            ActivityRegistration.status == RegistrationStatus.REGISTERED
        )
        reg_result = await session.exec(reg_stmt)
        registered_ids = reg_result.all()

        wait_stmt = select(RegistrationWaitlist.student_id).where(
            RegistrationWaitlist.activity_id == activity_id,
            RegistrationWaitlist.status == WaitlistStatus.WAITING
        )
        wait_result = await session.exec(wait_stmt)
        waiting_ids = wait_result.all()

        # 2. Populate Activity Config (for Lua scripts)
        config_key = f"activity:{activity_id}:config"
        max_p = activity.max_participants if activity.max_participants is not None else -1
        wl_max = activity.waitlist_max if activity.waitlist_max is not None else -1
        reg_close = ensure_timezone_aware(activity.registration_close).isoformat() if activity.registration_close else ""
        reg_open = ensure_timezone_aware(activity.registration_open).isoformat() if activity.registration_open else ""

        req_platform = activity.required_platform_for_competition if activity.required_platform_for_competition else ""

        await redis_client.hset(config_key, mapping={
            "org_id": activity.org_id,
            "entry_mode": activity.entry_mode.value if hasattr(activity.entry_mode, "value") else str(activity.entry_mode),
            "registration_mode": activity.registration_mode,
            "max_participants": max_p,
            "waitlist_max": wl_max,
            "has_waitlist": 1 if activity.has_waitlist else 0,
            "registration_close": reg_close,
            "registration_open": reg_open,
            "priority_departments": json.dumps(activity.priority_departments),
            "priority_academic_levels": json.dumps(activity.priority_academic_levels),
            "required_platform_for_competition": req_platform,
            **cluster_fields,
        })

        # Keep competition registration zero-DB by preparing student platform hashes
        # outside the hot register_atomic path.
        if req_platform:
            profiles_stmt = select(CompetitionProfile).where(
                CompetitionProfile.platform == req_platform
            )
            profiles_result = await session.exec(profiles_stmt)
            for profile in profiles_result.all():
                await redis_client.hset(
                    f"student:{profile.student_id}:platforms",
                    req_platform,
                    profile.handle,
                )

        # 3. Populate Activity Details (JSON for get_activity_for_student)
        details_key = f"activity:{activity_id}:details"
        
        eligible_sessions = await get_eligible_sessions(
            session, activity_id, include_cancelled=True, with_windows=False
        )
        elig_map = await get_session_eligible_activity_ids_batch(
            session, eligible_sessions, statuses=PUBLIC_CLUSTER_STATUSES
        )
        # Serialize sessions
        sessions_data = []
        for s in eligible_sessions:
            sessions_data.append({
                "id": s.id,
                "activity_id": s.activity_id,
                "session_number": s.session_number,
                "session_date": s.session_date.isoformat(),
                "start_time": s.start_time.isoformat(),
                "end_time": s.end_time.isoformat(),
                "status": s.status.value,
                "applies_to_all_roles": s.applies_to_all_roles,
                "eligible_activity_ids": elig_map.get(int(s.id), []) if s.id is not None else [],
                "location": s.location,
                "created_at": s.created_at.isoformat()
            })
            
        # Serialize stamp rules
        rules_data = []
        for r in activity.stamp_rules:
            rules_data.append({
                "id": r.id,
                "activity_id": r.activity_id,
                "rule_type": r.rule_type.value,
                "name": r.name,
                "description": r.description,
                "required_sessions": r.required_sessions,
                "from_session_number": r.from_session_number,
                "to_session_number": r.to_session_number,
                "dependent_on_rule_id": r.dependent_on_rule_id,
                "display_order": r.display_order,
                "created_at": r.created_at.isoformat()
            })

        details = {
            "id": activity.id,
            "parent_activity_id": activity.parent_activity_id,
            "role_label": activity.role_label,
            "parent_summary": None,
            "related_roles": [],
            "org_id": activity.org_id,
            "org_name": activity.org_name,
            "created_by": activity.created_by,
            "title": activity.title,
            "description": activity.description,
            "category": activity.category,
            "type": activity.type.value,
            "registration_mode": activity.registration_mode,
            "max_participants": activity.max_participants,
            "has_waitlist": activity.has_waitlist,
            "waitlist_max": activity.waitlist_max,
            "requires_approval": activity.requires_approval,
            "questionnaire_schema": activity.questionnaire_schema,
            "reviewer_emails": activity.reviewer_emails,
            "registration_open": activity.registration_open.isoformat() if activity.registration_open else None,
            "registration_close": activity.registration_close.isoformat() if activity.registration_close else None,
            "required_platform_for_competition": req_platform if req_platform != "" else None,
            "start_date": activity.start_date.isoformat() if activity.start_date else None,
            "end_date": activity.end_date.isoformat() if activity.end_date else None,
            "status": activity.status.value,
            "created_at": activity.created_at.isoformat(),
            "updated_at": activity.updated_at.isoformat(),
            "published_at": activity.published_at.isoformat() if activity.published_at else None,
            "priority_departments": activity.priority_departments,
            "priority_academic_levels": activity.priority_academic_levels,
            "priority_finalized_at": activity.priority_finalized_at.isoformat() if activity.priority_finalized_at else None,
            "sessions": sessions_data,
            "stamp_rules": rules_data
        }
        await redis_client.set(details_key, json.dumps(details))

        # 4. Populate Participants Hash, Count & Ticket Seq
        participants_key = f"activity:{activity_id}:participants"
        count_key = f"activity:{activity_id}:count"
        ticket_seq_key = f"activity:{activity_id}:ticket_seq"

        if activity.is_priority_activity:
            records = (await session.exec(select(ActivityRegistration).where(
                ActivityRegistration.activity_id == activity_id))).all()
            entries = (await session.exec(select(RegistrationWaitlist).where(
                RegistrationWaitlist.activity_id == activity_id))).all()
            receipts = {}
            for record in [*entries, *records]:
                if isinstance(record, ActivityRegistration):
                    status = record.status.value
                    accepted_at = ensure_timezone_aware(record.registered_at)
                else:
                    status = {WaitlistStatus.WAITING: "WAITLIST", WaitlistStatus.PROMOTED: "REGISTERED",
                              WaitlistStatus.CANCELLED: "LEFT_WAITLIST", WaitlistStatus.EXPIRED: "LEFT_WAITLIST"}[record.status]
                    accepted_at = ensure_timezone_aware(record.joined_at)
                receipts[str(record.student_id)] = json.dumps({
                    "status": status, "ticket_number": record.ticket_number or 0,
                    "registered_at_sec": int(accepted_at.timestamp()),
                    "registered_at_micro": accepted_at.microsecond,
                    "activity_id": activity_id, "student_id": record.student_id,
                    "is_priority": record.is_priority, "is_level_priority": record.is_level_priority,
                    "used_member_invite": record.used_member_invite,
                    "cancelled_by": (
                        record.cancelled_by
                        if isinstance(record, ActivityRegistration)
                        and record.status == RegistrationStatus.CANCELLED
                        and record.cancelled_by is not None
                        and record.cancellation_reason != "LEADER_REMOVAL"
                        else None
                    ),
                })
            # A warmer cannot clear in-flight receipts or rewind the sequence.
            await redis_client.eval("""
                local receipts = cjson.decode(ARGV[1])
                for sid, receipt in pairs(receipts) do
                    redis.call('HSETNX', KEYS[1], sid, receipt)
                end
                local count = 0
                local ticket = tonumber(redis.call('GET', KEYS[3]) or '0')
                for _, receipt in ipairs(redis.call('HVALS', KEYS[1])) do
                    local r = cjson.decode(receipt)
                    ticket = math.max(ticket, tonumber(r.ticket_number) or 0)
                    if r.status == 'PENDING_PRIORITY' or r.status == 'REGISTERED' or r.status == 'WAITLIST' then
                        count = count + 1
                    end
                end
                redis.call('SET', KEYS[2], count)
                redis.call('SET', KEYS[3], ticket)
                return count
            """, 3, participants_key, count_key, ticket_seq_key, json.dumps(receipts))
        else:
            # Preserve any in-flight Redis-only receipts and monotonic ticket_seq
            # (mirroring the priority branch above) while ensuring all DB rows are present.
            from sqlalchemy import or_

            manual_cancelled_rows = (
                await session.exec(
                    select(ActivityRegistration.student_id, ActivityRegistration.cancelled_by).where(
                        ActivityRegistration.activity_id == activity_id,
                        ActivityRegistration.status == RegistrationStatus.CANCELLED,
                        ActivityRegistration.cancelled_by.is_not(None),
                        or_(
                            ActivityRegistration.cancellation_reason.is_(None),
                            ActivityRegistration.cancellation_reason != "LEADER_REMOVAL",
                        ),
                    )
                )
            ).all()

            p_mapping: dict[str, str] = {}
            now_ts = int(datetime.now(timezone.utc).timestamp())
            for sid in registered_ids:
                p_mapping[str(sid)] = json.dumps({
                    "status": "REGISTERED",
                    "activity_id": activity_id,
                    "ticket_number": 0,
                    "ts": now_ts,
                })
            for sid in waiting_ids:
                p_mapping[str(sid)] = json.dumps({
                    "status": "WAITLIST",
                    "activity_id": activity_id,
                    "ticket_number": 0,
                    "ts": now_ts,
                })
            for sid, cancelled_by in manual_cancelled_rows:
                p_mapping[str(sid)] = json.dumps({
                    "status": "CANCELLED",
                    "activity_id": activity_id,
                    "cancelled_by": cancelled_by,
                    "ticket_number": 0,
                    "ts": now_ts,
                })

            await redis_client.eval("""
                local receipts = cjson.decode(ARGV[1])
                for sid, receipt in pairs(receipts) do
                    redis.call('HSETNX', KEYS[1], sid, receipt)
                end
                local count = 0
                local ticket = tonumber(redis.call('GET', KEYS[3]) or '0')
                for _, receipt in ipairs(redis.call('HVALS', KEYS[1])) do
                    local r = cjson.decode(receipt)
                    ticket = math.max(ticket, tonumber(r.ticket_number) or 0)
                    if r.status == 'REGISTERED' or r.status == 'WAITLIST' then
                        count = count + 1
                    end
                end
                if ticket < count then
                    ticket = count
                end
                redis.call('SET', KEYS[2], count)
                redis.call('SET', KEYS[3], ticket)
                return count
            """, 3, participants_key, count_key, ticket_seq_key, json.dumps(p_mapping))


        # 5. Set Warmed Flag
        warmed_key = f"activity:{activity_id}:warmed"
        await redis_client.set(warmed_key, "1")

        # 6. TTLs (Expiration)
        # TTL until reg_close + 24h buffer, or default 30 days if reg_close not set
        if activity.registration_close:
            ttl = int((ensure_timezone_aware(activity.registration_close) - datetime.now(timezone.utc)).total_seconds()) + (24 * 60 * 60)
            if ttl < 3600: ttl = 3600 * 24 # Minimum 24h
        else:
            ttl = 60 * 60 * 24 * 30 # 30 days
        
        keys = [config_key, details_key, participants_key, count_key, ticket_seq_key, warmed_key]
        for k in keys:
            await redis_client.expire(k, ttl)

        # 7. Warm the organization's block hash.
        # Blocks belong to the ORG (own keys, own warmed flag, own TTL) so they
        # are not wiped when activity keys are invalidated. Every cold-cache path
        # (publish, read-through in /for-student, reviewer updates) lands here.
        await BlockService.warm_org_blocks(session, redis_client, activity.org_id)

    @staticmethod
    async def get_activity_with_details(
        session: AsyncSession,
        activity_id: int
    ) -> Optional[Activity]:
        """
        Fetch an activity with its sessions and stamp rules.
        
        Args:
            session: Database session
            activity_id: Activity ID
            
        Returns:
            Activity object with relationships loaded, or None
        """
        await ensure_cluster_teams_current(session, activity_id)
        # Use selectinload to eagerly load relationships in an async-friendly way
        stmt = (
            select(Activity)
            .where(Activity.id == activity_id)
            .options(
                selectinload(Activity.organization),  # type: ignore[arg-type]
                selectinload(Activity.sessions),  # type: ignore[arg-type]
                selectinload(Activity.stamp_rules)  # type: ignore[arg-type]
            )
        )
        result = await session.exec(stmt)
        activity = result.first()
        
        if not activity:
            return None
            
        activity.sessions.sort(key=lambda s: s.session_number)
        activity.stamp_rules.sort(key=lambda r: r.display_order)
        await ActivityService._team_counts(session, activity)
        
        return activity
    
    @staticmethod
    async def list_activities(
        session: AsyncSession,
        skip: int = 0,
        limit: int = 20,
        status: Optional[ActivityStatus] = None,
        org_id: Optional[int] = None,
        include_children: bool = True,
    ) -> list[Activity]:
        """
        List activities with pagination and filtering.
        """
        stmt = select(Activity).options(selectinload(Activity.organization))
        
        if status:
            stmt = stmt.where(Activity.status == status)
            
        if org_id:
            stmt = stmt.where(Activity.org_id == org_id)

        if not include_children:
            stmt = stmt.where(Activity.parent_activity_id.is_(None))
            
        # Order by start date descending (newest first)
        stmt = stmt.order_by(col(Activity.start_date).desc())
        stmt = stmt.offset(skip).limit(limit)
        
        result = await session.exec(stmt)
        activities = list(result.all())
        from app.services.team_registration_service import ensure_team_registration_current
        for activity in activities:
            if activity.registration_mode == "TEAM":
                await ensure_team_registration_current(session, activity.id)
                await ActivityService._team_counts(session, activity)
        return activities

    # =========================================================================
    # Student Registration Status
    # =========================================================================
    
    @staticmethod
    async def get_student_registration_status(
        session: AsyncSession,
        activity_id: int,
        student_id: int,
        activity: Activity | None = None,
        redis_client: Optional[redis.Redis] = None,
    ) -> StudentRegistrationStatusResponse:
        """
        Calculate a student's registration status for an activity.
        """
        # Fetch activity if not provided
        if not activity:
            activity = await session.get(Activity, activity_id)
            if not activity:
                raise NotFoundError(f"Activity with id {activity_id} not found")

        other_active_role = await find_other_active_role(
            session, activity_id, student_id, redis_client=redis_client
        )
        manually_cancelled_sibling = (
            False
            if other_active_role is not None
            else await has_manual_organizer_cancellation_in_siblings(
                session, activity_id, student_id
            )
        )
        blocked_by_sibling = other_active_role is not None or manually_cancelled_sibling
        
        if activity.entry_mode == ActivityEntryMode.WALK_IN:
            registration = await ActivityService._get_student_registration(session, activity_id, student_id)
            user_state = (
                UserRegistrationState.REGISTERED
                if registration and registration.status == RegistrationStatus.REGISTERED
                else UserRegistrationState.NOT_REGISTERED
            )
            if activity.status not in (ActivityStatus.PUBLISHED, ActivityStatus.ACTIVE, ActivityStatus.COMPLETED):
                activity_state = ActivityRegistrationState.NOT_AVAILABLE
            elif activity.end_date and ensure_timezone_aware(activity.end_date) <= datetime.now(timezone.utc):
                activity_state = ActivityRegistrationState.ACTIVITY_ENDED
            else:
                activity_state = ActivityRegistrationState.REGISTRATION_CLOSED
            return StudentRegistrationStatusResponse(
                user_state=user_state, activity_state=activity_state,
                actions=RegistrationStatusActions(
                    can_register=False, can_join_waitlist=False, can_withdraw=False, can_leave_waitlist=False,
                ),
                deadlines=RegistrationStatusDeadlines(withdrawal_deadline=None),
                other_active_role=other_active_role,
                cancelled_from_event=manually_cancelled_sibling,
            )

        if activity.registration_mode == "TEAM":
            from app.services.team_registration_service import TeamRegistrationService
            student = await session.get(Student, student_id)
            from app.models.user import User
            user = await session.get(User, student.user_id) if student else None
            if not user:
                raise NotFoundError("Student not found")
            team_status = await TeamRegistrationService(session, user).me(activity_id)
            team = team_status.team
            user_state = (UserRegistrationState.WAITLISTED if team and team.status == "WAITLISTED" else
                UserRegistrationState.REGISTERED if team else UserRegistrationState.NOT_REGISTERED)
            now = team_status.server_time
            state = (ActivityRegistrationState.NOT_AVAILABLE if activity.status not in (ActivityStatus.PUBLISHED, ActivityStatus.ACTIVE) else
                ActivityRegistrationState.REGISTRATION_NOT_STARTED if activity.registration_open and now < ensure_timezone_aware(activity.registration_open) else
                ActivityRegistrationState.REGISTRATION_CLOSED if team_status.membership_locked or (activity.registration_close and now >= ensure_timezone_aware(activity.registration_close)) else
                ActivityRegistrationState.REGISTRATION_OPEN)
            team_dump = team_status.model_dump(mode="json")
            if blocked_by_sibling:
                team_dump["can_create_team"] = False
            return StudentRegistrationStatusResponse(user_state=user_state, activity_state=state,
                actions=RegistrationStatusActions(can_register=False, can_join_waitlist=False, can_withdraw=False, can_leave_waitlist=False),
                deadlines=RegistrationStatusDeadlines(withdrawal_deadline=team_status.withdrawal_deadline),
                waitlist_position=team.queue_position if team else None,
                team_registration=team_dump,
                other_active_role=other_active_role,
                cancelled_from_event=manually_cancelled_sibling)

        now = datetime.now(timezone.utc)

        # =====================================================================
        # Step 1: Check if activity is available (PUBLISHED or ACTIVE)
        # =====================================================================
        if activity.status not in (ActivityStatus.PUBLISHED, ActivityStatus.ACTIVE):
            resp_unavail = ActivityService._build_status_response(
                user_state=UserRegistrationState.NOT_REGISTERED,
                activity_state=ActivityRegistrationState.NOT_AVAILABLE,
                activity=activity,
                now=now
            )
            resp_unavail.other_active_role = other_active_role
            resp_unavail.cancelled_from_event = manually_cancelled_sibling
            return resp_unavail
        
        # =====================================================================
        # Step 2: Fetch user's records (single queries)
        # =====================================================================
        existing_registration = await ActivityService._get_student_registration(
            session=session,
            activity_id=activity_id,
            student_id=student_id
        )
        
        # Only query waitlist if waitlist is enabled
        # Since has_waitlist is set at creation and never changes, we can skip
        # the query entirely if waitlist is disabled (no entries can exist).
        waitlist_entry = None
        if activity.has_waitlist:
            waitlist_entry = await ActivityService._get_student_waitlist_entry(
                session=session,
                activity_id=activity_id,
                student_id=student_id
            )
        
        # =====================================================================
        # Step 3: Determine user_state (USER-SPECIFIC - CHECK FIRST!)
        # =====================================================================
        user_state: UserRegistrationState
        waitlist_position: Optional[int] = None
        
        if existing_registration:
            if existing_registration.status == RegistrationStatus.WITHDRAWN:
                user_state = UserRegistrationState.PREVIOUSLY_WITHDRAWN
            elif existing_registration.status == RegistrationStatus.REGISTERED:
                user_state = UserRegistrationState.REGISTERED
            elif existing_registration.status == RegistrationStatus.PENDING_PRIORITY:
                user_state = UserRegistrationState.PENDING_PRIORITY
            elif existing_registration.status == RegistrationStatus.NOT_SELECTED:
                user_state = UserRegistrationState.NOT_SELECTED
            elif existing_registration.status == RegistrationStatus.PENDING_APPROVAL:
                user_state = UserRegistrationState.PENDING_APPROVAL
            elif existing_registration.status == RegistrationStatus.REJECTED:
                user_state = UserRegistrationState.REJECTED
            else:
                # CANCELLED registrations: treated as if never registered
                user_state = UserRegistrationState.NOT_REGISTERED
        elif waitlist_entry:
            # Only reached if has_waitlist = True (we skip query if disabled)
            if waitlist_entry.status == WaitlistStatus.WAITING:
                user_state = UserRegistrationState.WAITLISTED
                # Calculate position dynamically based on joined_at ordering
                from app.services.registration_service import RegistrationService
                waitlist_position = await RegistrationService._calculate_waitlist_position(
                    session, activity_id, student_id
                )
            elif waitlist_entry.status == WaitlistStatus.CANCELLED:
                user_state = UserRegistrationState.PREVIOUSLY_LEFT_WAITLIST
            else:
                # PROMOTED or EXPIRED: treated as if never waitlisted
                user_state = UserRegistrationState.NOT_REGISTERED
        else:
            user_state = UserRegistrationState.NOT_REGISTERED
        
        # =====================================================================
        # Step 4: Determine activity_state (ACTIVITY-LEVEL)
        # =====================================================================
        activity_ended = (
            activity.end_date is not None and 
            ensure_timezone_aware(activity.end_date) < now
        )
        registration_not_started = (
            activity.registration_open and 
            now < ensure_timezone_aware(activity.registration_open)
        )
        registration_closed = (
            activity.registration_close and 
            ensure_timezone_aware(activity.registration_close) < now
        )
        
        if activity_ended:
            activity_state = ActivityRegistrationState.ACTIVITY_ENDED
        elif registration_not_started:
            activity_state = ActivityRegistrationState.REGISTRATION_NOT_STARTED
        elif registration_closed:
            activity_state = ActivityRegistrationState.REGISTRATION_CLOSED
        elif activity.is_priority_activity:
            activity_state = ActivityRegistrationState.REGISTRATION_OPEN
        else:
            # Check capacity
            registered_count = await ActivityService._count_registrations(
                session=session,
                activity_id=activity_id
            )
            
            is_full = (
                activity.max_participants is not None and 
                registered_count >= activity.max_participants
            )
            
            if not is_full:
                if activity.requires_approval:
                    activity_state = ActivityRegistrationState.PENDING_APPROVAL
                else:
                    activity_state = ActivityRegistrationState.REGISTRATION_OPEN
            else:
                # Check waitlist availability
                has_waitlist_space = await ActivityService._has_waitlist_space(
                    session=session,
                    activity=activity
                )
                if has_waitlist_space:
                    activity_state = ActivityRegistrationState.CAPACITY_FULL
                else:
                    activity_state = ActivityRegistrationState.WAITLIST_FULL
        
        # =====================================================================
        # Step 5: Determine if student is priority (for priority activities)
        # =====================================================================
        is_student_priority = False
        if activity.priority_departments:
            # Import helper function
            from app.services.registration_service import is_student_priority as check_priority
            
            # Fetch student's department
            student = await session.get(Student, student_id)
            if student and student.department:
                is_student_priority = check_priority(
                    student.department,
                    activity.priority_departments
                )
        
        # =====================================================================
        # Step 6 & 7: Build response with calculated actions and deadlines
        # =====================================================================
        response = ActivityService._build_status_response(
            user_state=user_state,
            activity_state=activity_state,
            activity=activity,
            now=now,
            waitlist_position=waitlist_position,
            is_student_priority=is_student_priority
        )
        snapshot = existing_registration or waitlist_entry
        if snapshot and snapshot.ticket_number is not None:
            response.is_student_priority = snapshot.is_priority
            response.is_student_level_priority = snapshot.is_level_priority
        elif activity.priority_academic_levels:
            student = await session.get(Student, student_id)
            response.is_student_level_priority = bool(student and student.academic_level in activity.priority_academic_levels)
        response.other_active_role = other_active_role
        response.cancelled_from_event = manually_cancelled_sibling
        if blocked_by_sibling:
            response.actions.can_register = False
            response.actions.can_apply = False
            response.actions.can_join_waitlist = False
        return response

    # =========================================================================
    # Private Helper Methods
    # =========================================================================
    
    @staticmethod
    def _build_status_response(
        user_state: UserRegistrationState,
        activity_state: ActivityRegistrationState,
        activity: Activity,
        now: datetime,
        waitlist_position: Optional[int] = None,
        is_student_priority: bool = False
    ) -> StudentRegistrationStatusResponse:
        """
        Build a StudentRegistrationStatusResponse with calculated actions and deadlines.
        
        📚 DESIGN NOTE:
        This centralizes all action/deadline calculations:
        - can_register: NOT_REGISTERED + REGISTRATION_OPEN
        - can_join_waitlist: NOT_REGISTERED + CAPACITY_FULL (waitlist has space)
        - can_withdraw: REGISTERED + before withdrawal deadline
        - can_leave_waitlist: WAITLISTED + before withdrawal deadline
        
        Note: PREVIOUSLY_WITHDRAWN and PREVIOUSLY_LEFT_WAITLIST states automatically
        disable can_register and can_join_waitlist (they are not NOT_REGISTERED).
        """
        # Calculate withdrawal deadline
        withdrawal_deadline = ActivityService._calculate_withdrawal_deadline(activity)
        within_deadline = withdrawal_deadline is not None and now < withdrawal_deadline
        
        # Calculate all action booleans
        can_register = (
            user_state == UserRegistrationState.NOT_REGISTERED and
            activity_state == ActivityRegistrationState.REGISTRATION_OPEN
        )
        
        can_apply = (
            user_state == UserRegistrationState.NOT_REGISTERED and
            activity.requires_approval and
            activity_state in (
                ActivityRegistrationState.PENDING_APPROVAL,
                ActivityRegistrationState.CAPACITY_FULL
            )
        )

        can_view_application = user_state in (
            UserRegistrationState.PENDING_APPROVAL,
            UserRegistrationState.REJECTED,
            UserRegistrationState.REGISTERED
        ) and activity.requires_approval
        
        can_join_waitlist = (
            user_state == UserRegistrationState.NOT_REGISTERED and
            activity_state == ActivityRegistrationState.CAPACITY_FULL and
            not activity.requires_approval
        )
        
        can_withdraw = (
            user_state in (UserRegistrationState.REGISTERED, UserRegistrationState.PENDING_PRIORITY) and
            within_deadline
        )
        
        can_leave_waitlist = (
            user_state == UserRegistrationState.WAITLISTED and
            within_deadline
        )
        
        # Build actions object
        actions = RegistrationStatusActions(
            can_register=can_register,
            can_apply=can_apply,
            can_view_application=can_view_application,
            can_join_waitlist=can_join_waitlist,
            can_withdraw=can_withdraw,
            can_leave_waitlist=can_leave_waitlist
        )
        
        # Build deadlines object (only include deadline for registered/waitlisted users)
        show_deadline = user_state in (
            UserRegistrationState.PENDING_PRIORITY,
            UserRegistrationState.REGISTERED,
            UserRegistrationState.WAITLISTED
        )
        deadlines = RegistrationStatusDeadlines(
            withdrawal_deadline=withdrawal_deadline if show_deadline else None
        )
        
        is_priority_activity = activity.is_priority_activity
        scheduled_at = final_position_at(activity)

        return StudentRegistrationStatusResponse(
            user_state=user_state,
            activity_state=activity_state,
            waitlist_position=waitlist_position,
            actions=actions,
            deadlines=deadlines,
            is_pending=False,
            is_priority_activity=is_priority_activity,
            is_student_priority=is_student_priority,
            final_position_at=scheduled_at,
            allocation_finalized=activity.priority_finalized_at is not None,
            priority_finalized_at=activity.priority_finalized_at,
        )
    
    @staticmethod
    def _calculate_withdrawal_deadline(activity: Activity) -> Optional[datetime]:
        """
        Calculate the withdrawal deadline for an activity.
        
        Returns:
            The deadline datetime (start_date - WITHDRAWAL_LOCKDOWN_HOURS),
            or None if the activity doesn't have a start_date.
        """
        return withdrawal_deadline(activity.start_date)
    
    @staticmethod
    async def _has_waitlist_space(
        session: AsyncSession,
        activity: Activity
    ) -> bool:
        """
        Check if the activity's waitlist has space.
        
        Returns:
            True if waitlist is enabled and has space (or is unlimited),
            False otherwise.
        """
        if not activity.has_waitlist:
            return False
        
        waitlist_count = await ActivityService._count_waitlist(
            session=session,
            activity_id=activity.id  # type: ignore
        )
        
        # Unlimited waitlist or has space
        return activity.waitlist_max is None or waitlist_count < activity.waitlist_max
    
    @staticmethod
    async def _get_student_registration(
        session: AsyncSession,
        activity_id: int,
        student_id: int
    ) -> Optional[ActivityRegistration]:
        """
        Get a student's registration for an activity (any status).
        
        Returns the registration record regardless of status (REGISTERED, WITHDRAWN, CANCELLED).
        This allows us to check if a student previously withdrew.
        """
        stmt = select(ActivityRegistration).where(
            ActivityRegistration.activity_id == activity_id,
            ActivityRegistration.student_id == student_id
        )
        result = await session.exec(stmt)
        return result.first()
    
    @staticmethod
    async def _get_student_waitlist_entry(
        session: AsyncSession,
        activity_id: int,
        student_id: int
    ) -> Optional[RegistrationWaitlist]:
        """
        Get a student's waitlist entry for an activity.
        
        Returns the waitlist entry regardless of status.
        """
        stmt = select(RegistrationWaitlist).where(
            RegistrationWaitlist.activity_id == activity_id,
            RegistrationWaitlist.student_id == student_id
        )
        result = await session.exec(stmt)
        return result.first()
    
    @staticmethod
    async def _count_registrations(
        session: AsyncSession,
        activity_id: int
    ) -> int:
        """
        Count active registrations for an activity.
        
        Only counts REGISTERED status (not WITHDRAWN or CANCELLED).
        """
        stmt = select(func.count(literal_column('*'))).select_from(ActivityRegistration).where(
            ActivityRegistration.activity_id == activity_id,
            ActivityRegistration.status == RegistrationStatus.REGISTERED
        )
        result = await session.exec(stmt)
        count = result.one()
        return count or 0
    
    @staticmethod
    async def _count_waitlist(
        session: AsyncSession,
        activity_id: int
    ) -> int:
        """
        Count active waitlist entries for an activity.
        
        Only counts WAITING status (not PROMOTED, EXPIRED, or CANCELLED).
        """
        stmt = select(func.count(literal_column('*'))).select_from(RegistrationWaitlist).where(
            RegistrationWaitlist.activity_id == activity_id,
            RegistrationWaitlist.status == WaitlistStatus.WAITING
        )
        result = await session.exec(stmt)
        count = result.one()
        return count or 0


    @staticmethod
    def validate_walk_in_settings(activity: Activity) -> None:
        if activity.entry_mode != ActivityEntryMode.WALK_IN:
            return
        if (
            activity.registration_mode != "INDIVIDUAL"
            or activity.max_participants is not None
            or activity.has_waitlist or activity.waitlist_max is not None
            or activity.requires_approval or activity.questionnaire_schema or activity.reviewer_emails
            or activity.registration_open or activity.registration_close
            or activity.is_priority_activity or activity.member_invite_token
            or activity.required_platform_for_competition
        ):
            raise ValidationError("Walk-in activities cannot combine check-in with advance registration settings.")

    @staticmethod
    def validate_team_settings(activity, *, first_session_start=None, publishing=False, enabling=False):
        fields = (activity.team_size_min, activity.team_size_max, activity.max_teams,
                  activity.max_waitlisted_teams, activity.team_grace_seconds)
        if activity.registration_mode != "TEAM":
            if any(v is not None for v in fields):
                raise ValidationError("Individual activities cannot have team settings.")
            return
        if enabling and not settings.TEAM_REGISTRATION_ENABLED:
            raise ValidationError("Team creation/publication is disabled.", details={"code": "TEAM_REGISTRATION_DISABLED"})
        if not activity.team_size_min or not activity.team_size_max or not 1 <= activity.team_size_min <= activity.team_size_max or not activity.team_grace_seconds or activity.team_grace_seconds <= 0:
            raise ValidationError("Team activity requires valid min/max size and a configured positive grace duration.")
        if any(v is not None and v <= 0 for v in (activity.max_teams, activity.max_waitlisted_teams)):
            raise ValidationError("Team capacity limits must be positive or unlimited.")
        if activity.max_participants is not None or activity.waitlist_max is not None:
            raise ValidationError("Team mode uses team capacity limits; individual limits must be null.")
        if not activity.has_waitlist and activity.max_waitlisted_teams is not None:
            raise ValidationError("Enable the waitlist before setting its team limit.")
        if activity.requires_approval or activity.questionnaire_schema or activity.priority_departments or activity.priority_academic_levels or activity.member_invite_token:
            raise ValidationError("Team mode cannot combine approval, questionnaires, priority allocation or member invites.")
        opening, closing = ensure_timezone_aware(activity.registration_open), ensure_timezone_aware(activity.registration_close)
        if opening and closing and opening >= closing:
            raise ValidationError("Registration opening must be before closing.")
        if publishing:
            start = first_session_start or activity.start_date
            if not opening or not closing or not start or closing > withdrawal_deadline(start):
                raise ValidationError("Team publication requires registration_open < registration_close <= withdrawal deadline and a first session.")

    @staticmethod
    async def _prepare_cluster_schedule_edit(session: AsyncSession, activity: Activity) -> tuple[Activity, list[Activity]]:
        from app.services.team_registration_service import TeamRegistrationService

        await ensure_cluster_teams_current(session, activity.id)
        host, target, children = await lock_cluster_activity(
            session, activity.id, lock_all_children=True
        )
        for member in (host, *children):
            if member.registration_mode == "TEAM":
                service = TeamRegistrationService(session)
                service.activity = member
                service.now = ensure_timezone_aware(await service._time())
                from app.models.team_registration import ActivityTeam
                service.teams = list(
                    (
                        await session.exec(
                            select(ActivityTeam)
                            .where(ActivityTeam.activity_id == member.id)
                            .order_by(ActivityTeam.id)
                            .with_for_update()
                            .execution_options(populate_existing=True)
                        )
                    ).all()
                )
                await service.reconcile()
        return target, children

    @staticmethod
    async def _prepare_team_schedule_edit(session, activity):
        target, _ = await ActivityService._prepare_cluster_schedule_edit(session, activity)
        return target

    @staticmethod
    async def _team_counts(session, activity):
        if activity.registration_mode != "TEAM":
            return
        from app.models.team_registration import ActivityTeam
        counts = dict((await session.exec(select(ActivityTeam.status, func.count(ActivityTeam.id))
            .where(ActivityTeam.activity_id == activity.id).group_by(ActivityTeam.status))).all())
        members = (await session.exec(select(func.count(ActivityRegistration.id)).where(
            ActivityRegistration.activity_id == activity.id, ActivityRegistration.status == RegistrationStatus.REGISTERED))).one()
        for name, value in {"confirmed_team_count": counts.get("CONFIRMED", 0)+counts.get("GRACE", 0),
                            "waitlisted_team_count": counts.get("WAITLISTED", 0),
                            "registered_member_count": members, "capacity_unit": "TEAM"}.items():
            object.__setattr__(activity, name, value)

    @staticmethod
    async def sync_live_activity_cache_after_update(
        session: AsyncSession,
        redis_client: redis.Redis,
        activity: Activity,
    ) -> None:
        """Invalidate details/warmed keys and refresh `:config` in-place without wiping `:participants`."""
        assert activity.id is not None
        activity_id = activity.id
        await redis_client.delete(
            f"activity:{activity_id}:details",
            f"activity:{activity_id}:warmed",
        )
        await sync_cluster_redis_caches(session, redis_client, resolve_host_id(activity))
        config_key = f"activity:{activity_id}:config"
        if not await redis_client.exists(config_key):
            return

        entry_mode_val = (
            activity.entry_mode.value
            if hasattr(activity.entry_mode, "value")
            else str(activity.entry_mode)
        )
        if entry_mode_val == ActivityEntryMode.WALK_IN.value:
            await redis_client.hset(config_key, mapping={"entry_mode": entry_mode_val})
            return

        max_p = activity.max_participants if activity.max_participants is not None else -1
        wl_max = activity.waitlist_max if activity.waitlist_max is not None else -1
        reg_close = (
            ensure_timezone_aware(activity.registration_close).isoformat()
            if activity.registration_close
            else ""
        )
        reg_open = (
            ensure_timezone_aware(activity.registration_open).isoformat()
            if activity.registration_open
            else ""
        )
        req_platform = (
            activity.required_platform_for_competition.value
            if hasattr(activity.required_platform_for_competition, "value")
            else (activity.required_platform_for_competition or "")
        )
        await redis_client.hset(
            config_key,
            mapping={
                "org_id": activity.org_id,
                "entry_mode": entry_mode_val,
                "registration_mode": activity.registration_mode,
                "max_participants": max_p,
                "waitlist_max": wl_max,
                "has_waitlist": 1 if activity.has_waitlist else 0,
                "registration_close": reg_close,
                "registration_open": reg_open,
                "priority_departments": json.dumps(list(activity.priority_departments or [])),
                "priority_academic_levels": json.dumps(
                    [
                        lv.value if hasattr(lv, "value") else str(lv)
                        for lv in (activity.priority_academic_levels or [])
                    ]
                ),
                "required_platform_for_competition": req_platform,
            },
        )
        if req_platform:
            profiles_stmt = select(CompetitionProfile).where(
                CompetitionProfile.platform == req_platform
            )
            profiles_result = await session.exec(profiles_stmt)
            for profile in profiles_result.all():
                await redis_client.hset(
                    f"student:{profile.student_id}:platforms",
                    req_platform,
                    profile.handle,
                )

    @staticmethod
    def validate_v2_activity_invariants(
        activity: Activity,
        *,
        earliest_session_start: Optional[datetime] = None,
        validate_questionnaire: bool = True,
    ) -> None:
        """Enforce all V2 individual/walk-in activity invariants consistently across create/edit/validate."""
        if activity.registration_mode == "TEAM":
            raise ValidationError(
                "Team registration activities are not supported for V2 edits.",
                details={"code": "team_mode_unsupported"},
            )

        if validate_questionnaire:
            try:
                activity.questionnaire_schema = validate_questionnaire_schema(
                    activity.questionnaire_schema
                )
            except ValueError as exc:
                raise ValidationError(
                    str(exc),
                    details={"code": "invalid_questionnaire"},
                ) from None

        ActivityService.validate_walk_in_settings(activity)

        if not activity.has_waitlist and activity.waitlist_max is not None:
            raise ValidationError(
                "Enable waitlist before setting waitlist_max.",
                details={"code": "invalid_waitlist_config"},
            )

        opening = ensure_timezone_aware(activity.registration_open)
        closing = ensure_timezone_aware(activity.registration_close)
        if opening is not None and closing is not None and opening >= closing:
            raise ValidationError(
                "Registration opening must be before registration closing.",
                details={"code": "invalid_registration_window"},
            )

        has_questions = bool(
            isinstance(activity.questionnaire_schema, dict)
            and activity.questionnaire_schema.get("questions")
        )
        if has_questions and activity.is_priority_activity:
            raise ValidationError(
                "Priority allocation cannot be combined with a questionnaire.",
                details={"code": "priority_questionnaire_conflict"},
            )

        ActivityService.validate_priority_settings(
            activity,
            first_session_start=earliest_session_start,
        )

        effective_start = ensure_timezone_aware(earliest_session_start or activity.start_date)
        if closing is not None and effective_start is not None:
            latest_allowed_close = effective_start - timedelta(days=REGISTRATION_LOCKDOWN_DAYS)
            if closing > latest_allowed_close:
                raise ValidationError(
                    f"Registration must close at least {REGISTRATION_LOCKDOWN_DAYS} day(s) before the first session starts.",
                    details={"code": "registration_close_after_session"},
                )

    @staticmethod
    async def apply_activity_update_in_tx(
        session: AsyncSession,
        *,
        activity: Activity,
        request: ActivityUpdateRequest,
        now: Optional[datetime] = None,
        exclude_schedule_id: Optional[Any] = None,
    ) -> tuple[Activity, bool, bool, bool, bool]:
        """Apply a guarded V2 activity update within the caller's open transaction (no commit).

        Returns `(activity, is_live_status, reschedule_priority, cancel_priority, reschedule_block_consumption)`.
        """
        assert activity.id is not None
        now_utc = now or datetime.now(timezone.utc)

        if activity.registration_mode == "TEAM":
            raise ValidationError(
                "Team registration activities are not supported by PATCH /api/activities/{id}.",
                details={"code": "team_mode_unsupported"},
            )

        if activity.status in (
            ActivityStatus.COMPLETED,
            ActivityStatus.CANCELLED,
            ActivityStatus.ARCHIVED,
        ):
            raise ValidationError(
                f"Activities with status '{activity.status.value}' cannot be edited.",
                details={"code": "activity_not_editable"},
            )

        updates = request.model_dump(exclude_unset=True)
        is_live_status = activity.status in (ActivityStatus.PUBLISHED, ActivityStatus.ACTIVE)

        old_reg_close = ensure_timezone_aware(activity.registration_close)
        old_is_priority = activity.is_priority_activity
        if is_live_status:
            active_reg_count = int(
                (
                    await session.exec(
                        select(func.count(ActivityRegistration.id)).where(
                            ActivityRegistration.activity_id == activity.id,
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
            current_waitlist_count = int(
                (
                    await session.exec(
                        select(func.count(RegistrationWaitlist.id)).where(
                            RegistrationWaitlist.activity_id == activity.id,
                            RegistrationWaitlist.status == WaitlistStatus.WAITING,
                        )
                    )
                ).one()
            )

            reg_open_aware = ensure_timezone_aware(activity.registration_open)
            reg_has_opened = reg_open_aware is None or reg_open_aware <= now_utc

            if "type" in updates and updates["type"] != activity.type:
                raise ValidationError(
                    "Cannot change activity type after publishing.",
                    details={"code": "field_immutable_live", "field": "type"},
                )
            if "entry_mode" in updates and updates["entry_mode"] != activity.entry_mode:
                raise ValidationError(
                    "Cannot change entry_mode after publishing.",
                    details={"code": "field_immutable_live", "field": "entry_mode"},
                )

            def _norm_levels(vals: object) -> list[str]:
                if not vals:
                    return []
                return [v.value if hasattr(v, "value") else str(v) for v in vals]  # type: ignore[union-attr]

            guarded_checks: list[tuple[str, bool]] = []
            if "requires_approval" in updates:
                guarded_checks.append(
                    ("requires_approval", bool(updates["requires_approval"]) != bool(activity.requires_approval))
                )
            if "questionnaire_schema" in updates:
                new_qs = validate_questionnaire_schema(updates["questionnaire_schema"])
                try:
                    cur_qs: Any = validate_questionnaire_schema(activity.questionnaire_schema)
                except ValueError:
                    cur_qs = activity.questionnaire_schema
                guarded_checks.append(("questionnaire_schema", new_qs != cur_qs))
            if "priority_departments" in updates:
                new_pd = list(updates["priority_departments"] or [])
                cur_pd = list(activity.priority_departments or [])
                guarded_checks.append(("priority_departments", new_pd != cur_pd))
            if "priority_academic_levels" in updates:
                new_pl = _norm_levels(updates["priority_academic_levels"])
                cur_pl = _norm_levels(activity.priority_academic_levels)
                guarded_checks.append(("priority_academic_levels", new_pl != cur_pl))
            if "registration_open" in updates:
                new_ro = ensure_timezone_aware(updates["registration_open"])
                guarded_checks.append(("registration_open", new_ro != reg_open_aware))

            for field_name, changed in guarded_checks:
                if changed and (
                    active_reg_count > 0
                    or reg_has_opened
                    or activity.priority_finalized_at is not None
                ):
                    raise ValidationError(
                        f"Cannot modify '{field_name}' after registration has opened or registrations exist.",
                        details={"code": "field_immutable_live", "field": field_name},
                    )

            if (
                "required_platform_for_competition" in updates
                and updates["required_platform_for_competition"]
                != activity.required_platform_for_competition
                and active_reg_count > 0
            ):
                raise ValidationError(
                    "Cannot change required_platform_for_competition once registrations exist.",
                    details={
                        "code": "field_immutable_live",
                        "field": "required_platform_for_competition",
                    },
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
                new_wl_max = updates["waitlist_max"]
                if new_wl_max is not None and new_wl_max < current_waitlist_count:
                    raise ValidationError(
                        f"Cannot reduce waitlist_max ({new_wl_max}) below current waitlist count ({current_waitlist_count}).",
                        details={"code": "waitlist_below_current", "field": "waitlist_max"},
                    )

            if "registration_close" in updates:
                new_close = ensure_timezone_aware(updates["registration_close"])
                if new_close != old_reg_close:
                    if activity.is_priority_activity and activity.priority_finalized_at is not None:
                        raise ValidationError(
                            "Cannot change registration_close after priority allocation has finalized.",
                            details={"code": "priority_finalized", "field": "registration_close"},
                        )
                    if new_close is not None and new_close <= now_utc:
                        raise ValidationError(
                            "registration_close must be in the future for published/active activities.",
                            details={"code": "registration_close_in_past", "field": "registration_close"},
                        )

        eligible_sessions = await get_eligible_sessions(
            session, activity.id, include_cancelled=False
        )
        earliest_start = min((s.start_time for s in eligible_sessions), default=None)

        # Cluster-level validations for role_label and entry_mode changes
        host_id, cluster_members = await get_cluster_members(session, activity.id)
        is_in_cluster = len(cluster_members) > 1 or activity.parent_activity_id is not None
        if "role_label" in updates:
            new_role_label = updates["role_label"]
            if new_role_label is None and is_in_cluster:
                raise ValidationError(
                    "role_label cannot be cleared while this activity belongs to a multi-role cluster."
                )
            if new_role_label is not None and is_in_cluster:
                new_norm = new_role_label.strip().lower()
                for sibling in cluster_members:
                    if sibling.id != activity.id and sibling.role_label:
                        if sibling.role_label.strip().lower() == new_norm:
                            raise ConflictError(
                                f"Role label '{new_role_label}' is already used in this event.",
                                details={
                                    "error_code": "DUPLICATE_ROLE_LABEL",
                                    "code": "DUPLICATE_ROLE_LABEL",
                                },
                            )
        if "entry_mode" in updates and is_in_cluster:
            new_entry = updates["entry_mode"]
            new_entry_val = new_entry.value if hasattr(new_entry, "value") else str(new_entry)
            if new_entry_val == ActivityEntryMode.WALK_IN.value:
                for sibling in cluster_members:
                    if sibling.id != activity.id and sibling.entry_mode == ActivityEntryMode.WALK_IN:
                        raise ConflictError(
                            "This event already has a walk-in role.",
                            details={
                                "error_code": "WALK_IN_ROLE_ALREADY_EXISTS",
                                "code": "WALK_IN_ROLE_ALREADY_EXISTS",
                            },
                        )

        # Build normalized candidate values and validate ALL invariants BEFORE mutating
        # the live SQLAlchemy ORM instance so a failed PATCH never leaves dirty state.
        normalized_updates: dict[str, object] = {}
        for key, value in updates.items():
            if key == "priority_academic_levels":
                normalized_updates[key] = [
                    lv.value if hasattr(lv, "value") else lv for lv in (value or [])
                ]
            elif key in ("priority_departments", "reviewer_emails"):
                normalized_updates[key] = list(value or [])
            elif key == "questionnaire_schema":
                normalized_updates[key] = validate_questionnaire_schema(value)
            elif key == "entry_mode":
                normalized_updates[key] = value.value if hasattr(value, "value") else value
            else:
                normalized_updates[key] = value

        if (
            "has_waitlist" in normalized_updates
            and normalized_updates["has_waitlist"] is False
            and "waitlist_max" not in normalized_updates
        ):
            normalized_updates["waitlist_max"] = None

        from types import SimpleNamespace

        candidate_depts = normalized_updates.get(
            "priority_departments", list(activity.priority_departments or [])
        )
        candidate_levels = normalized_updates.get(
            "priority_academic_levels", list(activity.priority_academic_levels or [])
        )
        candidate = SimpleNamespace(
            entry_mode=normalized_updates.get("entry_mode", activity.entry_mode),
            registration_mode=activity.registration_mode,
            max_participants=normalized_updates.get("max_participants", activity.max_participants),
            has_waitlist=normalized_updates.get("has_waitlist", activity.has_waitlist),
            waitlist_max=normalized_updates.get("waitlist_max", activity.waitlist_max),
            requires_approval=normalized_updates.get("requires_approval", activity.requires_approval),
            questionnaire_schema=normalized_updates.get(
                "questionnaire_schema", dict(activity.questionnaire_schema or {})
            ),
            reviewer_emails=normalized_updates.get(
                "reviewer_emails", list(activity.reviewer_emails or [])
            ),
            registration_open=normalized_updates.get("registration_open", activity.registration_open),
            registration_close=normalized_updates.get(
                "registration_close", activity.registration_close
            ),
            start_date=activity.start_date,
            priority_departments=candidate_depts,
            priority_academic_levels=candidate_levels,
            is_priority_activity=bool(candidate_depts or candidate_levels),
            member_invite_token=activity.member_invite_token,
            required_platform_for_competition=normalized_updates.get(
                "required_platform_for_competition",
                activity.required_platform_for_competition,
            ),
        )

        ActivityService.validate_v2_activity_invariants(
            candidate,  # type: ignore[arg-type]
            earliest_session_start=earliest_start,
            validate_questionnaire=("questionnaire_schema" in updates),
        )

        for key, value in normalized_updates.items():
            setattr(activity, key, value)

        await ActivityService._sync_activity_dates(session, activity.id)
        activity.updated_at = now_utc
        session.add(activity)
        await session.flush()

        from app.services.scheduled_action_service import (
            reconcile_scheduled_actions_for_activity_tx,
        )
        await reconcile_scheduled_actions_for_activity_tx(
            session,
            activity.id,
            event_kind="activity_updated",
            exclude_schedule_id=exclude_schedule_id,
            now_utc=now_utc,
        )

        new_reg_close = ensure_timezone_aware(activity.registration_close)
        reg_close_changed = new_reg_close != old_reg_close
        priority_changed = activity.is_priority_activity != old_is_priority
        return activity, is_live_status, reg_close_changed, priority_changed, old_is_priority

    @staticmethod
    async def update_activity(
        session: AsyncSession,
        *,
        activity_id: int,
        request: ActivityUpdateRequest,
    ) -> tuple[Activity, bool, bool, bool, bool]:
        """Lock cluster root first, update, sync session dates, and commit an activity patch."""
        _host, activity, _children = await lock_cluster_activity(
            session, activity_id, lock_all_children=True
        )

        (
            activity,
            is_live_status,
            reg_close_changed,
            priority_changed,
            old_is_priority,
        ) = await ActivityService.apply_activity_update_in_tx(
            session,
            activity=activity,
            request=request,
        )
        await session.commit()
        await session.refresh(activity)
        return activity, is_live_status, reg_close_changed, priority_changed, old_is_priority
