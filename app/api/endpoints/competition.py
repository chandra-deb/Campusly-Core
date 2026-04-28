from typing import Annotated
from fastapi import APIRouter, Depends, status
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.dependencies.core import get_session
from app.api.dependencies.auth import require_admin, require_president, require_student
from app.api.dependencies.activities import get_activity_verifier, ActivityPermissionVerifier
from app.models.user import User

from app.schemas.competition import (
    CompetitionResultImportRequest,
    ImportResponse,
    CompetitionParticipantResponse,
    CompetitionResultsListResponse
)
from app.services.competition_service import CompetitionService

router = APIRouter(prefix="/competitions", tags=["Competitions"])

@router.post(
    "/import-results",
    status_code=status.HTTP_201_CREATED,
    response_model=ImportResponse,
    summary="Import completion results for an activity."
)
async def import_competition_results(
    payload: CompetitionResultImportRequest,
    session: Annotated[AsyncSession, Depends(get_session)],
    verifier: Annotated[ActivityPermissionVerifier, Depends(get_activity_verifier)]
):
    """
    Import competition results. Accessible by organization presidents or system admins.
    """
    await verifier.verify_modification_permission(payload.activity_id)
    return await CompetitionService.import_results(session, payload)

@router.get(
    "/activities/{activity_id}/participants",
    response_model=CompetitionParticipantResponse,
    summary="Get participants with platform handles for a competition activity."
)
async def get_competition_participants(
    activity_id: int,
    session: Annotated[AsyncSession, Depends(get_session)],
    verifier: Annotated[ActivityPermissionVerifier, Depends(get_activity_verifier)]
):
    """
    Get registered participants with and without handles for a specific competition activity.
    Only accessible by organization presidents or system admins.
    """
    # Verify the user has admin/president permissions for this specific activity
    await verifier.verify_modification_permission(activity_id)

    return await CompetitionService.get_competition_participants(session, activity_id)

@router.get(
    "/activities/{activity_id}/results",
    response_model=CompetitionResultsListResponse,
    summary="Get leaderboard/results for a competition activity."
)
async def get_competition_results(
    activity_id: int,
    session: Annotated[AsyncSession, Depends(get_session)],
    student_user: Annotated[User, Depends(require_student)]
):
    """
    Get the competition results (leaderboard) for an activity.
    Any authenticated student can view this.
    """
    return await CompetitionService.get_competition_results(session, activity_id)
