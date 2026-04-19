"""
Activity service - Business logic for activity creation and management.
Handles draft creation, sessions, stamp rules, and publishing.
"""
import json
import redis.asyncio as redis
import uuid
from datetime import datetime, date, timezone, timedelta
from typing import Optional
from uuid import uuid4
from sqlmodel import select, col, func
from sqlmodel.ext.asyncio.session import AsyncSession
from sqlalchemy.orm import selectinload
from sqlalchemy import literal_column

from app.models.organization import Organization
from app.models.activity import Activity
from app.models.registration_track import RegistrationTrack
from app.models.activity_session import ActivitySession
from app.models.activity_registration import ActivityRegistration
from app.models.registration_waitlist import RegistrationWaitlist
from app.models.media_asset import MediaAsset
from app.models.stamp_rule import StampRule
from app.utils.datetime_utils import ensure_timezone_aware
from app.models.enums import (
    ActivityStatus,
    SessionStatus,
    RegistrationStatus,
    WaitlistStatus,
    UserRegistrationState,
    ActivityRegistrationState,
    MediaStatus,
)
from app.schemas.activity import (
    ActivityCreateRequest,
    ActivityUpdateRequest,
    ActivitySessionCreateRequest,
    ActivitySessionUpdateRequest,
    StampRuleCreateRequest,
    StampRuleUpdateRequest,
    StudentRegistrationStatusResponse,
    RegistrationStatusActions,
    RegistrationStatusDeadlines,
    ActivityResponse,
    StudentDiscoverActivitiesResponse,
    StudentDiscoverActivityItem,
    StudentDiscoverOrganizationInfo,
)
from app.core.constants import REGISTRATION_LOCKDOWN_DAYS, WITHDRAWAL_LOCKDOWN_HOURS
from app.exceptions import ValidationError, NotFoundError, ConflictError
from app.services.scheduler_service import (
    schedule_waitlist_expiration,
    schedule_priority_finalization,
)
from app.services.chat_service import ChatService


