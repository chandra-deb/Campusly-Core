"""
Activity schemas for request validation and responses.
Used by presidents to create and manage activities.
"""
from datetime import datetime, date, timezone
from typing import Optional
from pydantic import BaseModel, Field, field_validator, model_validator, computed_field
from app.models.enums import (
    ActivityEntryMode,
    ActivityStatus,
    ActivityType,
    StampRuleType,
    UserRegistrationState,
    ActivityRegistrationState,
    Department,
    PlatformType,
    AcademicLevel,
    RegistrationMode,
)


# ==================== Request Schemas ====================

class ActivityCreateRequest(BaseModel):
    """Create a new activity in DRAFT status."""
    
    org_id: int = Field(..., description="Organization ID creating this activity")
    title: str = Field(..., min_length=3, max_length=255, description="Activity title")
    description: Optional[str] = Field(None, description="Activity description")
    category: Optional[str] = Field(None, max_length=100, description="Category (e.g., Technology, Business)")
    type: ActivityType = Field(..., description="Activity type")
    
    entry_mode: ActivityEntryMode = ActivityEntryMode.REGISTERED
    registration_mode: RegistrationMode = RegistrationMode.INDIVIDUAL
    team_size_min: Optional[int] = Field(None, gt=0)
    team_size_max: Optional[int] = Field(None, gt=0)
    max_teams: Optional[int] = Field(None, gt=0)
    max_waitlisted_teams: Optional[int] = Field(None, gt=0)

    # Capacity
    max_participants: Optional[int] = Field(None, gt=0, description="Max participants (NULL = unlimited)")
    has_waitlist: bool = Field(default=False, description="Enable waitlist feature")
    waitlist_max: Optional[int] = Field(None, gt=0, description="Max waitlist size (NULL = unlimited)")
    
    # Questionnaire & Approvals
    requires_approval: bool = Field(default=False, description="Require users to submit an application for approval.")
    questionnaire_schema: dict = Field(default_factory=dict, description="JSON schema defining the application questions.")
    reviewer_emails: Optional[list[str]] = Field(default_factory=list, description="List of emails allowed to review applications.")
    
    # Registration Period
    registration_open: Optional[datetime] = Field(None, description="Registration opens at")
    registration_close: Optional[datetime] = Field(None, description="Registration closes at")
    
    # Activity Period (dynamically calculated based on sessions)
    start_date: Optional[datetime] = Field(None, description="Start date and time of activity")
    end_date: Optional[datetime] = Field(None, description="End date and time of activity")
    
    # Priority Registration
    priority_departments: list[str] = Field(
        default_factory=list,
        description="List of departments to prioritize (e.g., ['AI', 'CST']). Empty = normal FCFS."
    )
    
    priority_academic_levels: list[AcademicLevel] = Field(default_factory=list)

    @field_validator("priority_academic_levels")
    @classmethod
    def deduplicate_levels(cls, values):
        return list(dict.fromkeys(values))

    @model_validator(mode="after")
    def validate_priority_configuration(self):
        if self.priority_departments or self.priority_academic_levels:
            if self.requires_approval:
                raise ValueError("Priority allocation cannot be combined with manual approval")
            if not self.registration_open or not self.registration_close:
                raise ValueError("Priority activities require registration opening and closing times")
            from app.utils.datetime_utils import ensure_timezone_aware
            if ensure_timezone_aware(self.registration_open) >= ensure_timezone_aware(self.registration_close):
                raise ValueError("Registration opening must be before closing")
        return self

    # Competition Rules
    required_platform_for_competition: Optional[PlatformType] = Field(
        default=None,
        description=(
            "Optional coding platform required before students can register for a competition "
            "activity. Use null for activities that do not require a linked platform profile. "
            "Allowed values: HACKERRANK, LEETCODE, CODEFORCES, CODECHEF, CUSTOM."
        ),
        examples=["HACKERRANK"],
    )
    
    @field_validator('priority_departments')
    @classmethod
    def validate_priority_departments(cls, v: list[str]) -> list[str]:
        """Validate that all priority departments are valid Department enum values."""
        if not v:
            return v
        
        valid_departments = {dept.value for dept in Department}
        invalid = [dept for dept in v if dept not in valid_departments]
        
        if invalid:
            raise ValueError(
                f"Invalid department(s): {invalid}. "
                f"Valid options: {sorted(valid_departments)}"
            )
        return list(dict.fromkeys(v))
    
    @field_validator('end_date')
    @classmethod
    def validate_end_date(cls, v: Optional[datetime], info) -> Optional[datetime]:
        """Ensure end_date is not before start_date."""
        if v is not None and 'start_date' in info.data and info.data['start_date'] is not None:
            if v < info.data['start_date']:
                raise ValueError("end_date cannot be before start_date")
        return v
    
    model_config = {
        "json_schema_extra": {
            "example": {
                "org_id": 123,
                "title": "Winter Coding Bootcamp",
                "description": "A 4-day intensive workshop on modern web development",
                "category": "Technology",
                "type": "WORKSHOP",
                "max_participants": 50,
                "has_waitlist": True,
                "waitlist_max": 20,
                "registration_open": "2025-01-01T00:00:00",
                "registration_close": "2025-01-15T23:59:59",
                "priority_departments": [],
                "required_platform_for_competition": "HACKERRANK"
            }
        }
    }


