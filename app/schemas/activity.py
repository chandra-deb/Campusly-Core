"""
Activity schemas for request validation and responses.
Used by presidents to create and manage activities.
"""
from datetime import datetime, date, timezone
import uuid
from typing import Optional
from pydantic import BaseModel, Field, HttpUrl, field_validator, model_validator, computed_field
from app.models.enums import (
    ActivityStatus,
    ActivityType,
    StampRuleType,
    UserRegistrationState,
    ActivityRegistrationState,
    Department,
)


# ==================== Request Schemas ====================

class ActivityCreateRequest(BaseModel):
    """Create a new activity in DRAFT status."""
    
    org_id: int = Field(..., description="Organization ID creating this activity")
    title: str = Field(..., min_length=3, max_length=255, description="Activity title")
    description: Optional[str] = Field(None, description="Activity description")
    category: Optional[str] = Field(None, max_length=100, description="Category (e.g., Technology, Business)")
    type: ActivityType = Field(..., description="Activity type")
    
    # Capacity
    max_participants: Optional[int] = Field(None, gt=0, description="Max participants (NULL = unlimited)")
    has_waitlist: bool = Field(default=False, description="Enable waitlist feature")
    waitlist_max: Optional[int] = Field(None, gt=0, description="Max waitlist size (NULL = unlimited)")
    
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
        return v
    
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
                "priority_departments": []
            }
        }
    }


class ActivityUpdateRequest(BaseModel):
    """Patch selected activity profile fields (DRAFT activities only)."""

    title: Optional[str] = Field(None, min_length=3, max_length=255, description="Activity title")
    description: Optional[str] = Field(None, description="Activity description")
    category: Optional[str] = Field(None, max_length=100, description="Category (e.g., Technology, Business)")
    type: Optional[ActivityType] = Field(None, description="Activity type")

    # Capacity
    max_participants: Optional[int] = Field(None, gt=0, description="Max participants (NULL = unlimited)")
    has_waitlist: Optional[bool] = Field(None, description="Enable waitlist feature")
    waitlist_max: Optional[int] = Field(None, gt=0, description="Max waitlist size (NULL = unlimited)")

    # Priority Registration
    priority_departments: Optional[list[str]] = Field(
        None,
        description="List of departments to prioritize (e.g., ['AI', 'CST']). Empty = normal FCFS."
    )

    @field_validator('priority_departments')
    @classmethod
    def validate_priority_departments(cls, v: Optional[list[str]]) -> Optional[list[str]]:
        """Validate that all priority departments are valid Department enum values."""
        if v is None or not v:
            return v

        valid_departments = {dept.value for dept in Department}
        invalid = [dept for dept in v if dept not in valid_departments]

        if invalid:
            raise ValueError(
                f"Invalid department(s): {invalid}. "
                f"Valid options: {sorted(valid_departments)}"
            )
        return v

    model_config = {
        "json_schema_extra": {
            "example": {
                "title": "Spring Innovation Workshop",
                "description": "Updated activity description shown in president and student flows.",
                "category": "Workshop",
                "type": "WORKSHOP",
                "max_participants": 120,
                "has_waitlist": True,
                "waitlist_max": 40,
                "priority_departments": ["CST", "AI"]
            }
        }
    }


class ActivitySessionCreateRequest(BaseModel):
    """Add a session (specific date) to an activity."""
    
    title: Optional[str] = Field(None, max_length=255, description="Optional session title")
    session_date: date = Field(..., description="The date this session occurs")
    start_time: datetime = Field(..., description="When session starts (UTC)")
    end_time: datetime = Field(..., description="When session ends (UTC)")
    location: Optional[str] = Field(None, description="Location of this specific session", max_length=500)

    @field_validator("title", mode="before")
    @classmethod
    def normalize_title(cls, value: object) -> Optional[str]:
        """Trim whitespace and treat blank strings as null."""
        if value is None:
            return None
        if not isinstance(value, str):
            return value
        title = value.strip()
        return title or None
    
    model_config = {
        "json_schema_extra": {
            "example": {
                "title": "Day 1: Orientation",
                "session_date": "2025-01-20",
                "start_time": "2025-01-20T09:00:00Z",
                "end_time": "2025-01-20T17:00:00Z",
                "location": "Auditorium"
            }
        }
    }


class ActivitySessionUpdateRequest(BaseModel):
    """Update an existing session (only if session is in the future)."""
    
    title: Optional[str] = Field(None, max_length=255, description="Optional session title")
    session_date: date = Field(..., description="The date this session occurs")
    start_time: datetime = Field(..., description="When session starts (UTC)")
    end_time: datetime = Field(..., description="When session ends (UTC)")
    location: Optional[str] = Field(None, description="Location of this specific session", max_length=500)

    @field_validator("title", mode="before")
    @classmethod
    def normalize_title(cls, value: object) -> Optional[str]:
        """Trim whitespace and treat blank strings as null."""
        if value is None:
            return None
        if not isinstance(value, str):
            return value
        title = value.strip()
        return title or None
    
    model_config = {
        "json_schema_extra": {
            "example": {
                "title": "Day 1: Advanced Workshop",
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
    stamp_image_asset_id: Optional[uuid.UUID] = Field(
        None,
        description="Optional READY image asset to display for this stamp rule",
    )
    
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
                "dependent_on_rule_id": None,
                "stamp_image_asset_id": None
            }
        }
    }