class ActivityService:
    """Service for managing activities."""

    @staticmethod
    async def list_student_discover_activities(
        session: AsyncSession,
        student_id: int,
        skip: int = 0,
        limit: int = 20,
        org_id: Optional[int] = None,
    ) -> StudentDiscoverActivitiesResponse:
        """
        Return the student discover feed with embedded organization info and
        the current student's registration status for each activity.
        """
        base_stmt = (
            select(Activity, Organization)
            .join(Organization, Activity.org_id == Organization.id)
            .where(
                Activity.status == ActivityStatus.PUBLISHED,
                Organization.is_active == True,
            )
        )

        if org_id is not None:
            base_stmt = base_stmt.where(Activity.org_id == org_id)

        total_stmt = (
            select(func.count())
            .select_from(Activity)
            .join(Organization, Activity.org_id == Organization.id)
            .where(
                Activity.status == ActivityStatus.PUBLISHED,
                Organization.is_active == True,
            )
        )
        if org_id is not None:
            total_stmt = total_stmt.where(Activity.org_id == org_id)

        activity_stmt = (
            base_stmt
            .order_by(col(Activity.start_date).desc())
            .offset(skip)
            .limit(limit)
        )

        total_result = await session.exec(total_stmt)
        total = total_result.one() or 0

        activity_result = await session.exec(activity_stmt)
        activity_rows = list(activity_result.all())

        if not activity_rows:
            return StudentDiscoverActivitiesResponse(
                items=[],
                skip=skip,
                limit=limit,
                total=total,
            )

        activities = [row[0] for row in activity_rows]
        organizations_by_id = {
            row[1].id: row[1]
            for row in activity_rows
            if row[1].id is not None
        }
        activity_ids = [activity.id for activity in activities if activity.id is not None]

        registrations_stmt = select(ActivityRegistration).where(
            ActivityRegistration.student_id == student_id,
            ActivityRegistration.activity_id.in_(activity_ids),
        )
        waitlist_stmt = select(RegistrationWaitlist).where(
            RegistrationWaitlist.student_id == student_id,
            RegistrationWaitlist.activity_id.in_(activity_ids),
        )
        participant_counts_stmt = (
            select(
                ActivityRegistration.activity_id,
                func.count(literal_column("*")),
            )
            .where(
                ActivityRegistration.activity_id.in_(activity_ids),
                ActivityRegistration.status == RegistrationStatus.REGISTERED,
            )
            .group_by(ActivityRegistration.activity_id)
        )

        registrations_result = await session.exec(registrations_stmt)
        waitlist_result = await session.exec(waitlist_stmt)
        participant_counts_result = await session.exec(participant_counts_stmt)

        registrations_by_activity = {
            registration.activity_id: registration
            for registration in registrations_result.all()
        }
        waitlist_by_activity = {
            entry.activity_id: entry
            for entry in waitlist_result.all()
        }
        participant_counts = {
            activity_id: count
            for activity_id, count in participant_counts_result.all()
        }

        waiting_activity_ids = [
            entry.activity_id
            for entry in waitlist_by_activity.values()
            if entry.activity_id is not None and entry.status == WaitlistStatus.WAITING
        ]
        waitlist_positions = await ActivityService._get_waitlist_positions_for_student_activities(
            session=session,
            student_id=student_id,
            activity_ids=waiting_activity_ids,
        )

        items: list[StudentDiscoverActivityItem] = []
        for activity in activities:
            assert activity.id is not None, "Persisted activity must have an ID"
            organization = organizations_by_id.get(activity.org_id)
            if organization is None or organization.id is None:
                continue

            status_response = await ActivityService._build_discover_registration_status(
                session=session,
                activity=activity,
                student_id=student_id,
                participant_count=participant_counts.get(activity.id, 0),
                registration=registrations_by_activity.get(activity.id),
                waitlist_entry=waitlist_by_activity.get(activity.id),
                waitlist_position=waitlist_positions.get(activity.id),
            )

            items.append(
                StudentDiscoverActivityItem(
                    **ActivityResponse.model_validate(activity).model_dump(),
                    current_participants=participant_counts.get(activity.id, 0),
                    organization=StudentDiscoverOrganizationInfo(
                        id=organization.id,
                        name=organization.name,
                        logo_url=organization.logo_url,
                    ),
                    my_registration_status=status_response,
                )
            )

        return StudentDiscoverActivitiesResponse(
            items=items,
            skip=skip,
            limit=limit,
            total=total,
        )

    @staticmethod
    def _build_effective_stamp_rule_request(
        stamp_rule: StampRule,
        request: StampRuleUpdateRequest,
    ) -> StampRuleCreateRequest:
        """Merge PATCH fields onto the current rule so update validation matches create rules."""
        return StampRuleCreateRequest(
            rule_type=request.rule_type if "rule_type" in request.model_fields_set else stamp_rule.rule_type,
            name=request.name if "name" in request.model_fields_set else stamp_rule.name,
            description=request.description if "description" in request.model_fields_set else stamp_rule.description,
            required_sessions=(
                request.required_sessions
                if "required_sessions" in request.model_fields_set
                else stamp_rule.required_sessions
            ),
            from_session_number=(
                request.from_session_number
                if "from_session_number" in request.model_fields_set
                else stamp_rule.from_session_number
            ),
            to_session_number=(
                request.to_session_number
                if "to_session_number" in request.model_fields_set
                else stamp_rule.to_session_number
            ),
            dependent_on_rule_id=stamp_rule.dependent_on_rule_id,
            stamp_image_asset_id=(
                request.stamp_image_asset_id
                if "stamp_image_asset_id" in request.model_fields_set
                else stamp_rule.stamp_image_asset_id
            ),
        )

    @staticmethod
    def _serialize_stamp_rule(rule: StampRule) -> dict:
        """Serialize a stamp rule with its derived image URL."""
        return {
            "id": rule.id,
            "activity_id": rule.activity_id,
            "rule_type": rule.rule_type.value,
            "name": rule.name,
            "description": rule.description,
            "required_sessions": rule.required_sessions,
            "from_session_number": rule.from_session_number,
            "to_session_number": rule.to_session_number,
            "dependent_on_rule_id": rule.dependent_on_rule_id,
            "stamp_image_asset_id": str(rule.stamp_image_asset_id) if rule.stamp_image_asset_id else None,
            "stamp_image_url": rule.stamp_image_asset.public_url if rule.stamp_image_asset else None,
            "display_order": rule.display_order,
            "created_at": rule.created_at.isoformat(),
        }

    @staticmethod
    async def _validate_stamp_image_asset(
        session: AsyncSession,
        *,
        activity: Activity,
        stamp_image_asset_id: uuid.UUID | None,
    ) -> MediaAsset | None:
        """Ensure a requested stamp image asset is compatible with the activity."""
        if stamp_image_asset_id is None:
            return None

        asset = await session.get(MediaAsset, stamp_image_asset_id)
        if not asset:
            raise NotFoundError("Stamp image asset not found")

        if asset.status != MediaStatus.READY:
            raise ValidationError("Stamp image asset must be READY before it can be attached")

        if not asset.content_type.startswith("image/"):
            raise ValidationError("Stamp image asset must be an image")

        if asset.activity_id is not None and asset.activity_id != activity.id:
            raise ValidationError(
                "Stamp image asset tied to another activity cannot be attached to this stamp rule"
            )

        if asset.activity_id == activity.id or asset.organization_id == activity.org_id:
            return asset

        raise ValidationError(
            "Stamp image asset must belong to the same organization or activity as the stamp rule"
        )

    @staticmethod
    async def _get_stamp_rule_with_image(
        session: AsyncSession,
        stamp_rule_id: int,
    ) -> StampRule:
        stmt = (
            select(StampRule)
            .where(StampRule.id == stamp_rule_id)
            .options(selectinload(StampRule.stamp_image_asset))
        )
        result = await session.exec(stmt)
        stamp_rule = result.first()
        if not stamp_rule:
            raise NotFoundError(f"Stamp rule with id {stamp_rule_id} not found")
        return stamp_rule
    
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
            max_participants=request.max_participants,
            has_waitlist=request.has_waitlist,
            waitlist_max=request.waitlist_max,
            registration_open=request.registration_open,
            registration_close=request.registration_close,
            start_date=request.start_date,
            end_date=request.end_date,
            priority_departments=request.priority_departments,
            status=ActivityStatus.DRAFT,
            created_at=datetime.now(timezone.utc),
            updated_at=datetime.now(timezone.utc)
        )
        
        session.add(activity)

        # Ensure every activity starts with one default track for compatibility.
        await session.flush()
        assert activity.id is not None, "Activity ID should not be None after flush"

        default_track = RegistrationTrack(
            activity_id=activity.id,
            name="General",
            description="Default registration track",
            display_order=1,
            is_active=True,
            requires_approval=False,
            max_participants=request.max_participants,
            has_waitlist=request.has_waitlist,
            waitlist_max=request.waitlist_max,
            questionnaire_schema={},
            created_at=datetime.now(timezone.utc),
            updated_at=datetime.now(timezone.utc),
        )
        session.add(default_track)

        await session.commit()
        await session.refresh(activity)

        # Ensure a deterministic activity chat group is provisioned at publish time.
        await ChatService.ensure_activity_group(
            session=session,
            activity_id=activity.id,
            actor_user_id=activity.created_by,
            display_name=activity.title,
        )
        
        return activity

    @staticmethod
    async def update_activity_profile(
        session: AsyncSession,
        activity_id: int,
        request: ActivityUpdateRequest,
        activity: Activity | None = None,
    ) -> Activity:
        """Update editable profile fields for an existing activity (DRAFT only)."""
        if not activity:
            activity = await session.get(Activity, activity_id)
            if not activity:
                raise NotFoundError(f"Activity with id {activity_id} not found")

        if activity.status != ActivityStatus.DRAFT:
            raise ConflictError(
                f"Cannot modify activity with status '{activity.status.value}'. "
                "Activity profile is editable only in DRAFT."
            )

        updated_fields = request.model_fields_set
        if not updated_fields:
            return activity

        if "title" in updated_fields:
            if request.title is None:
                raise ValidationError("title cannot be null")
            activity.title = request.title

        if "description" in updated_fields:
            activity.description = request.description

        if "category" in updated_fields:
            activity.category = request.category

        if "type" in updated_fields:
            if request.type is None:
                raise ValidationError("type cannot be null")
            activity.type = request.type

        if "max_participants" in updated_fields:
            activity.max_participants = request.max_participants

        if "has_waitlist" in updated_fields:
            if request.has_waitlist is None:
                raise ValidationError("has_waitlist cannot be null")
            activity.has_waitlist = request.has_waitlist

        if "waitlist_max" in updated_fields:
            activity.waitlist_max = request.waitlist_max

        if "priority_departments" in updated_fields:
            activity.priority_departments = request.priority_departments or []

        # Keep waitlist state consistent: if waitlist is disabled, max is always NULL.
        if not activity.has_waitlist:
            activity.waitlist_max = None

        activity.updated_at = datetime.now(timezone.utc)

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
        if activity.registration_close:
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
            title=request.title,
            session_date=request.session_date,
            location=request.location,
            start_time=request.start_time,
            end_time=request.end_time,
            status=SessionStatus.SCHEDULED,
            created_at=datetime.now(timezone.utc)
        )
        
        session.add(activity_session)
        await session.flush()  # Flush so the new session is included in the aggregation
        await ActivityService._sync_activity_dates(session, activity_id)
        await session.commit()
        await session.refresh(activity_session)
        
        return activity_session
    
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
        if activity.registration_close:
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
        activity_session.title = request.title
        activity_session.session_date = request.session_date
        activity_session.location = request.location
        activity_session.start_time = request.start_time
        activity_session.end_time = request.end_time
        
        session.add(activity_session)
        await session.flush()  # Flush so the updated session is included in the aggregation
        await ActivityService._sync_activity_dates(session, activity_id)
        await session.commit()
        await session.refresh(activity_session)
        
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
        
        # Delete session
        await session.delete(activity_session)
        await session.flush()  # Flush so the deleted session is removed from the aggregation
        await ActivityService._sync_activity_dates(session, activity_id)
        await session.commit()
        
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
        
        # Ensure activity has sessions before defining stamp rules.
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

        stamp_image_asset = await ActivityService._validate_stamp_image_asset(
            session=session,
            activity=activity,
            stamp_image_asset_id=request.stamp_image_asset_id,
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
            stamp_image_asset_id=stamp_image_asset.id if stamp_image_asset else None,
            display_order=next_display_order,
            created_at=datetime.now(timezone.utc)
        )
        stamp_rule.stamp_image_asset = stamp_image_asset

        session.add(stamp_rule)
        await session.commit()
        return await ActivityService._get_stamp_rule_with_image(session, stamp_rule.id)

    @staticmethod
    async def update_stamp_rule(
        session: AsyncSession,
        activity_id: int,
        stamp_rule_id: int,
        request: StampRuleUpdateRequest,
        activity: Activity | None = None,
    ) -> StampRule:
        """Update editable stamp rule fields while the activity remains in DRAFT."""
        if not activity:
            activity = await session.get(Activity, activity_id)
            if not activity:
                raise NotFoundError(f"Activity with id {activity_id} not found")

        if activity.status != ActivityStatus.DRAFT:
            raise ValidationError(
                f"Cannot update stamp rules for activity with status '{activity.status.value}'. "
                "Only DRAFT activities can be modified."
            )

        stamp_rule = await session.get(StampRule, stamp_rule_id)
        if not stamp_rule or stamp_rule.activity_id != activity_id:
            raise NotFoundError(f"Stamp rule with id {stamp_rule_id} not found for activity {activity_id}")

        effective_request = ActivityService._build_effective_stamp_rule_request(stamp_rule, request)

        if effective_request.name != stamp_rule.name:
            duplicate_name_stmt = select(StampRule).where(
                StampRule.activity_id == activity_id,
                StampRule.name == effective_request.name,
                StampRule.id != stamp_rule_id,
            )
            duplicate_name_result = await session.exec(duplicate_name_stmt)
            if duplicate_name_result.first():
                raise ValidationError(
                    f"A stamp rule with name '{effective_request.name}' already exists for this activity. "
                    "Each stamp rule must have a unique name."
                )

        await ActivityService._validate_stamp_rule_by_type(
            session=session,
            activity_id=activity_id,
            request=effective_request,
            exclude_rule_id=stamp_rule_id,
        )

        if "rule_type" in request.model_fields_set:
            stamp_rule.rule_type = effective_request.rule_type

        if "name" in request.model_fields_set:
            stamp_rule.name = effective_request.name

        if "description" in request.model_fields_set:
            stamp_rule.description = request.description

        if "required_sessions" in request.model_fields_set or "rule_type" in request.model_fields_set:
            stamp_rule.required_sessions = effective_request.required_sessions

        if "from_session_number" in request.model_fields_set or "rule_type" in request.model_fields_set:
            stamp_rule.from_session_number = effective_request.from_session_number

        if "to_session_number" in request.model_fields_set or "rule_type" in request.model_fields_set:
            stamp_rule.to_session_number = effective_request.to_session_number

        if "stamp_image_asset_id" in request.model_fields_set:
            stamp_rule.stamp_image_asset_id = request.stamp_image_asset_id
            stamp_rule.stamp_image_asset = await ActivityService._validate_stamp_image_asset(
                session=session,
                activity=activity,
                stamp_image_asset_id=stamp_rule.stamp_image_asset_id,
            )

        session.add(stamp_rule)
        await session.commit()
        return await ActivityService._get_stamp_rule_with_image(session, stamp_rule.id)
    
    @staticmethod
    async def _validate_stamp_rule_by_type(
        session: AsyncSession,
        activity_id: int,
        request: StampRuleCreateRequest,
        exclude_rule_id: int | None = None,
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
            # PER_SESSION: one stamp per attended session.
            # Keep this unique for now to avoid ambiguous issuance semantics.
            per_session_stmt = select(StampRule).where(
                StampRule.activity_id == activity_id,
                StampRule.rule_type == StampRuleType.PER_SESSION
            )
            if exclude_rule_id is not None:
                per_session_stmt = per_session_stmt.where(StampRule.id != exclude_rule_id)
            per_session_result = await session.exec(per_session_stmt)
            if per_session_result.first():
                raise ValidationError(
                    "Only one PER_SESSION rule is allowed per activity."
                )
        
        elif request.rule_type == StampRuleType.MANUAL:
            # TODO(DB+Domain): Re-enable MANUAL rule after issuance and audit design is finalized.
            raise ValidationError(
                "MANUAL stamp rules are temporarily disabled. "
                "TODO: finalize manual issuance flow and audit constraints before enabling."
            )
    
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
        based on its sessions. Assumes recent session changes have been flushed.
        """
        activity = await session.get(Activity, activity_id)
        if not activity:
            return

        stmt = select(
            func.min(ActivitySession.start_time),
            func.max(ActivitySession.end_time)
        ).where(ActivitySession.activity_id == activity_id)
        
        result = await session.exec(stmt)
        min_start, max_end = result.first()
        
        activity.start_date = min_start
        activity.end_date = max_end
        session.add(activity)

    @staticmethod
    async def publish_activity(
        session: AsyncSession,
        redis_client: redis.Redis,
        activity_id: int,
        activity: Activity | None = None
    ) -> Activity:
        """
        Publish an activity, making it visible to students.
        Validates that activity has at least one session before publishing.
        
        Args:
            session: Database session
            redis_client: Redis client for cache warming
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

        # Validate at least one active track exists before publishing.
        track_stmt = select(RegistrationTrack).where(
            RegistrationTrack.activity_id == activity_id,
            RegistrationTrack.is_active.is_(True)
        )
        track_result = await session.exec(track_stmt)
        if not track_result.first():
            raise ValidationError(
                "Cannot publish activity without at least one active registration track."
            )
        
        # Update status
        activity.status = ActivityStatus.PUBLISHED
        activity.published_at = datetime.now(timezone.utc)
        activity.updated_at = datetime.now(timezone.utc)
        
        session.add(activity)
        await session.commit()
        await session.refresh(activity)
        
        # Schedule waitlist expiration job
        # This job runs 1 hour before start to expire all WAITING entries
        assert activity.id is not None, "Activity must have an ID after commit"
        schedule_waitlist_expiration(
            activity_id=activity.id,
            activity_start=activity.start_date
        )
        
        # Schedule priority finalization job if activity has priority departments
        # This job runs at registration_close to reorder registrations by priority
        if activity.priority_departments and activity.registration_close:
            schedule_priority_finalization(
                activity_id=activity.id,
                registration_close=activity.registration_close
            )

        # =========================================================
        # REDIS SYNC: Warm up the cache for high-concurrency (Phase 2)
        # =========================================================
        await ActivityService.warm_activity_cache(
            session=session,
            redis_client=redis_client,
            activity_id=activity.id
        )
        
        return activity
    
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
                selectinload(Activity.sessions),
                selectinload(Activity.stamp_rules).selectinload(StampRule.stamp_image_asset)
            )
        )
        result = await session.exec(stmt)
        activity = result.first()
        
        if not activity:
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

        await redis_client.hset(config_key, mapping={
            "max_participants": max_p,
            "waitlist_max": wl_max,
            "has_waitlist": 1 if activity.has_waitlist else 0,
            "registration_close": reg_close,
            "registration_open": reg_open,
            "priority_departments": json.dumps(activity.priority_departments)
        })

        # 3. Populate Activity Details (JSON for get_activity_for_student)
        details_key = f"activity:{activity_id}:details"
        
        # Serialize sessions
        sessions_data = []
        for s in activity.sessions:
            sessions_data.append({
                "id": s.id,
                "activity_id": s.activity_id,
                "session_number": s.session_number,
                "title": s.title,
                "session_date": s.session_date.isoformat(),
                "start_time": s.start_time.isoformat(),
                "end_time": s.end_time.isoformat(),
                "status": s.status.value,
                "location": s.location,
                "created_at": s.created_at.isoformat()
            })
            
        # Serialize stamp rules
        rules_data = [ActivityService._serialize_stamp_rule(r) for r in activity.stamp_rules]

        has_tracks = await ActivityService.has_custom_tracks(session, activity_id)

        details = {
            "id": activity.id,
            "org_id": activity.org_id,
            "created_by": activity.created_by,
            "title": activity.title,
            "description": activity.description,
            "category": activity.category,
            "type": activity.type.value,
            "max_participants": activity.max_participants,
            "has_waitlist": activity.has_waitlist,
            "waitlist_max": activity.waitlist_max,
            "registration_open": activity.registration_open.isoformat() if activity.registration_open else None,
            "registration_close": activity.registration_close.isoformat() if activity.registration_close else None,
            "start_date": activity.start_date.isoformat() if activity.start_date else None,
            "end_date": activity.end_date.isoformat() if activity.end_date else None,
            "status": activity.status.value,
            "created_at": activity.created_at.isoformat(),
            "updated_at": activity.updated_at.isoformat(),
            "published_at": activity.published_at.isoformat() if activity.published_at else None,
            "priority_departments": activity.priority_departments,
            "has_tracks": has_tracks,
            "sessions": sessions_data,
            "stamp_rules": rules_data
        }
        await redis_client.set(details_key, json.dumps(details))

        # 4. Populate Participants Hash, Count & Ticket Seq
        participants_key = f"activity:{activity_id}:participants"
        count_key = f"activity:{activity_id}:count"
        ticket_seq_key = f"activity:{activity_id}:ticket_seq"

        # Count of people currently in the system (Registered + Waiting)
        # This MUST include both to correctly enforce total capacity (Max + Waitlist)
        total_in_system = len(registered_ids) + len(waiting_ids)
        await redis_client.set(count_key, total_in_system)
        
        # Ticket sequence is the total number of registration attempts
        # We use this to ensure unique, increasing ticket numbers
        await redis_client.set(ticket_seq_key, total_in_system)

        # Clear existing participants hash if any
        await redis_client.delete(participants_key)
        
        # Populate participants hash with existing data
        # Note: We assign ticket 0 for pre-warmed users as they are already in DB
        p_mapping = {}
        for sid in registered_ids:
            p_mapping[str(sid)] = json.dumps({
                "status": "REGISTERED", 
                "ticket": 0, 
                "ts": int(datetime.now(timezone.utc).timestamp())
            })
        
        for sid in waiting_ids:
            p_mapping[str(sid)] = json.dumps({
                "status": "WAITLIST", 
                "ticket": 0, 
                "ts": int(datetime.now(timezone.utc).timestamp())
            })
            
        if p_mapping:
            await redis_client.hset(participants_key, mapping=p_mapping)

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
        
        keys = [
            config_key,
            details_key,
            participants_key,
            count_key,
            ticket_seq_key,
            warmed_key,
        ]
        for k in keys:
            await redis_client.expire(k, ttl)

    @staticmethod
    async def get_activity_with_details(
        session: AsyncSession,
        activity_id: int,
        require_active_organization: bool = False,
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
                selectinload(Activity.stamp_rules).selectinload(StampRule.stamp_image_asset)  # type: ignore[arg-type]
            )
        )

        if require_active_organization:
            stmt = (
                stmt.join(Organization, Activity.org_id == Organization.id)
                .where(Organization.is_active == True)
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
        org_id: Optional[int] = None,
        require_active_organization: bool = False,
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

        if require_active_organization:
            stmt = (
                stmt.join(Organization, Activity.org_id == Organization.id)
                .where(Organization.is_active == True)
            )
        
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
        
        📚 KEY FIX - New Decision Tree:
        The old implementation checked activity dates BEFORE user state,
        causing registered users to see "REGISTRATION_CLOSED" instead of
        their actual registration status.
        
        NEW PRIORITY ORDER:
        1. Check if activity is available (PUBLISHED/ACTIVE)
        2. Fetch user's registration/waitlist records (do this ONCE)
        3. Determine user_state (user-specific) ← CHECK FIRST!
        4. Determine activity_state (activity-level)
        5. Calculate actions (can_withdraw, can_leave_waitlist, etc.)
        6. Build response
        
        Args:
            session: Database session
            activity_id: Activity ID
            student_id: Student ID
            activity: Optional pre-fetched activity object (optimization)
            
        Returns:
            StudentRegistrationStatusResponse with user_state, activity_state,
            actions, and deadlines
            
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
                user_state=UserRegistrationState.NOT_REGISTERED,
                activity_state=ActivityRegistrationState.NOT_AVAILABLE,
                activity=activity,
                now=now
            )
        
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
            elif existing_registration.status == RegistrationStatus.PENDING_APPROVAL:
                user_state = UserRegistrationState.PENDING_APPROVAL
            elif existing_registration.status == RegistrationStatus.REGISTERED:
                user_state = UserRegistrationState.REGISTERED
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
            from app.models.student import Student
            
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
        status_response = ActivityService._build_status_response(
            user_state=user_state,
            activity_state=activity_state,
            activity=activity,
            now=now,
            waitlist_position=waitlist_position,
            is_student_priority=is_student_priority
        )
        if existing_registration is not None:
            status_response.registration_id = existing_registration.id
            status_response.track_id = existing_registration.track_id
        elif waitlist_entry is not None:
            status_response.track_id = waitlist_entry.track_id
        return status_response
    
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
        
        # Calculate all four action booleans
        can_register = (
            user_state == UserRegistrationState.NOT_REGISTERED and
            activity_state == ActivityRegistrationState.REGISTRATION_OPEN
        )
        
        can_join_waitlist = (
            user_state == UserRegistrationState.NOT_REGISTERED and
            activity_state == ActivityRegistrationState.CAPACITY_FULL
        )
        
        can_withdraw = (
            user_state == UserRegistrationState.REGISTERED and
            within_deadline
        )
        
        can_leave_waitlist = (
            user_state == UserRegistrationState.WAITLISTED and
            within_deadline
        )
        
        # Build actions object
        actions = RegistrationStatusActions(
            can_register=can_register,
            can_join_waitlist=can_join_waitlist,
            can_withdraw=can_withdraw,
            can_leave_waitlist=can_leave_waitlist
        )
        
        # Build deadlines object (only include deadline for registered/waitlisted users)
        show_deadline = user_state in (
            UserRegistrationState.REGISTERED,
            UserRegistrationState.WAITLISTED
        )
        deadlines = RegistrationStatusDeadlines(
            withdrawal_deadline=withdrawal_deadline if show_deadline else None
        )
        
        # Priority activity fields
        is_priority_activity = len(activity.priority_departments) > 0
        # For priority activities, final position is determined at registration_close
        final_position_at = (
            ensure_timezone_aware(activity.registration_close) 
            if is_priority_activity and activity.registration_close 
            else None
        )
        
        return StudentRegistrationStatusResponse(
            user_state=user_state,
            activity_state=activity_state,
            waitlist_position=waitlist_position,
            registration_id=None,
            track_id=None,
            actions=actions,
            deadlines=deadlines,
            is_pending=False,
            is_priority_activity=is_priority_activity,
            is_student_priority=is_student_priority,
            final_position_at=final_position_at
        )

    @staticmethod
    async def _build_discover_registration_status(
        session: AsyncSession,
        activity: Activity,
        student_id: int,
        participant_count: int,
        registration: Optional[ActivityRegistration],
        waitlist_entry: Optional[RegistrationWaitlist],
        waitlist_position: Optional[int],
    ) -> Optional[StudentRegistrationStatusResponse]:
        """Build discover-list status payload from batched records."""
        if registration is None and waitlist_entry is None:
            return None

        user_state: UserRegistrationState
        registration_id: Optional[int] = None
        track_id: Optional[int] = None
        resolved_waitlist_position: Optional[int] = None

        if registration is not None:
            registration_id = registration.id
            track_id = registration.track_id
            if registration.status == RegistrationStatus.WITHDRAWN:
                user_state = UserRegistrationState.PREVIOUSLY_WITHDRAWN
            elif registration.status == RegistrationStatus.PENDING_APPROVAL:
                user_state = UserRegistrationState.PENDING_APPROVAL
            elif registration.status == RegistrationStatus.REGISTERED:
                user_state = UserRegistrationState.REGISTERED
            elif registration.status == RegistrationStatus.REJECTED:
                user_state = UserRegistrationState.REJECTED
            else:
                user_state = UserRegistrationState.NOT_REGISTERED
        else:
            assert waitlist_entry is not None
            track_id = waitlist_entry.track_id
            if waitlist_entry.status == WaitlistStatus.WAITING:
                user_state = UserRegistrationState.WAITLISTED
                resolved_waitlist_position = waitlist_position
            elif waitlist_entry.status == WaitlistStatus.CANCELLED:
                user_state = UserRegistrationState.PREVIOUSLY_LEFT_WAITLIST
            else:
                user_state = UserRegistrationState.NOT_REGISTERED

        now = datetime.now(timezone.utc)
        activity_state = await ActivityService._determine_activity_state_for_discover(
            session=session,
            activity=activity,
            participant_count=participant_count,
            now=now,
        )

        is_student_priority = False
        if activity.priority_departments:
            from app.services.registration_service import is_student_priority as check_priority
            from app.models.student import Student

            student = await session.get(Student, student_id)
            if student and student.department:
                is_student_priority = check_priority(
                    student.department,
                    activity.priority_departments,
                )

        status_response = ActivityService._build_status_response(
            user_state=user_state,
            activity_state=activity_state,
            activity=activity,
            now=now,
            waitlist_position=resolved_waitlist_position,
            is_student_priority=is_student_priority,
        )
        status_response.registration_id = registration_id
        status_response.track_id = track_id
        return status_response

    @staticmethod
    async def _determine_activity_state_for_discover(
        session: AsyncSession,
        activity: Activity,
        participant_count: int,
        now: datetime,
    ) -> ActivityRegistrationState:
        """Determine activity registration state using batched participant counts."""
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
            return ActivityRegistrationState.ACTIVITY_ENDED
        if registration_not_started:
            return ActivityRegistrationState.REGISTRATION_NOT_STARTED
        if registration_closed:
            return ActivityRegistrationState.REGISTRATION_CLOSED

        is_full = (
            activity.max_participants is not None and
            participant_count >= activity.max_participants
        )
        if not is_full:
            return ActivityRegistrationState.REGISTRATION_OPEN

        has_waitlist_space = await ActivityService._has_waitlist_space(
            session=session,
            activity=activity,
        )
        if has_waitlist_space:
            return ActivityRegistrationState.CAPACITY_FULL
        return ActivityRegistrationState.WAITLIST_FULL

    @staticmethod
    async def _get_waitlist_positions_for_student_activities(
        session: AsyncSession,
        student_id: int,
        activity_ids: list[int],
    ) -> dict[int, int]:
        """Return waitlist positions for WAITING entries keyed by activity_id."""
        if not activity_ids:
            return {}

        positions: dict[int, int] = {}
        for activity_id in activity_ids:
            stmt = select(func.count(literal_column("*"))).select_from(RegistrationWaitlist).where(
                RegistrationWaitlist.activity_id == activity_id,
                RegistrationWaitlist.status == WaitlistStatus.WAITING,
                RegistrationWaitlist.joined_at <= select(RegistrationWaitlist.joined_at)
                .where(
                    RegistrationWaitlist.activity_id == activity_id,
                    RegistrationWaitlist.student_id == student_id,
                )
                .scalar_subquery(),
            )
            result = await session.exec(stmt)
            positions[activity_id] = result.one() or 0
        return positions
    
    @staticmethod
    def _calculate_withdrawal_deadline(activity: Activity) -> Optional[datetime]:
        """
        Calculate the withdrawal deadline for an activity.
        
        Returns:
            The deadline datetime (start_date - WITHDRAWAL_LOCKDOWN_HOURS),
            or None if the activity doesn't have a start_date.
        """
        if activity.start_date is None:
            return None
        
        start_date = ensure_timezone_aware(activity.start_date)
        return start_date - timedelta(hours=WITHDRAWAL_LOCKDOWN_HOURS)
    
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
    async def has_custom_tracks(
        session: AsyncSession,
        activity_id: int,
    ) -> bool:
        """
        Return whether this activity has active custom tracks beyond the default General track.

        Transition rule:
        - default "General" track is ignored
        - any other active track means frontend should use track-driven flow
        """
        stmt = select(func.count(RegistrationTrack.id)).where(
            RegistrationTrack.activity_id == activity_id,
            RegistrationTrack.is_active.is_(True),
            func.lower(RegistrationTrack.name) != "general",
        )
        result = await session.exec(stmt)
        custom_track_count = result.one() or 0
        return custom_track_count > 0
    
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
