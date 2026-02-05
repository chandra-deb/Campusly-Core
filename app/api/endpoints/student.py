"""
Student-specific endpoints.
Provides endpoints for students to view their own data.
Uses /me prefix for current user's resources.
"""
import logging
from typing import Annotated
from fastapi import APIRouter, Depends, Query
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.dependencies.core import get_session
from app.api.dependencies.auth import get_student_profile
from app.models.student import Student
from app.services.registration_service import RegistrationService
from app.services.volunteer_service import VolunteerService
from app.schemas.registration import MyRegistrationsResponse
from app.schemas.volunteer import VolunteerHomeWindowResponse


logger = logging.getLogger(__name__)


router = APIRouter(prefix="/me", tags=["Student (Me)"])


@router.get(
    "/registrations",
    response_model=MyRegistrationsResponse,
    summary="Get my registrations and waitlist entries"
)
async def get_my_registrations(
    student: Annotated[Student, Depends(get_student_profile)],
    session: Annotated[AsyncSession, Depends(get_session)],
    include_withdrawn: bool = Query(
        False,
        description="Include withdrawn and cancelled registrations"
    )
):
    """
    Get the current student's registrations and waitlist entries.
    
    **Permission**: Student only
    
    Returns:
    - **registrations**: List of activity registrations (confirmed)
    - **waitlist_entries**: List of waitlist positions (pending)
    - **total_registered**: Count of active registrations
    - **total_waitlisted**: Count of waitlist entries
    """
    assert student.id is not None, "Student must have an ID"
    
    return await RegistrationService.get_student_registrations(
        session=session,
        student_id=student.id,
        include_withdrawn=include_withdrawn
    )


@router.get(
    "/volunteer-window",
    response_model=VolunteerHomeWindowResponse,
    summary="Get my volunteer window for quick access",
)
async def get_my_volunteer_window(
    student: Annotated[Student, Depends(get_student_profile)],
    session: Annotated[AsyncSession, Depends(get_session)],
):
    """
    Get the current volunteer window (live or upcoming) for the home quick action.

    **Permission**: Student only
    """
    assert student.id is not None, "Student must have an ID"

    response = await VolunteerService.get_volunteer_home_window(
        session=session,
        student_id=student.id,
    )
    print(response)

    return response
