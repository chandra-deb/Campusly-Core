"""
Student-specific endpoints.
Provides endpoints for students to view their own data.
Uses /me prefix for current user's resources.
"""
from typing import Annotated
from fastapi import APIRouter, Depends, Query
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.dependencies.core import get_session
from app.api.dependencies.auth import get_student_profile
from app.models.student import Student
from app.services.registration_service import RegistrationService
from app.schemas.registration import MyRegistrationsResponse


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
