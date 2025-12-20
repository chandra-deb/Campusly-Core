"""
Activity service - Business logic for activity creation and management.
Handles draft creation, sessions, stamp rules, and publishing.
"""
from datetime import datetime, date, timezone, timedelta
from typing import Optional
from uuid import uuid4
from sqlmodel import select, col, func
from sqlmodel.ext.asyncio.session import AsyncSession
from sqlalchemy.orm import selectinload
from sqlalchemy import literal_column

from app.models.organization import Organization
from app.models.activity import Activity
from app.models.activity_session import ActivitySession
from app.models.activity_registration import ActivityRegistration
from app.models.registration_waitlist import RegistrationWaitlist
from app.models.stamp_rule import StampRule
from app.utils.datetime_utils import ensure_timezone_aware
from app.models.enums import (
    ActivityStatus,
    SessionStatus,
    RegistrationStatus,
    WaitlistStatus,
    StudentRegistrationStatusForActivity
)
from app.schemas.activity import (
    ActivityCreateRequest,
    ActivitySessionCreateRequest,
    StampRuleCreateRequest,
    StudentRegistrationStatusResponse
)
from app.exceptions import ValidationError, NotFoundError
from app.services.scheduler_service import schedule_waitlist_expiration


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
            location=request.location,
            category=request.category,
            type=request.type,
            max_participants=request.max_participants,
            has_waitlist=request.has_waitlist,
            waitlist_max=request.waitlist_max,
            registration_open=request.registration_open,
            registration_close=request.registration_close,
            start_date=request.start_date,
            end_date=request.end_date,
            status=ActivityStatus.DRAFT,
            created_at=datetime.now(timezone.utc),
            updated_at=datetime.now(timezone.utc)
        )
        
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

        # Validate activity is still in DRAFT status
        # Only DRAFT activities can have sessions added
        if activity.status != ActivityStatus.DRAFT:
            raise ValidationError(
                f"Cannot add sessions to activity with status '{activity.status.value}'. "
                "Only DRAFT activities can be modified."
            )

        # Validate date is within activity range
        # Convert datetime to date for comparison
        start_date = activity.start_date.date()
        end_date = activity.end_date.date()
        
        if request.session_date < start_date or request.session_date > end_date:
            raise ValidationError(
                f"Session date must be between {start_date} and {end_date}"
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
        
        # Validate registration_close is at least 1 day before the earliest session date
        if activity.registration_close:
            # Get all existing sessions to find the earliest session date
            existing_sessions_stmt = select(ActivitySession).where(
                ActivitySession.activity_id == activity_id
            ).order_by(col(ActivitySession.session_date).asc())
            existing_sessions_result = await session.exec(existing_sessions_stmt)
            existing_sessions = existing_sessions_result.all()
            
            # Determine the earliest session date (including the new one being added)
            earliest_session_date = request.session_date
            
            if existing_sessions:
                earliest_existing_date = existing_sessions[0].session_date
                if earliest_existing_date < request.session_date:
                    earliest_session_date = earliest_existing_date
            
            # Validate registration_close date is at least 1 day before earliest session date
            registration_close = ensure_timezone_aware(activity.registration_close)
            registration_close_date = registration_close.date()
            one_day_before_earliest = earliest_session_date - timedelta(days=1)
            
            if registration_close_date > one_day_before_earliest:
                raise ValidationError(
                    f"Registration must close at least 1 day before the first session date. "
                    f"The earliest session is on {earliest_session_date}, "
                    f"so registration must close on or before {one_day_before_earliest}. "
                    f"Current registration_close is {registration_close_date}."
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
            start_time=request.start_time,
            end_time=request.end_time,
            status=SessionStatus.SCHEDULED,
            created_at=datetime.now(timezone.utc)
        )
        
        session.add(activity_session)
        await session.commit()
        await session.refresh(activity_session)
        
        return activity_session
    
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
    async def publish_activity(
        session: AsyncSession,
        activity_id: int,
        activity: Activity | None = None
    ) -> Activity:
        """
        Publish an activity, making it visible to students.
        Validates that activity has at least one session before publishing.
        
        Args:
            session: Database session
            activity_id: Activity ID
            activity: Optional pre-fetched activity object
            
        Returns:
            Updated Activity object
            
        Raises:
            NotFoundError: If activity doesn't exist
            ValidationError: If activity can't be published (no sessions, etc.)
        """
        # Fetch activity if not provided
        if not activity:
            activity = await session.get(Activity, activity_id)
            if not activity:
                raise NotFoundError(f"Activity with id {activity_id} not found")
        
        # Validate current status
        if activity.status != ActivityStatus.DRAFT:
            raise ValidationError(
                f"Only DRAFT activities can be published. Current status: {activity.status}"
            )
        
        # Validate has at least one session
        stmt = select(ActivitySession).where(
            ActivitySession.activity_id == activity_id
        )
        result = await session.exec(stmt)
        sessions = result.all()
        
        if not sessions:
            raise ValidationError(
                "Cannot publish activity without any sessions. Add at least one session first."
            )
        
        # Update status
        activity.status = ActivityStatus.PUBLISHED
        activity.published_at = datetime.now(timezone.utc)
        activity.updated_at = datetime.now(timezone.utc)
        
        session.add(activity)
        await session.commit()
        await session.refresh(activity)
        
        # Schedule waitlist expiration job
        # This job runs at registration_close to expire all WAITING entries
        assert activity.id is not None, "Activity must have an ID after commit"
        assert activity.registration_close is not None, "Activity must have registration_close"
        schedule_waitlist_expiration(
            activity_id=activity.id,
            registration_close=activity.registration_close
        )
        
        return activity
    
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
        # Use selectinload to eagerly load relationships in an async-friendly way
        stmt = (
            select(Activity)
            .where(Activity.id == activity_id)
            .options(
                selectinload(Activity.sessions),  # type: ignore[arg-type]
                selectinload(Activity.stamp_rules)  # type: ignore[arg-type]
            )
        )
        result = await session.exec(stmt)
        activity = result.first()
        
        if not activity:
            return None
            
        # Sort sessions and rules in memory since they are already loaded
        # (SQLAlchemy doesn't easily support ordering within selectinload without extra config)
        activity.sessions.sort(key=lambda s: s.session_number)
        activity.stamp_rules.sort(key=lambda r: r.display_order)
        
        return activity
    
    @staticmethod
    async def list_activities(
        session: AsyncSession,
        skip: int = 0,
        limit: int = 20,
        status: Optional[ActivityStatus] = None,
        org_id: Optional[int] = None
    ) -> list[Activity]:
        """
        List activities with pagination and filtering.
        
        Args:
            session: Database session
            skip: Number of records to skip
            limit: Max number of records to return
            status: Filter by activity status
            org_id: Filter by organization ID
            
        Returns:
            List of Activity objects
        """
        stmt = select(Activity)
        
        if status:
            stmt = stmt.where(Activity.status == status)
            
        if org_id:
            stmt = stmt.where(Activity.org_id == org_id)
            
        # Order by start date descending (newest first)
        stmt = stmt.order_by(col(Activity.start_date).desc())
        stmt = stmt.offset(skip).limit(limit)
        
        result = await session.exec(stmt)
        return list(result.all())
    
    # =========================================================================
    # Student Registration Status
    # =========================================================================
    
    @staticmethod
    async def get_student_registration_status(
        session: AsyncSession,
        activity_id: int,
        student_id: int,
        activity: Activity | None = None
    ) -> StudentRegistrationStatusResponse:
        """
        Calculate a student's registration status for an activity.
        
        📚 LEARNING NOTE - Decision Tree:
        This method implements a clear decision tree to determine what
        registration state a student is in. The order matters!
        
        1. Activity not PUBLISHED/ACTIVE → NOT_AVAILABLE
        2. Activity end_date passed → ACTIVITY_ENDED
        3. Registration closed → REGISTRATION_CLOSED
        4. Student previously withdrew → PREVIOUSLY_WITHDRAWN
        5. Student is registered → REGISTERED
        6. Student is on waitlist → WAITLISTED
        7. Seats available → NOT_REGISTERED
        8. Seats full + waitlist has space → CAPACITY_FULL
        9. Seats full + waitlist full → WAITLIST_FULL
        
        Args:
            session: Database session
            activity_id: Activity ID
            student_id: Student ID
            activity: Optional pre-fetched activity object (optimization)
            
        Returns:
            StudentRegistrationStatusResponse with status and UI metadata
            
        Raises:
            NotFoundError: If activity doesn't exist
        """
        # Fetch activity if not provided
        if not activity:
            activity = await session.get(Activity, activity_id)
            if not activity:
                raise NotFoundError(f"Activity with id {activity_id} not found")
        
        now = datetime.now(timezone.utc)
        
        # =====================================================================
        # Step 1: Check if activity is available (PUBLISHED or ACTIVE)
        # =====================================================================
        if activity.status not in (ActivityStatus.PUBLISHED, ActivityStatus.ACTIVE):
            return ActivityService._build_status_response(
                status=StudentRegistrationStatusForActivity.NOT_AVAILABLE
            )
        
        # =====================================================================
        # Step 2: Check if activity has ended
        # =====================================================================
        if ensure_timezone_aware(activity.end_date) < now:
            return ActivityService._build_status_response(
                status=StudentRegistrationStatusForActivity.ACTIVITY_ENDED
            )
        
        # =====================================================================
        # Step 3: Check if registration is closed
        # =====================================================================
        if activity.registration_close and ensure_timezone_aware(activity.registration_close) < now:
            return ActivityService._build_status_response(
                status=StudentRegistrationStatusForActivity.REGISTRATION_CLOSED
            )
        
        # =====================================================================
        # Step 4: Check student's existing registration (including WITHDRAWN)
        # =====================================================================
        existing_registration = await ActivityService._get_student_registration(
            session=session,
            activity_id=activity_id,
            student_id=student_id
        )
        
        if existing_registration:
            if existing_registration.status == RegistrationStatus.WITHDRAWN:
                # Student previously withdrew - cannot re-register (per business rule)
                return ActivityService._build_status_response(
                    status=StudentRegistrationStatusForActivity.PREVIOUSLY_WITHDRAWN
                )
            
            if existing_registration.status == RegistrationStatus.REGISTERED:
                return ActivityService._build_status_response(
                    status=StudentRegistrationStatusForActivity.REGISTERED
                )
            
            # CANCELLED registrations: treated as if never registered, continue checking
        
        # =====================================================================
        # Step 5: Check student's waitlist entry
        # =====================================================================
        waitlist_entry = await ActivityService._get_student_waitlist_entry(
            session=session,
            activity_id=activity_id,
            student_id=student_id
        )
        
        if waitlist_entry and waitlist_entry.status == WaitlistStatus.WAITING:
            return ActivityService._build_status_response(
                status=StudentRegistrationStatusForActivity.WAITLISTED,
                waitlist_position=waitlist_entry.position
            )
        
        # =====================================================================
        # Step 6: Check capacity - are seats available?
        # =====================================================================
        registered_count = await ActivityService._count_registrations(
            session=session,
            activity_id=activity_id
        )
        
        # Unlimited capacity or seats available
        if activity.max_participants is None or registered_count < activity.max_participants:
            return ActivityService._build_status_response(
                status=StudentRegistrationStatusForActivity.NOT_REGISTERED
            )
        
        # =====================================================================
        # Step 7: Seats full - check waitlist availability
        # =====================================================================
        # Activity is at capacity, check if waitlist is enabled and has space
        if not activity.has_waitlist:
            # No waitlist feature
            return ActivityService._build_status_response(
                status=StudentRegistrationStatusForActivity.WAITLIST_FULL
            )
        
        # Waitlist enabled - check if it has space
        waitlist_count = await ActivityService._count_waitlist(
            session=session,
            activity_id=activity_id
        )
        
        # Unlimited waitlist or has space
        if activity.waitlist_max is None or waitlist_count < activity.waitlist_max:
            return ActivityService._build_status_response(
                status=StudentRegistrationStatusForActivity.CAPACITY_FULL
            )
        
        # =====================================================================
        # Step 8: Both activity and waitlist are full
        # =====================================================================
        return ActivityService._build_status_response(
            status=StudentRegistrationStatusForActivity.WAITLIST_FULL
        )
    
    # =========================================================================
    # Private Helper Methods
    # =========================================================================
    
    @staticmethod
    def _build_status_response(
        status: StudentRegistrationStatusForActivity,
        waitlist_position: Optional[int] = None
    ) -> StudentRegistrationStatusResponse:
        """
        Build a StudentRegistrationStatusResponse.
        
        📚 LEARNING NOTE:
        We keep this helper even though it's simple now - it centralizes
        response creation and makes it easy to add fields later if needed.
        """
        return StudentRegistrationStatusResponse(
            status=status,
            waitlist_position=waitlist_position
        )
    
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
