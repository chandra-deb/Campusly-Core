"""Schemas for team-based registration flow."""

from datetime import datetime
from typing import Any, Optional

from pydantic import BaseModel, Field

from app.models.enums import TeamStatus, TeamMemberStatus


class TeamCreateRequest(BaseModel):
    """Leader creates a team for a team-enabled track."""

    track_id: int = Field(..., description="Target track id")
    team_name: str = Field(..., min_length=2, max_length=120)
    team_answers: dict[str, Any] = Field(
        default_factory=dict,
        description="Leader answers for team-level questionnaire",
    )


class TeamJoinRequest(BaseModel):
    """Student joins a team using share token and submits own answers."""

    join_token: str = Field(..., min_length=8, max_length=128)
    answers: dict[str, Any] = Field(
        default_factory=dict,
        description="Member-owned answers",
    )


class TeamAnswersUpdateRequest(BaseModel):
    """Leader updates team-level answers before submission."""

    answers: dict[str, Any] = Field(default_factory=dict)


class TeamMemberAnswersUpdateRequest(BaseModel):
    """Teammate updates own answers before team submission."""

    answers: dict[str, Any] = Field(default_factory=dict)


class ApproveTeamRequest(BaseModel):
    """Approval note payload."""

    note: Optional[str] = Field(default=None, max_length=500)


class RejectTeamRequest(BaseModel):
    """Reject payload for pending team submissions."""

    reason: str = Field(min_length=3, max_length=500)


class TeamMemberResponse(BaseModel):
    """Team member info."""

    id: int
    team_id: int
    student_id: int
    student_name: Optional[str] = None
    student_university_id: Optional[str] = None
    student_department: Optional[str] = None
    status: TeamMemberStatus
    answers: Optional[dict[str, Any]] = None
    answers_submitted_at: Optional[datetime] = None
    joined_at: datetime

    model_config = {"from_attributes": True}


class TeamResponse(BaseModel):
    """Team aggregate response."""

    id: int
    activity_id: int
    track_id: int
    track_name: Optional[str] = None
    leader_student_id: int
    leader_name: Optional[str] = None
    leader_university_id: Optional[str] = None
    leader_department: Optional[str] = None
    team_name: str
    join_token: Optional[str] = None
    status: TeamStatus
    team_answers: Optional[dict[str, Any]] = None
    team_answers_submitted_at: Optional[datetime] = None
    submitted_at: Optional[datetime] = None
    reviewed_by: Optional[str] = None
    reviewed_at: Optional[datetime] = None
    review_note: Optional[str] = None
    created_at: datetime
    updated_at: datetime
    total_members_including_leader: int = 1
    members: list[TeamMemberResponse] = Field(default_factory=list)

    model_config = {"from_attributes": True}


class TeamListResponse(BaseModel):
    """Activity-scoped team list response."""

    activity_id: int
    total: int
    items: list[TeamResponse] = Field(default_factory=list)


class TeamJoinResponse(BaseModel):
    """Response after one-step join+answer."""

    success: bool
    message: str
    team_id: int
    member: TeamMemberResponse