class ActivityReviewersUpdateRequest(BaseModel):
    """Schema for updating the reviewer emails of an activity."""
    reviewer_emails: list[str] = Field(
        default_factory=list,
        description="The full strict list of emails allowed to review applications"
    )


class ActivitySessionCreateRequest(BaseModel):
    """Add a session (specific date) to an activity."""
    
    session_date: date = Field(..., description="The date this session occurs")
    start_time: datetime = Field(..., description="When session starts (UTC)")
    end_time: datetime = Field(..., description="When session ends (UTC)")
    location: Optional[str] = Field(None, description="Location of this specific session", max_length=500)
    
    model_config = {
        "json_schema_extra": {
            "example": {
                "session_date": "2025-01-20",
                "start_time": "2025-01-20T09:00:00Z",
                "end_time": "2025-01-20T17:00:00Z",
                "location": "Auditorium"
            }
        }
    }


class ActivitySessionUpdateRequest(BaseModel):
    """Update an existing session (only if session is in the future)."""
    
    session_date: date = Field(..., description="The date this session occurs")
    start_time: datetime = Field(..., description="When session starts (UTC)")
    end_time: datetime = Field(..., description="When session ends (UTC)")
    location: Optional[str] = Field(None, description="Location of this specific session", max_length=500)
    
    model_config = {
        "json_schema_extra": {
            "example": {
                "session_date": "2025-01-20",
                "start_time": "2025-01-20T10:00:00Z",
                "end_time": "2025-01-20T18:00:00Z"
            }
        }
    }


class StampRuleCreateRequest(BaseModel):
    """
    Define a stamp rule for an activity.
    
    📚 Rule Types Explained:
    - SESSION_RANGE: Attend X sessions within a range (e.g., 2 out of sessions 1-3)
    - ALL_SESSIONS: Must attend every session in the activity
    - PER_SESSION: Earn one stamp per session attended
    - MANUAL: President manually issues stamps
    """
    
    rule_type: StampRuleType = Field(..., description="Type of stamp rule")
    name: str = Field(..., min_length=3, max_length=255, description="Rule name (shown to students)")
    description: Optional[str] = Field(None, description="Explanation of how to earn this stamp")
    
    # Rule Parameters (usage depends on rule_type)
    required_sessions: Optional[int] = Field(None, ge=1, description="Number of sessions required (for SESSION_RANGE)")
    from_session_number: Optional[int] = Field(None, ge=1, description="Start session (inclusive)")
    to_session_number: Optional[int] = Field(None, ge=1, description="End session (inclusive)")
    
    # Dependencies
    dependent_on_rule_id: Optional[int] = Field(None, description="Rule ID that must be earned first (prerequisite)")
    
    @field_validator('to_session_number')
    @classmethod
    def validate_session_range(cls, v: Optional[int], info) -> Optional[int]:
        """Ensure to_session_number is >= from_session_number."""
        if v is not None and 'from_session_number' in info.data:
            from_num = info.data['from_session_number']
            if from_num is not None and v < from_num:
                raise ValueError("to_session_number must be >= from_session_number")
        return v
    
    @model_validator(mode='after')
    def validate_rule_type_fields(self) -> 'StampRuleCreateRequest':
        """
        Validate that required fields are present based on rule_type.
        
        📚 LEARNING NOTE:
        This is a model_validator that runs AFTER all field validators.
        It checks cross-field dependencies that can't be validated individually.
        """
        if self.rule_type == StampRuleType.SESSION_RANGE:
            missing = []
            if self.from_session_number is None:
                missing.append('from_session_number')
            if self.to_session_number is None:
                missing.append('to_session_number')
            if self.required_sessions is None:
                missing.append('required_sessions')
            
            if missing:
                raise ValueError(
                    f"SESSION_RANGE rules require: {', '.join(missing)}"
                )
            
            # Validate required_sessions doesn't exceed range
            assert self.from_session_number is not None
            assert self.to_session_number is not None
            assert self.required_sessions is not None
            range_size = self.to_session_number - self.from_session_number + 1
            if self.required_sessions > range_size:
                raise ValueError(
                    f"required_sessions ({self.required_sessions}) cannot exceed "
                    f"the session range size ({range_size})"
                )
        
        return self
    
    model_config = {
        "json_schema_extra": {
            "example": {
                "rule_type": "SESSION_RANGE",
                "name": "Weekend 1 Completion",
                "description": "Attend both days of the first weekend",
                "required_sessions": 2,
                "from_session_number": 1,
                "to_session_number": 2,
                "dependent_on_rule_id": None
            }
        }
    }


