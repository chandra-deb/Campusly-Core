"""
Attendance & volunteer dependencies for V3 PermissionService checking.
Supports additive-union `reviewer_emails` where specified by `core-org-powers-v3.md` §7.
"""
from typing import Annotated, Sequence
from fastapi import Depends
from sqlalchemy.orm import selectinload
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.dependencies.activities import is_activity_reviewer
from app.api.dependencies.core import get_session
from app.api.dependencies.auth import get_current_user, get_student_profile
from app.models.user import User
from app.models.student import Student
from app.models.activity import Activity
from app.models.activity_session import ActivitySession
from app.models.attendance_window import AttendanceWindow
from app.models.activity_registration import ActivityRegistration
from app.models.enums import RegistrationStatus
from app.exceptions import AuthorizationError, NotFoundError
from app.services.activity_cluster_service import (
    get_session_eligible_activity_ids,
    resolve_host_id,
)
from app.services.permission_service import (
    POWER_ATTENDANCE_MANAGE,
    POWER_ATTENDANCE_READ_STATS,
    POWER_VOLUNTEER_MANAGE,
    PermissionService,
)


async def _authorize_activity_for_powers(
    db: AsyncSession,
    current_user: User,
    activity: Activity,
    powers: Sequence[str],
    *,
    allow_reviewer: bool,
    message: str,
) -> None:
    for power in powers:
        if await PermissionService.can(db, current_user, power, resource=activity):
            return
    if allow_reviewer and is_activity_reviewer(current_user, activity):
        return
    raise AuthorizationError(message)


async def _get_session_with_powers(
    session_id: int,
    current_user: User,
    db: AsyncSession,
    powers: Sequence[str],
    *,
    allow_reviewer: bool,
    message: str,
) -> ActivitySession:
    activity_session = await db.get(ActivitySession, session_id)
    if not activity_session:
        raise NotFoundError(f"Session with id {session_id} not found")

    activity = await db.get(Activity, activity_session.activity_id)
    if not activity:
        raise NotFoundError(f"Activity not found for session {session_id}")

    await _authorize_activity_for_powers(
        db,
        current_user,
        activity,
        powers,
        allow_reviewer=allow_reviewer,
        message=message,
    )
    return activity_session


async def _get_window_with_powers(
    window_id: int,
    current_user: User,
    db: AsyncSession,
    powers: Sequence[str],
    *,
    allow_reviewer: bool,
    message: str,
) -> AttendanceWindow:
    window = await db.get(AttendanceWindow, window_id)
    if not window:
        raise NotFoundError(f"Window with id {window_id} not found")

    activity_session = await db.get(ActivitySession, window.session_id)
    if not activity_session:
        raise NotFoundError(f"Session not found for window {window_id}")

    activity = await db.get(Activity, activity_session.activity_id)
    if not activity:
        raise NotFoundError(f"Activity not found for window {window_id}")

    await _authorize_activity_for_powers(
        db,
        current_user,
        activity,
        powers,
        allow_reviewer=allow_reviewer,
        message=message,
    )
    return window


async def get_session_for_attendance_manage(
    session_id: int,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_session)],
) -> ActivitySession:
    """Require `attendance.manage` on session's activity OR `reviewer_emails`."""
    return await _get_session_with_powers(
        session_id,
        current_user,
        db,
        (POWER_ATTENDANCE_MANAGE,),
        allow_reviewer=True,
        message="You do not have permission to manage attendance windows for this session.",
    )


async def get_session_for_attendance_read(
    session_id: int,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_session)],
) -> ActivitySession:
    """Require `attendance.manage` or `attendance.read_stats` on session's activity OR `reviewer_emails`."""
    return await _get_session_with_powers(
        session_id,
        current_user,
        db,
        (POWER_ATTENDANCE_MANAGE, POWER_ATTENDANCE_READ_STATS),
        allow_reviewer=True,
        message="You do not have permission to view attendance windows for this session.",
    )


async def get_window_for_attendance_manage(
    window_id: int,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_session)],
) -> AttendanceWindow:
    """Require `attendance.manage` on window's activity OR `reviewer_emails`."""
    return await _get_window_with_powers(
        window_id,
        current_user,
        db,
        (POWER_ATTENDANCE_MANAGE,),
        allow_reviewer=True,
        message="You do not have permission to manage this attendance window.",
    )


async def get_window_for_attendance_read(
    window_id: int,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_session)],
) -> AttendanceWindow:
    """Require `attendance.manage` or `attendance.read_stats` on window's activity OR `reviewer_emails`."""
    return await _get_window_with_powers(
        window_id,
        current_user,
        db,
        (POWER_ATTENDANCE_MANAGE, POWER_ATTENDANCE_READ_STATS),
        allow_reviewer=True,
        message="You do not have permission to view this attendance window.",
    )


