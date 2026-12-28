"""
Student schemas - Request/Response schemas for student-facing features.
Handles participation history and student-specific views.
"""
from datetime import datetime
from typing import Optional
from pydantic import BaseModel, Field

from app.models.enums import ActivityStatus, RegistrationStatus, PlatformType


# =============================================================================
# COMPETITION PROFILES (GET/POST /me/competition-profiles)
# =============================================================================

class CompetitionProfileCreate(BaseModel):
    """Payload to link a new competition platform handle."""
    platform: PlatformType = Field(..., description="The platform being linked")
    handle: str = Field(..., min_length=1, max_length=255, description="User's handle on this platform")

class CompetitionProfileResponse(BaseModel):
    """Response representing a student's linked platform handle."""
    platform: PlatformType
    handle: str
    added_at: datetime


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
    parent_activity_id: Optional[int] = None
    role_label: Optional[str] = None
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


class OrganizationStudentActivity(BaseModel):
    """Registered activity summary shown to an organization's president."""

    activity_id: int
    parent_activity_id: Optional[int] = None
    role_label: Optional[str] = None
    title: str
    start_date: datetime
    total_sessions: int = Field(description="Total sessions configured for the activity")
    completed_sessions: int = Field(
        description="Sessions where the student attended all attendance windows"
    )


class OrganizationStudentSummary(BaseModel):
    student_id: int = Field(description="CAMS student record ID")
    university_id: str = Field(description="University student ID")
    name: str
    department: str
    year: int


class OrganizationStudentActivitiesResponse(BaseModel):
    """A student's registered activities within one organization."""

    student: OrganizationStudentSummary
    activities: list[OrganizationStudentActivity]
    total: int
