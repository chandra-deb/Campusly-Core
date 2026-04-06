"""
Registration schemas - Request/Response schemas for activity registration.
Handles student registration, waitlist, and related operations.
"""
from datetime import datetime
from typing import Optional, Any, Literal
from pydantic import BaseModel, Field, model_validator

from app.models.enums import (
    ActivityStatus,
    EvaluationJobStatus,
    EvaluationRecommendation,
    RegistrationStatus,
    WaitlistStatus,
)


# =============================================================================
# QUESTIONNAIRE & TRACK SCHEMAS
# =============================================================================

QuestionFieldType = Literal[
    "text",
    "long_text",
    "single_choice",
    "multi_choice",
    "number",
    "boolean",
]


class QuestionnaireQuestion(BaseModel):
    """Single question definition for track questionnaire schema."""

    id: str = Field(
        ...,
        min_length=1,
        max_length=64,
        description="Stable question identifier used as JSON answer key",
    )
    label: str = Field(..., min_length=1, max_length=255)
    field_type: QuestionFieldType = Field(..., alias="type")
    required: bool = Field(default=False)
    help_text: Optional[str] = Field(default=None, max_length=500)

    # Choice types
    options: Optional[list[str]] = Field(
        default=None,
        description="Required for single_choice and multi_choice",
    )

    # Text validation hints
    min_length: Optional[int] = Field(default=None, ge=0)
    max_length: Optional[int] = Field(default=None, ge=1)

    # Number validation hints
    min_value: Optional[float] = Field(default=None)
    max_value: Optional[float] = Field(default=None)

    @model_validator(mode="after")
    def validate_question_constraints(self) -> "QuestionnaireQuestion":
        """Validate type-specific constraints."""
        is_choice = self.field_type in ("single_choice", "multi_choice")
        if is_choice:
            if not self.options:
                raise ValueError("Choice questions require non-empty options")
        elif self.options:
            raise ValueError("Options are only allowed for choice questions")

        if self.min_length is not None and self.max_length is not None:
            if self.min_length > self.max_length:
                raise ValueError("min_length cannot exceed max_length")

        if self.min_value is not None and self.max_value is not None:
            if self.min_value > self.max_value:
                raise ValueError("min_value cannot exceed max_value")

        return self

    model_config = {"populate_by_name": True}


class TrackQuestionnaireSchema(BaseModel):
    """Questionnaire schema document stored in JSONB for a track."""

    title: Optional[str] = Field(default=None, max_length=255)
    description: Optional[str] = Field(default=None, max_length=1000)
    questions: list[QuestionnaireQuestion] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_unique_question_ids(self) -> "TrackQuestionnaireSchema":
        """Ensure each question id is unique for deterministic answer parsing."""
        ids = [q.id for q in self.questions]
        if len(ids) != len(set(ids)):
            raise ValueError("Question IDs must be unique")
        return self


class RegistrationTrackCreateRequest(BaseModel):
    """Create a registration track for an activity."""

    name: str = Field(..., min_length=2, max_length=100)
    description: Optional[str] = Field(default=None, max_length=1000)
    display_order: int = Field(default=1, ge=1)
    is_active: bool = Field(default=True)

    requires_approval: bool = Field(default=False)
    max_participants: Optional[int] = Field(default=None, gt=0)
    has_waitlist: bool = Field(default=False)
    waitlist_max: Optional[int] = Field(default=None, gt=0)

    questionnaire_schema: TrackQuestionnaireSchema = Field(
        default_factory=TrackQuestionnaireSchema
    )

    # Team-mode settings
    team_mode_enabled: bool = Field(default=False)
    team_size_min: Optional[int] = Field(default=None, ge=2)
    team_size_max: Optional[int] = Field(default=None, ge=2)
    team_questions_schema: TrackQuestionnaireSchema = Field(
        default_factory=TrackQuestionnaireSchema
    )
    member_questions_schema: TrackQuestionnaireSchema = Field(
        default_factory=TrackQuestionnaireSchema
    )

    @model_validator(mode="after")
    def validate_team_mode_configuration(self) -> "RegistrationTrackCreateRequest":
        """Validate team-mode fields when team mode is enabled."""
        if not self.team_mode_enabled:
            if self.team_size_min is not None or self.team_size_max is not None:
                raise ValueError(
                    "team_size_min/team_size_max require team_mode_enabled=true"
                )
            if self.team_questions_schema.questions or self.member_questions_schema.questions:
                raise ValueError(
                    "Team/member questionnaire schema requires team_mode_enabled=true"
                )
            return self

        if self.team_size_min is None or self.team_size_max is None:
            raise ValueError(
                "team_size_min and team_size_max are required when team_mode_enabled=true"
            )
        if self.team_size_min > self.team_size_max:
            raise ValueError("team_size_min cannot exceed team_size_max")
        return self