async def get_session_for_volunteer_manage(
    session_id: int,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_session)],
) -> ActivitySession:
    """Require `volunteer.manage` on session's activity OR `reviewer_emails`."""
    return await _get_session_with_powers(
        session_id,
        current_user,
        db,
        (POWER_VOLUNTEER_MANAGE,),
        allow_reviewer=True,
        message="You do not have permission to manage volunteers for this session.",
    )


async def get_session_for_volunteer_read(
    session_id: int,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_session)],
) -> ActivitySession:
    """Require `volunteer.manage` or `attendance.read_stats` on session's activity OR `reviewer_emails`."""
    return await _get_session_with_powers(
        session_id,
        current_user,
        db,
        (POWER_VOLUNTEER_MANAGE, POWER_ATTENDANCE_READ_STATS),
        allow_reviewer=True,
        message="You do not have permission to view volunteers for this session.",
    )


async def get_session_for_president(
    session_id: int,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_session)],
) -> ActivitySession:
    """Backward-compatible alias delegating to `get_session_for_attendance_manage`."""
    return await get_session_for_attendance_manage(session_id, current_user, db)


async def get_window_for_president(
    window_id: int,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_session)],
) -> AttendanceWindow:
    """Backward-compatible alias delegating to `get_window_for_attendance_manage`."""
    return await get_window_for_attendance_manage(window_id, current_user, db)


async def get_session_with_activity_verification(
    activity_id: int,
    session_id: int,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_session)],
) -> ActivitySession:
    """
    Fetch an ActivitySession, verify it belongs to `activity_id`, and require
    `attendance.read_stats` via PermissionService (no `reviewer_emails` bypass).
    """
    activity_session = await db.get(ActivitySession, session_id)
    if not activity_session:
        raise NotFoundError(f"Session with id {session_id} not found")

    activity = await db.get(Activity, activity_id)
    if not activity:
        raise NotFoundError(f"Activity with id {activity_id} not found")

    if activity_session.activity_id != resolve_host_id(activity):
        raise NotFoundError(
            f"Session {session_id} does not belong to activity {activity_id}"
        )
    if activity.parent_activity_id is not None:
        eligible_ids = await get_session_eligible_activity_ids(db, activity_session)
        if activity.id not in eligible_ids:
            raise NotFoundError(
                f"Session {session_id} is not eligible for role activity {activity_id}"
            )

    await PermissionService.require(
        db,
        current_user,
        POWER_ATTENDANCE_READ_STATS,
        resource=activity,
        message="You do not have permission to access this session's statistics.",
    )
    return activity_session


async def get_activity_for_registered_student(
    activity_id: int,
    student: Annotated[Student, Depends(get_student_profile)],
    db: Annotated[AsyncSession, Depends(get_session)],
) -> Activity:
    """
    Fetch an Activity and verify the current student is registered for it.
    """
    from app.services.team_registration_service import ensure_team_registration_current
    await ensure_team_registration_current(db, activity_id)
    activity = await db.get(Activity, activity_id)
    if not activity:
        raise NotFoundError(f"Activity with id {activity_id} not found")

    stmt = select(ActivityRegistration).where(
        ActivityRegistration.student_id == student.id,
        ActivityRegistration.activity_id == activity_id,
        ActivityRegistration.status == RegistrationStatus.REGISTERED,
    )
    result = await db.exec(stmt)
    registration = result.first()

    if not registration:
        raise AuthorizationError("You are not registered for this activity.")

    return activity


async def get_window_with_activity_verification(
    activity_id: int,
    window_id: int,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_session)],
) -> AttendanceWindow:
    """
    Fetch an AttendanceWindow, verify it belongs to `activity_id`, and require
    `attendance.read_stats` via PermissionService (no `reviewer_emails` bypass).
    """
    stmt = (
        select(AttendanceWindow)
        .options(
            selectinload(AttendanceWindow.session)
            .selectinload(ActivitySession.activity)
        )
        .where(AttendanceWindow.id == window_id)
    )
    result = await db.exec(stmt)
    window = result.first()

    if not window:
        raise NotFoundError(f"Window with id {window_id} not found")

    activity = await db.get(Activity, activity_id)
    if not activity:
        raise NotFoundError(f"Activity with id {activity_id} not found")

    if window.session.activity_id != resolve_host_id(activity):
        raise NotFoundError(
            f"Window {window_id} does not belong to activity {activity_id}"
        )
    if activity.parent_activity_id is not None:
        eligible_ids = await get_session_eligible_activity_ids(db, window.session)
        if activity.id not in eligible_ids:
            raise NotFoundError(
                f"Window {window_id} is not eligible for role activity {activity_id}"
            )

    await PermissionService.require(
        db,
        current_user,
        POWER_ATTENDANCE_READ_STATS,
        resource=activity,
        message="You do not have permission to access this window's statistics.",
    )
    return window
