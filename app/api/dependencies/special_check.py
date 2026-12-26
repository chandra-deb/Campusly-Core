"""
Special Check dependencies.

The volunteer rule (design decision 2): ANY on-shift session volunteer of the
activity can scan special QR codes / mark manually - volunteers keep their
existing per-session assignment, no new assignment list is needed.
"""
from typing import Annotated, Optional

from fastapi import Depends
from sqlalchemy.orm import selectinload
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.dependencies.auth import get_student_profile
from app.api.dependencies.core import get_session
from app.exceptions import AuthorizationError, NotFoundError, ValidationError
from app.models import (
    Activity,
    ActivitySession,
    SessionVolunteer,
    Student,
)
from app.services.activity_cluster_service import resolve_host_id


async def get_activity_special_volunteer(
    activity_id: int,
    student: Annotated[Student, Depends(get_student_profile)],
    db: Annotated[AsyncSession, Depends(get_session)],
) -> tuple[Activity, SessionVolunteer]:
    """
    Verify the current student is an ON-SHIFT volunteer for the activity (or its Host cluster).
    """
    activity = await db.get(Activity, activity_id)
    if not activity:
        raise NotFoundError(f"Activity with id {activity_id} not found")

    host_id = resolve_host_id(activity)
    stmt = (
        select(SessionVolunteer)
        .options(selectinload(SessionVolunteer.session))
        .join(ActivitySession, SessionVolunteer.session_id == ActivitySession.id)  # type: ignore
        .where(ActivitySession.activity_id == host_id)
        .where(SessionVolunteer.student_id == student.id)
    )
    assignments = (await db.exec(stmt)).all()

    if not assignments:
        raise NotFoundError(
            "You are not assigned as a volunteer for this activity"
        )

    if all(not assignment.is_active for assignment in assignments):
        raise AuthorizationError("Your volunteer status has been deactivated")

    on_shift: Optional[SessionVolunteer] = next(
        (a for a in assignments if a.is_active and a.is_on_shift), None
    )
    if not on_shift:
        raise ValidationError(
            "Start your shift for one of this activity's sessions before "
            "scanning special QR codes"
        )

    return activity, on_shift