class RegistrationTrackUpdateRequest(BaseModel):
    """Partial update for a registration track."""

    name: Optional[str] = Field(default=None, min_length=2, max_length=100)
    description: Optional[str] = Field(default=None, max_length=1000)
    display_order: Optional[int] = Field(default=None, ge=1)
    is_active: Optional[bool] = None

    requires_approval: Optional[bool] = None
    max_participants: Optional[int] = Field(default=None, gt=0)
    has_waitlist: Optional[bool] = None
    waitlist_max: Optional[int] = Field(default=None, gt=0)

    questionnaire_schema: Optional[TrackQuestionnaireSchema] = None

    # Team-mode settings
    team_mode_enabled: Optional[bool] = None
    team_size_min: Optional[int] = Field(default=None, ge=2)
    team_size_max: Optional[int] = Field(default=None, ge=2)
    team_questions_schema: Optional[TrackQuestionnaireSchema] = None
    member_questions_schema: Optional[TrackQuestionnaireSchema] = None

    @model_validator(mode="after")
    def validate_team_mode_update_configuration(self) -> "RegistrationTrackUpdateRequest":
        """Validate team-mode update fields for internal consistency."""
        if self.team_size_min is not None and self.team_size_max is not None:
            if self.team_size_min > self.team_size_max:
                raise ValueError("team_size_min cannot exceed team_size_max")
        return self


class RegisterForTrackRequest(BaseModel):
    """Student registration request including selected track and answers."""

    track_id: int = Field(..., description="Track selected by student")
    answers: dict[str, Any] = Field(
        default_factory=dict,
        description="Questionnaire answers keyed by question id",
    )


class UpdatePendingAnswersRequest(BaseModel):
    """Student answer update while registration is pending approval."""

    answers: dict[str, Any] = Field(default_factory=dict)


class ApprovePendingRegistrationRequest(BaseModel):
    """Approve a pending registration application."""

    note: Optional[str] = Field(default=None, max_length=500)


class RejectPendingRegistrationRequest(BaseModel):
    """Reject a pending registration application."""

    reason: str = Field(min_length=3, max_length=500)


class RegistrationTrackResponse(BaseModel):
    """Response schema for registration track settings."""

    id: int
    activity_id: int
    name: str
    description: Optional[str] = None
    display_order: int
    is_active: bool
    requires_approval: bool
    max_participants: Optional[int] = None
    has_waitlist: bool
    waitlist_max: Optional[int] = None
    questionnaire_schema: dict[str, Any] = Field(default_factory=dict)
    team_mode_enabled: bool = False
    team_size_min: Optional[int] = None
    team_size_max: Optional[int] = None
    team_questions_schema: dict[str, Any] = Field(default_factory=dict)
    member_questions_schema: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


# =============================================================================
# RESPONSE SCHEMAS
# =============================================================================

class RegistrationResponse(BaseModel):
    """
    Response schema for a single registration.
    Returned when a student registers or views their registration.
    """
    id: int
    activity_id: int
    student_id: int
    track_id: Optional[int] = None
    track_name: Optional[str] = None
    status: RegistrationStatus
    registered_at: datetime
    withdrawn_at: Optional[datetime] = None
    cancelled_at: Optional[datetime] = None
    cancellation_reason: Optional[str] = None
    questionnaire_answers: Optional[dict[str, Any]] = None
    
    # Member invite tracking
    used_member_invite: bool = Field(
        default=False,
        description="Whether registration used org member invite link for priority"
    )
    
    # Activity info (included for convenience)
    activity_title: Optional[str] = None
    activity_status: Optional[ActivityStatus] = None
    activity_start_date: Optional[datetime] = None
    activity_end_date: Optional[datetime] = None

    model_config = {"from_attributes": True}
        