class StampRuleUpdateRequest(BaseModel):
    """Update an existing stamp rule while the parent activity remains in DRAFT."""

    rule_type: Optional[StampRuleType] = Field(None, description="Rule type")
    name: Optional[str] = Field(None, min_length=3, max_length=255, description="Rule name")
    description: Optional[str] = Field(None, description="Rule description")
    required_sessions: Optional[int] = Field(None, ge=1, description="Number of sessions required (for SESSION_RANGE)")
    from_session_number: Optional[int] = Field(None, ge=1, description="Start session (inclusive)")
    to_session_number: Optional[int] = Field(None, ge=1, description="End session (inclusive)")
    stamp_image_asset_id: Optional[uuid.UUID] = Field(
        default=None,
        description="Optional READY image asset to display for this stamp rule; null clears it",
    )

    @field_validator('to_session_number')
    @classmethod
    def validate_session_range(cls, v: Optional[int], info) -> Optional[int]:
        """Ensure to_session_number is >= from_session_number when both are provided."""
        if v is not None and 'from_session_number' in info.data:
            from_num = info.data['from_session_number']
            if from_num is not None and v < from_num:
                raise ValueError("to_session_number must be >= from_session_number")
        return v


# ==================== Response Schemas ====================

class ActivitySessionResponse(BaseModel):
    """Response for a single activity session."""
    
    id: int = Field(..., description="Session UUID")
    activity_id: int = Field(..., description="Parent activity ID")
    session_number: int = Field(..., description="Sequential session number")
    title: Optional[str] = Field(None, description="Optional session title")
    session_date: date = Field(..., description="Date of this session")
    location: Optional[str] = Field(None, description="Session location")
    start_time: datetime = Field(..., description="When session starts (UTC)")
    end_time: datetime = Field(..., description="When session ends (UTC)")
    status: str = Field(..., description="Session status")
    created_at: datetime = Field(..., description="Creation timestamp")
    
    model_config = {"from_attributes": True}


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
    stamp_image_asset_id: Optional[uuid.UUID] = Field(None, description="Custom image asset ID")
    stamp_image_url: Optional[HttpUrl] = Field(None, description="Derived public URL of the custom stamp image")
    display_order: int = Field(..., description="Display order")
    created_at: datetime = Field(..., description="Creation timestamp")
    
    model_config = {"from_attributes": True}


class ActivityResponse(BaseModel):
    """Response for an activity."""
    
    id: int = Field(..., description="Activity ID")
    org_id: int = Field(..., description="Organization ID")
    created_by: str = Field(..., description="Creator user ID")
    title: str = Field(..., description="Activity title")
    description: Optional[str] = Field(None, description="Activity description")
    category: Optional[str] = Field(None, description="Category")
    type: ActivityType = Field(..., description="Activity type")
    
    max_participants: Optional[int] = Field(None, description="Max participants")
    has_waitlist: bool = Field(..., description="Waitlist enabled")
    waitlist_max: Optional[int] = Field(None, description="Max waitlist size")
    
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
    
    @computed_field
    @property
    def is_priority_activity(self) -> bool:
        """True if this activity has department prioritization."""
        return len(self.priority_departments) > 0
    
    model_config = {"from_attributes": True}


class ActivityDetailResponse(ActivityResponse):
    """Detailed activity response including sessions and rules."""
    
    sessions: list[ActivitySessionResponse] = Field(default_factory=list, description="Activity sessions")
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
    registration_id: Optional[int] = Field(
        None,
        description="Registration row ID when the student has a registration relationship for this activity.",
    )
    track_id: Optional[int] = Field(
        None,
        description="Track ID tied to the student's registration or waitlist entry for this activity.",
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
        description="True if this activity uses department prioritization"
    )
    is_student_priority: bool = Field(
        default=False,
        description="True if student's department is in the priority list"
    )
    final_position_at: Optional[datetime] = Field(
        default=None,
        description="When final positions will be determined (registration_close) for priority activities"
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
    has_tracks: bool = Field(
        default=False,
        description=(
            "True when the activity has active custom tracks beyond the default General track."
        ),
    )


class StudentDiscoverOrganizationInfo(BaseModel):
    """Compact organization info for student discover/list screens."""

    id: int
    name: str
    logo_url: Optional[str] = None


class StudentDiscoverActivityItem(ActivityResponse):
    """Student Discover activity row with embedded organization and viewer status."""

    current_participants: int = Field(
        ..., description="Number of currently registered participants for the activity."
    )
    organization: StudentDiscoverOrganizationInfo = Field(
        ..., description="Compact organization display info for the owning organization."
    )
    my_registration_status: Optional[StudentRegistrationStatusResponse] = Field(
        None,
        description="Authenticated student's current registration or waitlist status for this activity.",
    )


class StudentDiscoverActivitiesResponse(BaseModel):
    """Paginated student discover collection response."""

    items: list[StudentDiscoverActivityItem] = Field(default_factory=list)
    skip: int
    limit: int
    total: int
