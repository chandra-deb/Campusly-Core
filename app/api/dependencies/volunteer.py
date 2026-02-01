"""
Volunteer dependencies for FastAPI endpoints.

Provides dependency injection for:
- Verifying volunteer assignment
- Getting session for volunteer operations
"""
from typing import Annotated

from fastapi import Depends
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.dependencies.auth import get_student_profile
from app.api.dependencies.core import get_session
from app.exceptions import NotFoundError, AuthorizationError
from app.models import (
    SessionVolunteer,
    Student,
    ActivitySession,
)


async def get_volunteer_assignment(
    session_id: int,
    student: Annotated[Student, Depends(get_student_profile)],
    db: Annotated[AsyncSession, Depends(get_session)],
) -> SessionVolunteer:
    """
    Verify current user is assigned as volunteer for session.
    
    Use this for volunteer-only endpoints like start_shift, end_shift.
    
    Raises:
        NotFoundError: If not assigned as volunteer
        AuthorizationError: If volunteer is deactivated
    """
    stmt = (
        select(SessionVolunteer)
        .options(
            selectinload(SessionVolunteer.session)
            .selectinload(ActivitySession.activity)
        )
        .where(
            SessionVolunteer.session_id == session_id,
            SessionVolunteer.student_id == student.id,
        )
    )
    result = await db.exec(stmt)
    volunteer = result.first()

    if not volunteer:
        raise NotFoundError("You are not assigned as a volunteer for this session")

    if not volunteer.is_active:
        raise AuthorizationError("Your volunteer status has been deactivated")

    return volunteer


async def get_session_for_volunteer_management(
    session_id: int,
    db: Annotated[AsyncSession, Depends(get_session)],
) -> ActivitySession:
    """
    Get activity session for volunteer management operations.
    
    Note: President auth should be verified separately using existing
    president dependencies.
    """
    stmt = (
        select(ActivitySession)
        .options(selectinload(ActivitySession.activity))
        .where(ActivitySession.id == session_id)
    )
    result = await db.exec(stmt)
    activity_session = result.first()

    if not activity_session:
        raise NotFoundError("Session not found")

    return activity_session