class WaitlistPositionResponse(BaseModel):
    """
    Response schema for a waitlist entry.
    Returned when a student is added to waitlist or views their position.
    """
    id: int
    activity_id: int
    student_id: int
    position: int
    status: WaitlistStatus
    joined_at: datetime
    promoted_at: Optional[datetime] = None
    
    # Activity info (included for convenience)
    activity_title: Optional[str] = None
    activity_status: Optional[ActivityStatus] = None

    model_config = {"from_attributes": True}
        


class RegistrationResultResponse(BaseModel):
    """
    Response after attempting to register.
    Either registered successfully or added to waitlist.
    """
    success: bool
    message: str
    registration: Optional[RegistrationResponse] = None
    waitlist_entry: Optional[WaitlistPositionResponse] = None
    
    # True if registered, False if on waitlist
    is_registered: bool = Field(
        description="True if student got a spot, False if added to waitlist"
    )


class RegistrationAtomicResponse(BaseModel):
    """
    Response schema for atomic registration results.
    Returned immediately after the Lua script executes.
    
    For priority activities, status may be 'PENDING_PRIORITY' indicating
    final position will be determined at registration close.
    """
    status: str = Field(
        description="REGISTERED, WAITLIST, or PENDING_PRIORITY (for priority activities)"
    )
    ticket_number: int
    waitlist_position: Optional[int] = Field(
        None, 
        description="Initial waitlist position (only if status is WAITLIST)"
    )
    registered_at: datetime
    activity_id: int
    student_id: int
    message: str
    
    # Priority activity fields
    is_priority_activity: bool = Field(
        default=False,
        description="True if this activity uses department prioritization"
    )
    is_student_priority: bool = Field(
        default=False,
        description="True if student's department is prioritized"
    )
    final_position_at: Optional[datetime] = Field(
        default=None,
        description="When final positions will be determined (registration_close)"
    )
    
    # Member invite fields
    used_member_invite: bool = Field(
        default=False,
        description="True if registration used org member invite link for priority"
    )


class RegistrationQueuedResponse(BaseModel):
    """
    Response when registration is queued via Redis Stream.
    Student must poll for final status.
    """
    success: bool = True
    message: str = "Registration request queued. Please wait while we process your spot."
    request_id: str
    status: str = "PENDING"


class MyRegistrationsResponse(BaseModel):
    """
    Response for /me/registrations endpoint.
    Contains both confirmed registrations and waitlist entries.
    """
    registrations: list[RegistrationResponse] = Field(
        default_factory=list,
        description="Confirmed registrations (REGISTERED status)"
    )
    waitlist_entries: list[WaitlistPositionResponse] = Field(
        default_factory=list,
        description="Pending waitlist entries (WAITING status)"
    )
    
    # Summary counts
    total_registered: int = 0
    total_waitlisted: int = 0


class ActivityRegistrationInfo(BaseModel):
    """
    Registration info with student details for president/admin view.
    """
    id: int
    student_id: int
    student_name: str
    student_university_id: str| None  # University student ID But we dont have multi university system yet
    student_department: str
    track_id: Optional[int] = None
    track_name: Optional[str] = None
    status: RegistrationStatus
    registered_at: datetime
    withdrawn_at: Optional[datetime] = None
    cancelled_at: Optional[datetime] = None
    cancellation_reason: Optional[str] = None
    questionnaire_answers: Optional[dict[str, Any]] = None
    
    # Member invite tracking (for president analytics)
    used_member_invite: bool = Field(
        default=False,
        description="Whether registration used org member invite link"
    )

    model_config = {"from_attributes": True}
        


class ActivityWaitlistInfo(BaseModel):
    """
    Waitlist info with student details for president/admin view.
    """
    id: int
    student_id: int
    student_name: str
    student_university_id: str
    student_department: str
    position: int
    status: WaitlistStatus
    joined_at: datetime

    model_config = {"from_attributes": True}
        