# ==================== Response Schemas ====================

class ActivitySessionResponse(BaseModel):
    """Response for a single activity session."""
    
    id: int = Field(..., description="Session UUID")
    activity_id: int = Field(..., description="Parent activity ID")
    session_number: int = Field(..., description="Sequential session number")
    session_date: date = Field(..., description="Date of this session")
    location: Optional[str] = Field(None, description="Session location")
    start_time: datetime = Field(..., description="When session starts (UTC)")
    end_time: datetime = Field(..., description="When session ends (UTC)")
    status: str = Field(..., description="Session status")
    applies_to_all_roles: bool = Field(
        default=True,
        description="Whether all roles in the cluster may attend this session",
    )
    eligible_activity_ids: list[int] = Field(
        default_factory=list,
        description="Cluster activity IDs eligible to attend this session",
    )
    created_at: datetime = Field(..., description="Creation timestamp")
    
    model_config = {"from_attributes": True}


class ParentActivitySummary(BaseModel):
    """Lightweight Host activity summary embedded on child role responses."""

    id: int
    title: str
    description: Optional[str] = None
    category: Optional[str] = None
    org_id: int
    org_name: Optional[str] = None
    status: ActivityStatus


class RelatedRoleSummary(BaseModel):
    """Summary of one role activity within an event cluster."""

    id: int
    role_label: str
    status: ActivityStatus
    entry_mode: ActivityEntryMode
    registration_mode: RegistrationMode
    max_participants: Optional[int] = None
    max_teams: Optional[int] = None
    current_participants: int = 0
    confirmed_team_count: int = 0
    has_waitlist: bool = False
    requires_approval: bool = False
    registration_open: Optional[datetime] = None
    registration_close: Optional[datetime] = None
    start_date: Optional[datetime] = None
    end_date: Optional[datetime] = None
    eligible_session_ids: list[int] = Field(default_factory=list)


class OtherActiveRoleInfo(BaseModel):
    """Info about a sibling role the student is currently active in."""

    activity_id: int
    role_label: str
    user_state: UserRegistrationState


