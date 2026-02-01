"""
Volunteer endpoints for managing session volunteers.

Includes:
- President endpoints for assigning/removing volunteers
- Volunteer endpoints for shift management
"""
from datetime import datetime
from typing import Annotated, Optional

from fastapi import APIRouter, Depends, Header, Query, status
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.dependencies.auth import get_current_user, get_student_profile
from app.api.dependencies.attendance import get_session_for_president
from app.api.dependencies.volunteer import get_volunteer_assignment
from app.api.dependencies.core import get_session
from app.models import User, Student, ActivitySession, SessionVolunteer
from app.schemas.volunteer import (
    AssignVolunteersRequest,
    AssignVolunteersResponse,
    VolunteerListResponse,
    RemoveVolunteerResponse,
    StartShiftResponse,
    EndShiftResponse,
    VolunteerScansListResponse,
)
from app.services.volunteer_service import VolunteerService


router = APIRouter(prefix="/sessions", tags=["Volunteers"])


# ==================== President Endpoints ====================

@router.post(
    "/{session_id}/volunteers",
    response_model=AssignVolunteersResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Assign volunteers to session",
)
async def assign_volunteers(
    activity_session: Annotated[ActivitySession, Depends(get_session_for_president)],
    request: AssignVolunteersRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_session)],
):
    """
    Assign students as volunteers for a session.
    
    **President only.** Volunteers can verify student attendance using
    rotating QR codes on their personal devices.
    """
    assert activity_session.id is not None
    return await VolunteerService.assign_volunteers(
        session=db,
        session_id=activity_session.id,
        student_ids=request.student_ids,
        assigned_by_user_id=current_user.id,
    )


@router.get(
    "/{session_id}/volunteers",
    response_model=VolunteerListResponse,
    summary="List session volunteers",
)
async def list_volunteers(
    activity_session: Annotated[ActivitySession, Depends(get_session_for_president)],
    db: Annotated[AsyncSession, Depends(get_session)],
):
    """
    List all volunteers for a session with their status.
    
    **President only.** Shows shift status and scan counts.
    """
    assert activity_session.id is not None
    return await VolunteerService.list_volunteers(
        session=db,
        session_id=activity_session.id,
    )


@router.delete(
    "/{session_id}/volunteers/{student_id}",
    response_model=RemoveVolunteerResponse,
    summary="Remove volunteer from session",
)
async def remove_volunteer(
    student_id: int,
    activity_session: Annotated[ActivitySession, Depends(get_session_for_president)],
    db: Annotated[AsyncSession, Depends(get_session)],
):
    """
    Remove a volunteer from a session.
    
    **President only.** If volunteer is on shift, their secret key is invalidated.
    """
    assert activity_session.id is not None
    return await VolunteerService.remove_volunteer(
        session=db,
        session_id=activity_session.id,
        student_id=student_id,
    )


# ==================== Volunteer Endpoints ====================

@router.get(
    "/{session_id}/volunteer/start",
    response_model=StartShiftResponse,
    summary="Start volunteer shift",
)
async def start_shift(
    session_id: int,
    student: Annotated[Student, Depends(get_student_profile)],
    db: Annotated[AsyncSession, Depends(get_session)],
    user_agent: Annotated[Optional[str], Header()] = None,
):
    """
    Start your volunteer shift for this session.
    
    Returns a secret key for generating rotating QR codes.
    The frontend uses this key to generate HMAC-based tokens.
    """
    assert student.id is not None
    return await VolunteerService.start_shift(
        session=db,
        session_id=session_id,
        student_id=student.id,
        device_info=user_agent,
    )


@router.post(
    "/{session_id}/volunteer/end",
    response_model=EndShiftResponse,
    summary="End volunteer shift",
)
async def end_shift(
    volunteer: Annotated[SessionVolunteer, Depends(get_volunteer_assignment)],
    db: Annotated[AsyncSession, Depends(get_session)],
):
    """
    End your volunteer shift.
    
    Returns statistics about your shift (duration, scans).
    """
    return await VolunteerService.end_shift(
        session=db,
        session_id=volunteer.session_id,
        student_id=volunteer.student_id,
    )


@router.get(
    "/{session_id}/volunteer/scans",
    response_model=VolunteerScansListResponse,
    summary="Get your scans",
)
async def get_my_scans(
    volunteer: Annotated[SessionVolunteer, Depends(get_volunteer_assignment)],
    db: Annotated[AsyncSession, Depends(get_session)],
    since: Annotated[Optional[datetime], Query(description="Get scans after this timestamp")] = None,
):
    """
    Get list of students you have verified.
    
    Use the `since` parameter for polling updates.
    """
    return await VolunteerService.get_volunteer_scans(
        session=db,
        session_id=volunteer.session_id,
        student_id=volunteer.student_id,
        since=since,
    )