class ActivityRegistrationsResponse(BaseModel):
    """
    Response for GET /activities/{id}/registrations (president/admin view).
    Lists all registrations and waitlist entries for an activity.
    """
    activity_id: int
    activity_title: str
    max_participants: Optional[int] = None
    has_waitlist: bool
    waitlist_max: Optional[int] = None
    
    registrations: list[ActivityRegistrationInfo] = Field(default_factory=list)
    waitlist_entries: list[ActivityWaitlistInfo] = Field(default_factory=list)
    
    # Summary counts
    registered_count: int = 0
    withdrawn_count: int = 0
    cancelled_count: int = 0
    waitlist_count: int = 0
    available_spots: Optional[int] = None  # None if unlimited


class WithdrawResponse(BaseModel):
    """Response after successful withdrawal."""
    success: bool = True
    message: str = "Successfully withdrawn from activity"
    registration_id: int


class LeaveWaitlistResponse(BaseModel):
    """Response after successfully leaving the waitlist."""
    success: bool = True
    message: str = "Successfully left the waitlist"
    waitlist_entry_id: int


class CancelRegistrationRequest(BaseModel):
    """Request body for president/admin to cancel a registration."""
    reason: str = Field(
        min_length=5,
        max_length=500,
        description="Reason for cancellation (required)"
    )


class CancelRegistrationResponse(BaseModel):
    """Response after president/admin cancels a registration."""
    success: bool = True
    message: str
    registration_id: int
    student_id: int
    cancelled_by: str
    reason: str


