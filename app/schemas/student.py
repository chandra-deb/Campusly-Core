"""
Student schemas - Request/Response schemas for student-facing features.
Handles participation history and student-specific views.
"""
from datetime import date, datetime, time
from typing import Optional
from pydantic import BaseModel, Field

from app.models.enums import ActivityStatus, ActivityType, RegistrationStatus
from app.schemas.post import PostListResponse
from app.schemas.volunteer import VolunteerHomeWindowResponse


# =============================================================================
# PARTICIPATION HISTORY (GET /me/participation-history)
# =============================================================================

class ParticipationSummary(BaseModel):
    """
    Lightweight summary of a student's participation in a single activity.
    
    Used in the participation history list — gives a quick overview
    without the full per-window breakdown (that's what the drill-down
    endpoint GET /activities/{id}/attendance/progress is for).

    Note: This summary includes REGISTERED activities only.
    """
    activity_id: int
    activity_title: str
    activity_status: ActivityStatus
    registration_status: RegistrationStatus = Field(
        description="Registration status (REGISTERED only for this endpoint)"
    )
    start_date: datetime
    end_date: datetime
    total_sessions: int = Field(
        description="Total number of sessions in this activity"
    )
    attended_sessions: int = Field(
        description="Sessions where the student scanned ALL windows"
    )
    completion_percentage: float = Field(
        ge=0,
        le=100,
        description="attended_sessions / total_sessions * 100"
    )


class ParticipationHistoryResponse(BaseModel):
    """
    Response wrapper for the participation history list.
    Contains total count + list of per-activity summaries.
    
    Sorted by Activity.start_date descending (most recent first).
    """
    total_activities: int
    activities: list[ParticipationSummary]


class HomeBannerOrganization(BaseModel):
    """Organization branding used by the student home banner."""

    id: int
    name: str
    logo_url: Optional[str] = None


class HomeBannerSession(BaseModel):
    """Selected live or upcoming session summary for the home banner."""

    id: int
    session_date: date
    start_time: time
    end_time: time
    location: Optional[str] = None


class HomeBannerParticipantSummary(BaseModel):
    """Compact participant stats for the home banner."""

    participant_count: int


class StudentHomeBannerResponse(BaseModel):
    """Top red-banner payload for the student home screen."""

    activity_id: int
    registration_id: int
    registration_status: RegistrationStatus
    title: str
    type: ActivityType
    status: ActivityStatus
    organization: HomeBannerOrganization
    session: HomeBannerSession
    participant_summary: HomeBannerParticipantSummary


class StudentHomeResponse(BaseModel):
    """Bootstrap payload for the student home first render."""

    generated_at: datetime
    banner: Optional[StudentHomeBannerResponse] = None
    volunteer_window: VolunteerHomeWindowResponse
    feed_preview: PostListResponse
