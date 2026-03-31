"""Team registration endpoints for team-enabled tracks."""

from typing import Annotated, Optional

from fastapi import APIRouter, Depends, Query, status
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.dependencies.activities import ActivityPermissionVerifier, get_activity_verifier
from app.api.dependencies.auth import get_current_user, get_student_profile
from app.api.dependencies.core import get_session
from app.models.enums import TeamStatus
from app.models.student import Student
from app.models.user import User
from app.schemas.team_registration import (
    ApproveTeamRequest,
    RejectTeamRequest,
    TeamAnswersUpdateRequest,
    TeamCreateRequest,
    TeamJoinRequest,
    TeamJoinResponse,
    TeamListResponse,
    TeamMemberAnswersUpdateRequest,
    TeamMemberResponse,
    TeamResponse,
)
from app.services.team_registration_service import TeamRegistrationService


router = APIRouter()


@router.post(
    "/{activity_id}/teams",
    response_model=TeamResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a team in a team-enabled track",
)
async def create_team(
    activity_id: int,
    request: TeamCreateRequest,
    student: Annotated[Student, Depends(get_student_profile)],
    session: Annotated[AsyncSession, Depends(get_session)],
):
    """Student leader creates a team and receives a share join token."""
    assert student.id is not None, "Student must have an ID"

    return await TeamRegistrationService.create_team(
        session=session,
        activity_id=activity_id,
        leader_student_id=student.id,
        request=request,
    )


@router.post(
    "/{activity_id}/teams/join",
    response_model=TeamJoinResponse,
    summary="Join a team by token and submit member answers",
)
async def join_team(
    activity_id: int,
    request: TeamJoinRequest,
    student: Annotated[Student, Depends(get_student_profile)],
    session: Annotated[AsyncSession, Depends(get_session)],
):
    """Student joins an existing team in one step: join + questionnaire answers."""
    assert student.id is not None, "Student must have an ID"

    return await TeamRegistrationService.join_team(
        session=session,
        activity_id=activity_id,
        student_id=student.id,
        request=request,
    )


@router.patch(
    "/{activity_id}/teams/{team_id}/leader-answers",
    response_model=TeamResponse,
    summary="Update leader team-level answers",
)
async def update_leader_team_answers(
    activity_id: int,
    team_id: int,
    request: TeamAnswersUpdateRequest,
    student: Annotated[Student, Depends(get_student_profile)],
    session: Annotated[AsyncSession, Depends(get_session)],
):
    """Leader updates team-level answers while team status is FORMING."""
    assert student.id is not None, "Student must have an ID"

    return await TeamRegistrationService.update_leader_team_answers(
        session=session,
        activity_id=activity_id,
        team_id=team_id,
        leader_student_id=student.id,
        request=request,
    )


@router.patch(
    "/{activity_id}/teams/{team_id}/members/me/answers",
    response_model=TeamMemberResponse,
    summary="Update my team member answers",
)
async def update_my_member_answers(
    activity_id: int,
    team_id: int,
    request: TeamMemberAnswersUpdateRequest,
    student: Annotated[Student, Depends(get_student_profile)],
    session: Annotated[AsyncSession, Depends(get_session)],
):
    """Teammate updates their own answers while team is FORMING."""
    assert student.id is not None, "Student must have an ID"

    return await TeamRegistrationService.update_my_member_answers(
        session=session,
        activity_id=activity_id,
        team_id=team_id,
        student_id=student.id,
        request=request,
    )


@router.post(
    "/{activity_id}/teams/{team_id}/submit",
    response_model=TeamResponse,
    summary="Submit team registration",
)
async def submit_team(
    activity_id: int,
    team_id: int,
    student: Annotated[Student, Depends(get_student_profile)],
    session: Annotated[AsyncSession, Depends(get_session)],
):
    """Leader submits the team for approval or auto-approval."""
    assert student.id is not None, "Student must have an ID"

    return await TeamRegistrationService.submit_team(
        session=session,
        activity_id=activity_id,
        team_id=team_id,
        leader_student_id=student.id,
    )


@router.get(
    "/{activity_id}/teams/{team_id}/me",
    response_model=TeamResponse,
    summary="Get my team details",
)
async def get_my_team_details(
    activity_id: int,
    team_id: int,
    student: Annotated[Student, Depends(get_student_profile)],
    session: Annotated[AsyncSession, Depends(get_session)],
):
    """Leader or teammate can view their team details."""
    assert student.id is not None, "Student must have an ID"

    return await TeamRegistrationService.get_team_for_student(
        session=session,
        activity_id=activity_id,
        team_id=team_id,
        student_id=student.id,
    )


@router.get(
    "/{activity_id}/teams",
    response_model=TeamListResponse,
    summary="List teams for an activity",
)
async def list_activity_teams(
    activity_id: int,
    current_user: Annotated[User, Depends(get_current_user)],
    verifier: Annotated[ActivityPermissionVerifier, Depends(get_activity_verifier)],
    session: Annotated[AsyncSession, Depends(get_session)],
    track_id: Optional[int] = Query(None),
    status_filter: Optional[TeamStatus] = Query(None, alias="status"),
):
    """President/Admin endpoint for activity-scoped team listing."""
    await verifier.verify_modification_permission(activity_id)

    return await TeamRegistrationService.list_activity_teams(
        session=session,
        activity_id=activity_id,
        track_id=track_id,
        status=status_filter,
    )


@router.get(
    "/{activity_id}/teams/pending",
    response_model=TeamListResponse,
    summary="List pending teams",
)
async def list_pending_teams(
    activity_id: int,
    current_user: Annotated[User, Depends(get_current_user)],
    verifier: Annotated[ActivityPermissionVerifier, Depends(get_activity_verifier)],
    session: Annotated[AsyncSession, Depends(get_session)],
    track_id: Optional[int] = Query(None),
):
    """President/Admin endpoint for pending team review queue."""
    await verifier.verify_modification_permission(activity_id)

    return await TeamRegistrationService.list_pending_teams(
        session=session,
        activity_id=activity_id,
        track_id=track_id,
    )


@router.post(
    "/{activity_id}/teams/{team_id}/approve",
    response_model=TeamResponse,
    summary="Approve pending team",
)
async def approve_team(
    activity_id: int,
    team_id: int,
    request: ApproveTeamRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    verifier: Annotated[ActivityPermissionVerifier, Depends(get_activity_verifier)],
    session: Annotated[AsyncSession, Depends(get_session)],
):
    """President/Admin approves a pending team submission."""
    await verifier.verify_modification_permission(activity_id)

    return await TeamRegistrationService.approve_team(
        session=session,
        activity_id=activity_id,
        team_id=team_id,
        reviewer_user_id=current_user.id,
        request=request,
    )


@router.post(
    "/{activity_id}/teams/{team_id}/reject",
    response_model=TeamResponse,
    summary="Reject pending team",
)
async def reject_team(
    activity_id: int,
    team_id: int,
    request: RejectTeamRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    verifier: Annotated[ActivityPermissionVerifier, Depends(get_activity_verifier)],
    session: Annotated[AsyncSession, Depends(get_session)],
):
    """President/Admin rejects a pending team submission."""
    await verifier.verify_modification_permission(activity_id)

    return await TeamRegistrationService.reject_team(
        session=session,
        activity_id=activity_id,
        team_id=team_id,
        reviewer_user_id=current_user.id,
        request=request,
    )