class PendingRegistrationInfo(BaseModel):
    """Pending registration view for presidents/admins."""

    registration_id: int = Field(
        ...,
        description="Registration ID used when approving/rejecting this application",
    )
    activity_id: int = Field(..., description="Activity ID that this application belongs to")
    track_id: int = Field(..., description="Track ID selected by the student")
    track_name: str = Field(..., description="Track name for frontend display")
    student_id: int = Field(..., description="Internal student record ID")
    student_name: str = Field(..., description="Student full name")
    student_university_id: Optional[str] = Field(
        default=None,
        description="University student identifier (if available)",
    )
    student_department: str = Field(..., description="Student department/major")
    submitted_at: datetime = Field(
        ...,
        description="When the student submitted the registration application",
    )
    answers: dict[str, Any] = Field(
        default_factory=dict,
        description="Questionnaire answers from the student (question_id -> answer)",
    )
    evaluation_status: Optional[EvaluationJobStatus] = Field(
        default=None,
        description="AI evaluation job status for this application",
    )
    evaluation_score: Optional[int] = Field(
        default=None,
        ge=0,
        le=100,
        description="AI evaluation score from 0 to 100 (null if not evaluated)",
    )
    evaluation_recommendation: Optional[EvaluationRecommendation] = Field(
        default=None,
        description="AI recommendation for reviewer decision support",
    )
    evaluation_confidence_score: Optional[float] = Field(
        default=None,
        ge=0.0,
        le=1.0,
        description="AI confidence score from 0.0 to 1.0",
    )
    evaluation_reasoning: Optional[str] = Field(
        default=None,
        description="Short AI reasoning summary for reviewer context",
    )
    evaluation_updated_at: Optional[datetime] = Field(
        default=None,
        description="Last time AI evaluation data was updated",
    )

    model_config = {
        "json_schema_extra": {
            "example": {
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
        }
    }


class PendingRegistrationsResponse(BaseModel):
    """List response for pending registrations in an activity/track."""

    activity_id: int = Field(..., description="Activity ID requested by the client")
    track_id: Optional[int] = Field(
        default=None,
        description="Track filter used for this query (null means all tracks)",
    )
    total_pending: int = Field(
        default=0,
        description="Total pending applications returned in items",
    )
    items: list[PendingRegistrationInfo] = Field(
        default_factory=list,
        description=(
            "List of pending applications. "
            "Each item is one student application awaiting review."
        ),
    )

    model_config = {
        "json_schema_extra": {
            "examples": [
                {
                    "activity_id": 48,
                    "track_id": None,
                    "total_pending": 0,
                    "items": []
                },
                {
                    "activity_id": 48,
                    "track_id": 2,
                    "total_pending": 1,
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
                }
            ]
        }
    }


class FailedEvaluationInfo(BaseModel):
    """Failed AI evaluation item for organizer review/retry."""

    registration_id: int
    student_id: int
    track_id: int
    status: EvaluationJobStatus
    error_log: Optional[str] = None
    model_name: Optional[str] = None
    prompt_version: Optional[str] = None
    updated_at: datetime


class FailedEvaluationsResponse(BaseModel):
    """Failed AI evaluation list for an activity."""

    activity_id: int
    track_id: Optional[int] = None
    total_failed: int = 0
    items: list[FailedEvaluationInfo] = Field(default_factory=list)


class RetryFailedEvaluationResponse(BaseModel):
    """Response after retrying a failed AI evaluation."""

    success: bool = True
    message: str
    registration_id: int
    queued_message_id: str


class EvaluatePendingRegistrationsRequest(BaseModel):
    """Request body for queuing pending registrations for AI evaluation."""

    track_id: int = Field(..., gt=0, description="Track ID to evaluate")
    evaluation_instructions: Optional[str] = Field(
        default=None,
        max_length=200,
        description="Optional custom instructions for the AI evaluator",
    )
    force_re_evaluate_completed: bool = Field(
        default=False,
        description="If true, completed evaluations are re-queued and overwritten",
    )


class EvaluatePendingRegistrationsResponse(BaseModel):
    """Summary response for queued pending-registration evaluations."""

    success: bool
    message: str
    activity_id: int
    track_id: int
    total_pending_found: int = 0
    total_queued: int = 0
    total_skipped: int = 0
    total_failed: int = 0
    queued_registration_ids: list[int] = Field(default_factory=list)
    failed_registration_ids: list[int] = Field(default_factory=list)


# =============================================================================
# PUBLIC/STUDENT-FACING PARTICIPANT SCHEMAS
# =============================================================================


class PublicParticipantInfo(BaseModel):
    """
    Public info about a participant (minimal, privacy-conscious).
    
    Does NOT include:
    - student_university_id (sensitive)
    - phone/email (sensitive)
    """
    student_name: str = Field(..., description="Participant's name")
    student_department: Optional[str] = Field(None, description="Department (optional)")
    registered_at: datetime = Field(..., description="High-precision registration time (for transparency)")

    model_config = {"from_attributes": True}
        


class PublicWaitlistEntry(BaseModel):
    """
    Public info about a waitlist entry (for transparency during testing).
    
    Shows position so students can see the queue order.
    """
    position: int = Field(..., description="Position in waitlist (1 = first)")
    student_name: str = Field(..., description="Student's name")
    student_department: Optional[str] = Field(None, description="Department (optional)")
    joined_at: datetime = Field(..., description="High-precision join time (for transparency)")

    model_config = {"from_attributes": True}
        


class ActivityParticipantsResponse(BaseModel):
    """
    Public-facing participants list for any authenticated user.
    
    This endpoint is accessible by ANY logged-in student (not just presidents).
    Returns minimal data for privacy while maintaining transparency.
    
    Use case: Students want to see "who's attending" before deciding to register.
    """
    activity_id: int
    activity_title: str
    max_participants: Optional[int] = None
    
    # Confirmed participants (REGISTERED status only)
    participants: list[PublicParticipantInfo] = Field(
        default_factory=list,
        description="List of confirmed participants (names + department only)"
    )
    participant_count: int = Field(0, description="Number of confirmed participants")
    
    # Waitlist transparency (for testing phase)
    waitlist_enabled: bool = Field(False, description="Whether activity has waitlist")
    waitlist: list[PublicWaitlistEntry] = Field(
        default_factory=list,
        description="Waitlist entries with positions (for transparency)"
    )
    waitlist_count: int = Field(0, description="Number of students on waitlist")
    
    # Capacity info
    available_spots: Optional[int] = Field(
        None,
        description="Remaining spots (None if unlimited)"
    )
    is_full: bool = Field(False, description="Whether activity is at capacity")