class ActivityRoleCreateRequest(BaseModel):
    """Create a new linked child role activity under a Host activity."""

    role_label: str = Field(..., min_length=1, max_length=60)
    host_role_label: Optional[str] = Field(default=None, min_length=1, max_length=60)
    title: Optional[str] = Field(default=None, min_length=3, max_length=255)
    description: Optional[str] = Field(default=None)

    entry_mode: ActivityEntryMode = ActivityEntryMode.REGISTERED
    registration_mode: RegistrationMode = RegistrationMode.INDIVIDUAL
    team_size_min: Optional[int] = Field(default=None, gt=0)
    team_size_max: Optional[int] = Field(default=None, gt=0)
    max_teams: Optional[int] = Field(default=None, gt=0)
    max_waitlisted_teams: Optional[int] = Field(default=None, gt=0)

    max_participants: Optional[int] = Field(default=None, gt=0)
    has_waitlist: bool = Field(default=False)
    waitlist_max: Optional[int] = Field(default=None, gt=0)

    requires_approval: bool = Field(default=False)
    questionnaire_schema: dict = Field(default_factory=dict)
    reviewer_emails: list[str] = Field(default_factory=list)

    registration_open: Optional[datetime] = Field(default=None)
    registration_close: Optional[datetime] = Field(default=None)

    priority_departments: list[str] = Field(default_factory=list)
    priority_academic_levels: list[AcademicLevel] = Field(default_factory=list)
    required_platform_for_competition: Optional[PlatformType] = Field(default=None)

    eligible_session_ids: Optional[list[int]] = Field(default=None)

    @field_validator("role_label")
    @classmethod
    def validate_role_label(cls, v: str) -> str:
        trimmed = v.strip()
        if not trimmed or len(trimmed) > 60:
            raise ValueError("role_label must be between 1 and 60 non-blank characters")
        return trimmed

    @field_validator("host_role_label")
    @classmethod
    def validate_host_role_label(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        trimmed = v.strip()
        if not trimmed or len(trimmed) > 60:
            raise ValueError("host_role_label must be between 1 and 60 non-blank characters")
        return trimmed

    @field_validator("reviewer_emails", mode="before")
    @classmethod
    def normalize_reviewers(cls, v):
        return [] if v is None else v

    @field_validator("priority_academic_levels")
    @classmethod
    def deduplicate_role_levels(cls, values):
        return list(dict.fromkeys(values))

    @field_validator("priority_departments")
    @classmethod
    def validate_role_priority_departments(cls, v: list[str]) -> list[str]:
        if not v:
            return v
        valid_departments = {dept.value for dept in Department}
        invalid = [dept for dept in v if dept not in valid_departments]
        if invalid:
            raise ValueError(
                f"Invalid department(s): {invalid}. Valid options: {sorted(valid_departments)}"
            )
        return list(dict.fromkeys(v))

    @model_validator(mode="after")
    def validate_role_priority_configuration(self):
        if self.priority_departments or self.priority_academic_levels:
            if self.requires_approval:
                raise ValueError("Priority allocation cannot be combined with manual approval")
            if not self.registration_open or not self.registration_close:
                raise ValueError("Priority activities require registration opening and closing times")
            from app.utils.datetime_utils import ensure_timezone_aware
            if ensure_timezone_aware(self.registration_open) >= ensure_timezone_aware(self.registration_close):
                raise ValueError("Registration opening must be before closing")
        return self


class ActivityRoleLinkRequest(BaseModel):
    """Retroactively link an existing standalone activity as a child role of Host."""

    child_activity_id: int = Field(..., gt=0)
    role_label: str = Field(..., min_length=1, max_length=60)
    host_role_label: Optional[str] = Field(default=None, min_length=1, max_length=60)
    eligible_session_ids: Optional[list[int]] = Field(default=None)

    @field_validator("role_label")
    @classmethod
    def validate_link_role_label(cls, v: str) -> str:
        trimmed = v.strip()
        if not trimmed or len(trimmed) > 60:
            raise ValueError("role_label must be between 1 and 60 non-blank characters")
        return trimmed

    @field_validator("host_role_label")
    @classmethod
    def validate_link_host_role_label(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        trimmed = v.strip()
        if not trimmed or len(trimmed) > 60:
            raise ValueError("host_role_label must be between 1 and 60 non-blank characters")
        return trimmed


class ActivityRoleUnlinkResponse(BaseModel):
    """Response after unlinking a DRAFT child role from its Host."""

    unlinked: bool = True
    host_activity_id: int
    child_activity_id: int


class ActivityRolesListResponse(BaseModel):
    """Cluster roles response for GET /activities/{activity_id}/roles."""

    host_activity_id: int
    roles: list[RelatedRoleSummary] = Field(default_factory=list)


class SessionRolesUpdateRequest(BaseModel):
    """Update per-session role eligibility on a Host session."""

    applies_to_all_roles: bool
    activity_ids: list[int] = Field(default_factory=list)


class StampRuleResponse(BaseModel):
    """Response for a stamp rule."""
    
    id: int = Field(..., description="Rule UUID")
    activity_id: int = Field(..., description="Parent activity ID")
    rule_type: StampRuleType = Field(..., description="Rule type")
    name: str = Field(..., description="Rule name")
    description: Optional[str] = Field(None, description="Rule description")
    required_sessions: Optional[int] = Field(None, description="Required sessions count")
    from_session_number: Optional[int] = Field(None, description="Start session")
    to_session_number: Optional[int] = Field(None, description="End session")
    dependent_on_rule_id: Optional[int] = Field(None, description="Prerequisite rule ID")
    display_order: int = Field(..., description="Display order")
    created_at: datetime = Field(..., description="Creation timestamp")
    
    model_config = {"from_attributes": True}


class ActivityResponse(BaseModel):
    """Response for an activity."""
    
    # Primary identity
    id: int = Field(..., description="Activity ID")
    parent_activity_id: Optional[int] = Field(
        default=None, description="Host activity ID if this is a linked child role"
    )
    role_label: Optional[str] = Field(
        default=None, description="Role label in a multi-role cluster (e.g., Participant, Audience)"
    )
    parent_summary: Optional[ParentActivitySummary] = Field(
        default=None, description="Host event summary for child role activities"
    )
    related_roles: list[RelatedRoleSummary] = Field(
        default_factory=list, description="Visible roles in this event cluster"
    )
    org_id: int = Field(..., description="Organization ID")
    org_name: Optional[str] = Field(None, description="Organization name")
    created_by: str = Field(..., description="Creator user ID")
    title: str = Field(..., description="Activity title")
    description: Optional[str] = Field(None, description="Activity description")
    category: Optional[str] = Field(None, description="Category")
    type: ActivityType = Field(..., description="Activity type")
    
    entry_mode: ActivityEntryMode = ActivityEntryMode.REGISTERED
    registration_mode: RegistrationMode = RegistrationMode.INDIVIDUAL
    team_size_min: Optional[int] = Field(None, gt=0)
    team_size_max: Optional[int] = Field(None, gt=0)
    max_teams: Optional[int] = Field(None, gt=0)
    max_waitlisted_teams: Optional[int] = Field(None, gt=0)
    team_grace_seconds: Optional[int] = None
    team_boundary_resolved_at: Optional[datetime] = None
    team_boundary_effective_at: Optional[datetime] = None
    capacity_unit: str = "PERSON"
    confirmed_team_count: int = 0
    waitlisted_team_count: int = 0
    registered_member_count: int = 0

    max_participants: Optional[int] = Field(None, description="Max participants")
    has_waitlist: bool = Field(..., description="Waitlist enabled")
    waitlist_max: Optional[int] = Field(None, description="Max waitlist size")
    
    # Questionnaire & Approvals
    requires_approval: bool = Field(False, description="Whether this activity requires users to submit an application for approval.")
    questionnaire_schema: dict = Field(default_factory=dict, description="JSON schema defining the application questions.")
    reviewer_emails: list[str] = Field(default_factory=list, description="List of emails allowed to review applications.")
    
    required_platform_for_competition: Optional[PlatformType] = Field(
        None, description="If set, users must have a linked profile for this platform to register."
    )
    
    registration_open: Optional[datetime] = Field(None, description="Registration opens at")
    registration_close: Optional[datetime] = Field(None, description="Registration closes at")
    
    start_date: Optional[datetime] = Field(None, description="Start date")
    end_date: Optional[datetime] = Field(None, description="End date")
    status: ActivityStatus = Field(..., description="Activity status")
    
    created_at: datetime = Field(..., description="Creation timestamp")
    updated_at: datetime = Field(..., description="Last update timestamp")
    published_at: Optional[datetime] = Field(None, description="Publication timestamp")
    
    # Priority Registration
    priority_departments: list[str] = Field(
        default_factory=list, 
        description="Prioritized departments for registration"
    )
    
    priority_academic_levels: list[AcademicLevel] = Field(default_factory=list)
    priority_finalized_at: Optional[datetime] = None

    @computed_field
    @property
    def priority_mode(self) -> str:
        if self.priority_departments and self.priority_academic_levels:
            return "COMBINED"
        if self.priority_academic_levels:
            return "ACADEMIC_LEVEL"
        return "MAJOR" if self.priority_departments else "NONE"

    @computed_field
    @property
    def allocation_finalized(self) -> bool:
        return self.priority_finalized_at is not None

    @computed_field
    @property
    def is_priority_activity(self) -> bool:
        """True if either preference list is nonempty."""
        return bool(self.priority_departments or self.priority_academic_levels)
    
    model_config = {"from_attributes": True}


class ActivityDetailResponse(ActivityResponse):
    """Detailed activity response including sessions and rules."""
    
    sessions: list[ActivitySessionResponse] = Field(default_factory=list, description="Activity sessions")
    cluster_sessions: list[ActivitySessionResponse] = Field(
        default_factory=list,
        description=(
            "All Host sessions for a clustered event (including role-restricted sessions). "
            "Empty for standalone activities."
        ),
    )
    stamp_rules: list[StampRuleResponse] = Field(default_factory=list, description="Stamp rules")


# ==================== Student Registration Status ====================

class RegistrationStatusActions(BaseModel):
    """
    All possible actions a user can take.
    Frontend uses these directly for button states - no business logic needed.
    """
    can_register: bool = Field(
        ..., description="Can click 'Register' (not registered, registration open, seats available)"
    )
    can_apply: bool = Field(
        False, description="Can click 'Apply' for questionnaire-based registrations"
    )
    can_view_application: bool = Field(
        False, description="Can click 'View Application' to see their submitted answers"
    )
    can_join_waitlist: bool = Field(
        ..., description="Can click 'Join Waitlist' (not registered, activity full, waitlist has space)"
    )
    can_withdraw: bool = Field(
        ..., description="Can click 'Withdraw' (registered, before withdrawal deadline)"
    )
    can_leave_waitlist: bool = Field(
        ..., description="Can click 'Leave Waitlist' (waitlisted, before deadline)"
    )


class RegistrationStatusDeadlines(BaseModel):
    """Deadline information for registered/waitlisted users."""
    withdrawal_deadline: Optional[datetime] = Field(
        None, description="Last moment to withdraw (ISO 8601). Only set for registered/waitlisted users."
    )


class StudentRegistrationStatusResponse(BaseModel):
    """
    Enhanced response schema for a student's registration status on an activity.
    
    📚 DESIGN NOTE:
    This response separates concerns into distinct fields:
    - user_state: The student's personal registration state (primary UI)
    - activity_state: The activity's registration period state (informational)
    - actions: Explicit booleans for what the user can do (no frontend logic needed)
    - deadlines: Withdrawal deadline for countdown timers
    
    "Completed" is NOT a backend state - the frontend derives it from:
    user_state == REGISTERED && activity_state == ACTIVITY_ENDED
    """
    
    user_state: UserRegistrationState = Field(
        ..., description="The student's personal registration state"
    )
    activity_state: ActivityRegistrationState = Field(
        ..., description="The activity's registration period state"
    )
    waitlist_position: Optional[int] = Field(
        None, description="Position in waitlist (1 = next to be promoted). Only set when user_state is WAITLISTED."
    )
    actions: RegistrationStatusActions = Field(
        ..., description="What actions the user can take right now"
    )
    deadlines: RegistrationStatusDeadlines = Field(
        ..., description="Relevant deadlines for the user"
    )
    
    # For Redis pending status check - set to True when registration is being processed
    is_pending: bool = Field(
        default=False, description="True if registration is queued in Redis and being processed"
    )
    
    # Priority activity fields
    is_priority_activity: bool = Field(
        default=False,
        description="True if this activity uses major or academic-level prioritization"
    )
    is_student_priority: bool = Field(
        default=False,
        description="True if student's department is in the priority list"
    )
    final_position_at: Optional[datetime] = Field(
        default=None,
        description="Scheduled allocation time (registration_close + 60 seconds) for priority activities"
    )
    
    allocation_finalized: bool = False
    priority_finalized_at: Optional[datetime] = None
    is_student_level_priority: bool = False

    team_registration: Optional[dict] = None

    # Organization block (per-student state, not activity data)
    block_reason: Optional[str] = Field(
        default=None,
        description=(
            "Set when the student is blocked by this activity's organization. "
            "Registration actions are forced to false while blocked."
        )
    )
    cancelled_from_event: bool = Field(
        default=False,
        description=(
            "True when the student was manually removed/cancelled by an organizer from "
            "this or a sibling role in the same event cluster."
        ),
    )
    other_active_role: Optional[OtherActiveRoleInfo] = Field(
        default=None,
        description="Sibling role in the same event cluster where the student is currently active",
    )
    
    model_config = {
        "json_schema_extra": {
            "examples": [
                {
                    "user_state": "NOT_REGISTERED",
                    "activity_state": "REGISTRATION_NOT_STARTED",
                    "waitlist_position": None,
                    "actions": {
                        "can_register": False,
                        "can_join_waitlist": False,
                        "can_withdraw": False,
                        "can_leave_waitlist": False
                    },
                    "deadlines": {
                        "withdrawal_deadline": None
                    },
                    "is_pending": False
                },
                {
                    "user_state": "REGISTERED",
                    "activity_state": "REGISTRATION_CLOSED",
                    "waitlist_position": None,
                    "actions": {
                        "can_register": False,
                        "can_join_waitlist": False,
                        "can_withdraw": True,
                        "can_leave_waitlist": False
                    },
                    "deadlines": {
                        "withdrawal_deadline": "2025-01-20T08:00:00Z"
                    },
                    "is_pending": False
                },
                {
                    "user_state": "WAITLISTED",
                    "activity_state": "CAPACITY_FULL",
                    "waitlist_position": 3,
                    "actions": {
                        "can_register": False,
                        "can_join_waitlist": False,
                        "can_withdraw": False,
                        "can_leave_waitlist": True
                    },
                    "deadlines": {
                        "withdrawal_deadline": "2025-01-20T08:00:00Z"
                    },
                    "is_pending": False
                }
            ]
        }
    }


class ActivityDetailWithStatusResponse(ActivityDetailResponse):
    """
    Activity details plus student's registration status.
    
    Used when a student views an activity - includes all activity info
    plus their personal registration status.
    """
    
    registration_status: Optional[StudentRegistrationStatusResponse] = Field(
        None,
        description="Student's registration status (only included for authenticated students)"
    )

# ==================== Eligibility Check Schemas ====================

class EligibilityStudentResult(BaseModel):
    """Result for a single student from the eligibility check."""
    student_id: str = Field(..., description="University Student ID")
    name: Optional[str] = Field(None, description="Name from file (if provided)")
    email: Optional[str] = Field(None, description="Email from file (if provided)")
    score: Optional[float] = Field(None, description="Score from file (if provided)")
    sessions_attended: int = Field(..., description="Number of complete sessions attended")
    meets_attendance: bool = Field(..., description="True if attendance >= min_sessions")
    meets_score: bool = Field(..., description="True if score >= min_score or no min_score was required")
    is_eligible: bool = Field(..., description="True if both attendance and score requirements are met")

class EligibilityCheckResponse(BaseModel):
    """Result of an eligibility check against an uploaded file."""
    activity_id: int
    total_checked: int = Field(..., description="Total students processed from the file")
    total_eligible: int = Field(..., description="Number of students eligible based on criteria")
    min_sessions_required: int
    min_score_required: float
    results: list[EligibilityStudentResult]


class ActivityRegistrationSettingsRequest(BaseModel):
    """Complete admission settings, editable only in DRAFT."""
    registration_mode: RegistrationMode
    team_size_min: Optional[int] = Field(None, gt=0)
    team_size_max: Optional[int] = Field(None, gt=0)
    max_teams: Optional[int] = Field(None, gt=0)
    max_waitlisted_teams: Optional[int] = Field(None, gt=0)
    max_participants: Optional[int] = Field(None, gt=0)
    waitlist_max: Optional[int] = Field(None, gt=0)
    has_waitlist: bool = False

    requires_approval: Optional[bool] = None
    questionnaire_schema: Optional[dict] = None
    priority_departments: Optional[list[str]] = None
    priority_academic_levels: Optional[list[AcademicLevel]] = None


from app.schemas.ai_tools_v2 import ActivityUpdateRequest  # noqa: E402, F401
