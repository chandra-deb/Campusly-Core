"""
Volunteer endpoints for managing session volunteers.

Includes:
- President endpoints for assigning/removing volunteers
- Volunteer endpoints for shift management
"""
from datetime import datetime
from typing import Annotated, Optional

from fastapi import APIRouter, Depends, Header, Query, status, Request
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.dependencies.auth import get_current_user, get_student_profile
from app.api.dependencies.attendance import (
    get_session_for_volunteer_manage,
    get_session_for_volunteer_read,
)
from app.api.dependencies.activities import ActivityPermissionVerifier, get_activity_verifier
from app.api.dependencies.volunteer import get_volunteer_assignment
from app.api.dependencies.core import get_session
from app.exceptions import AuthorizationError
from app.models import User, Student, ActivitySession, SessionVolunteer, Activity
from app.models.enums import UserType
from app.services.permission_service import (
    POWER_ATTENDANCE_READ_STATS,
    POWER_REGISTRATION_REVIEW,
    POWER_VOLUNTEER_MANAGE,
    PermissionService,
)
from app.schemas.volunteer import (
    AssignVolunteersRequest,
    AssignVolunteersResponse,
    VolunteerListResponse,
    RemoveVolunteerResponse,
    StartShiftResponse,
    EndShiftResponse,
    VolunteerScansListResponse,
    VolunteerShiftStatusResponse,
    SessionVolunteerStatsResponse,
    ActivityVolunteerSummaryResponse,
    TimeSyncInfo,
    TimeSyncCheckRequest,
    StudentSearchResponse,
)
from app.schemas.attendance import (
    AttendanceMarkResponse,
    ManualMarkRequest,
)
from app.services.volunteer_service import VolunteerService
from app.services.attendance_service import AttendanceService
from app.utils.volunteer_token import check_time_sync


router = APIRouter(prefix="/sessions", tags=["Volunteers"])

# Separate router for student search (not under /sessions prefix)
student_search_router = APIRouter(tags=["Volunteers"])


# ==================== Student Search (for volunteer assignment) ====================

@student_search_router.get(
    "/students/search",
    response_model=StudentSearchResponse,
    summary="Search students for volunteer assignment",
)
async def search_students(
    q: Annotated[str, Query(min_length=2, description="Search query (name or student ID)")],
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_session)],
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
):
    """
    Search students by name or university student ID.
    
    Requires `volunteer.manage`, `registration.review`, or `can_manage_org_members`
    in at least one active organization (or platform `ADMIN`).
    """
    if current_user.user_type != UserType.ADMIN:
        authorized_orgs = await PermissionService.list_authorized_organizations(
            db, current_user
        )
        allowed = any(
            o.can_manage_members
            or POWER_VOLUNTEER_MANAGE in o.powers
            or POWER_REGISTRATION_REVIEW in o.powers
            for o in authorized_orgs
        )
        if not allowed:
            raise AuthorizationError(
                "Student search requires volunteer.manage, registration.review, or org member management permission."
            )

    return await VolunteerService.search_students(
        session=db,
        query=q,
        limit=limit,
    )


# ==================== President Endpoints ====================

@router.post(
    "/{session_id}/volunteers",
    response_model=AssignVolunteersResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Assign volunteers to session",
)
async def assign_volunteers(
    activity_session: Annotated[ActivitySession, Depends(get_session_for_volunteer_manage)],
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
    activity_session: Annotated[ActivitySession, Depends(get_session_for_volunteer_read)],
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
    activity_session: Annotated[ActivitySession, Depends(get_session_for_volunteer_manage)],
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


# ==================== President Analytics Endpoints (Phase 3) ====================

@router.get(
    "/{session_id}/volunteers/stats",
    response_model=SessionVolunteerStatsResponse,
    summary="Get volunteer statistics for session",
)
async def get_session_volunteer_stats(
    activity_session: Annotated[ActivitySession, Depends(get_session_for_volunteer_read)],
    db: Annotated[AsyncSession, Depends(get_session)],
):
    """
    Get volunteer performance statistics for a session.
    
    **President only.** Returns per-volunteer stats including:
    - Scan counts
    - First/last scan timestamps
    - Windows worked
    
    Use this post-event to review volunteer performance.
    """
    assert activity_session.id is not None
    return await VolunteerService.get_session_volunteer_stats(
        session=db,
        session_id=activity_session.id,
    )


# Activity-level summary uses a separate router prefix
activity_router = APIRouter(prefix="/activities", tags=["Volunteers"])


@activity_router.get(
    "/{activity_id}/volunteers/summary",
    response_model=ActivityVolunteerSummaryResponse,
    summary="Get activity-wide volunteer summary",
)
async def get_activity_volunteer_summary(
    activity_id: int,
    verifier: Annotated[ActivityPermissionVerifier, Depends(get_activity_verifier)],
    db: Annotated[AsyncSession, Depends(get_session)],
):
    """
    Get activity-wide volunteer summary across all sessions.
    
    **President only.** Returns per-session summaries with:
    - Volunteer count per session
    - Total scans per session
    - Aggregated totals across all sessions
    
    Use this for activity-wide analytics.
    """
    await verifier.verify_any_power(
        activity_id,
        (POWER_VOLUNTEER_MANAGE, POWER_ATTENDANCE_READ_STATS),
    )
    
    return await VolunteerService.get_activity_volunteer_summary(
        session=db,
        activity_id=activity_id,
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
    summary="Poll your recent scans",
)
async def get_my_scans(
    volunteer: Annotated[SessionVolunteer, Depends(get_volunteer_assignment)],
    db: Annotated[AsyncSession, Depends(get_session)],
    window_id: Annotated[int, Query(
        description="Window ID to filter scans for"
    )],
    since: Annotated[Optional[datetime], Query(
        description="Get scans after this timestamp. Use `server_time` from previous response."
    )] = None,
    limit: Annotated[int, Query(
        ge=1, le=100,
        description="Maximum scans to return (default 50)"
    )] = 50,
):
    """
    Poll for your recent scans for a specific attendance window.
    
    **Polling Strategy** (recommended 3-second interval):
    1. First call: No `since` param → returns all scans for the selected window
    2. Subsequent calls: Pass `server_time` from previous response as `since`
    3. Only new scans are returned, keeping bandwidth minimal
    
    **Example Flow**:
    ```
    GET /sessions/123/volunteer/scans?window_id=456
    → { scans: [...], server_time: "2026-01-20T10:00:00Z" }
    
    (3 seconds later)
    GET /sessions/123/volunteer/scans?window_id=456&since=2026-01-20T10:00:00Z
    → { scans: [only_new_scans], server_time: "2026-01-20T10:00:03Z" }
    ```
    """
    return await VolunteerService.get_volunteer_scans(
        session=db,
        session_id=volunteer.session_id,
        student_id=volunteer.student_id,
        window_id=window_id,
        since=since,
        limit=limit,
    )


@router.get(
    "/{session_id}/volunteer/status",
    response_model=VolunteerShiftStatusResponse,
    summary="Get your shift status",
)
async def get_shift_status(
    volunteer: Annotated[SessionVolunteer, Depends(get_volunteer_assignment)],
    db: Annotated[AsyncSession, Depends(get_session)],
):
    """
    Get your current shift status and statistics.
    
    Returns:
    - Whether you're currently on shift
    - How long your shift has been active
    - Total scans during this shift
    - Scans in the last minute (useful for rate monitoring)
    - Number of active attendance windows
    
    This endpoint can be polled less frequently than `/scans` (e.g., every 10-30 seconds)
    to update UI shift indicators.
    """
    return await VolunteerService.get_shift_status(
        session=db,
        session_id=volunteer.session_id,
        student_id=volunteer.student_id,
    )


# ==================== Manual Attendance Entry ====================

@router.get(
    "/{session_id}/volunteer/registered-students",
    response_model=StudentSearchResponse,
    summary="Find students for manual attendance marking",
)
async def search_registered_students(
    volunteer: Annotated[SessionVolunteer, Depends(get_volunteer_assignment)],
    db: Annotated[AsyncSession, Depends(get_session)],
    q: Annotated[str, Query(min_length=2, description="Student number or name")],
    limit: Annotated[int, Query(ge=1, le=50, description="Maximum results (default 20)")] = 20,
):
    """
    Assigned volunteers can search by name or university student number.
    During an open walk-in window, results include students who have not checked
    in yet. Other activities search the existing registration roster.
    """
    return await VolunteerService.search_registered_students(
        session=db,
        activity_id=volunteer.session.activity_id,
        query=q,
        limit=limit,
        attendance_session=volunteer.session,
    )


@router.post(
    "/{session_id}/volunteer/windows/{window_id}/mark-manual",
    response_model=AttendanceMarkResponse,
    summary="Manually mark attendance for a student",
    responses={
        400: {"description": "Window closed or outside its time range"},
        403: {"description": "Volunteer or student is not eligible to mark this attendance"},
        404: {"description": "Window, session, or student not found"},
        409: {"description": "Student already marked for this window"},
    }
)
async def mark_attendance_manual(
    window_id: int,
    request: ManualMarkRequest,
    http_request: Request,
    volunteer: Annotated[SessionVolunteer, Depends(get_volunteer_assignment)],
    db: Annotated[AsyncSession, Depends(get_session)],
):
    """
    Manually mark attendance for a student (volunteer only).

    Use this when a student cannot scan the QR code themselves (dead phone,
    failed camera, no network). The volunteer types the student's university
    ID, searches above, then marks the window for them.

    **Validation** (mirrors volunteer QR scanning):
    - Window must belong to the volunteer's session
    - The first valid mark registers a walk-in student
    - Advance-registration activities require an existing registration
    - Window must be active and within its time range (no grace period)
    - Student must not already be marked for this window

    The record is stored as `VOLUNTEER_VERIFIED` with a scan log entry so it
    is auditable; manual entries carry no `token_interval`.
    """
    assert volunteer.student_id is not None, "Volunteer must have a student ID"

    user_agent = http_request.headers.get("user-agent")

    return await AttendanceService.mark_attendance_manual(
        session=db,
        session_id=volunteer.session_id,
        window_id=window_id,
        volunteer_id=volunteer.student_id,
        student_number=request.student_number,
        device_info=user_agent,
    )


# ==================== Phase 4: Time Sync Check ====================

@router.post(
    "/{session_id}/volunteer/time-check",
    response_model=TimeSyncInfo,
    summary="Check device clock synchronization",
)
async def check_time_synchronization(
    session_id: int,
    request: TimeSyncCheckRequest,
    student: Annotated[Student, Depends(get_student_profile)],
):
    """
    Check if your device clock is synchronized with the server.
    
    **Why this matters:**
    Volunteer QR codes rotate every 20 seconds. If your device clock is off,
    the QR codes you generate may be rejected when students scan them.
    
    **Recommended usage:**
    1. Call this endpoint when starting your shift
    2. If `is_synced` is False, show the `hint` to the user
    3. Optionally call periodically (every few minutes) to detect drift
    
    **Thresholds:**
    - ±15 seconds: Warning (may cause occasional failures)
    - ±30 seconds: Error (QR codes will likely fail)
    
    **Returns:**
    - `server_time`: Current server Unix timestamp (use to calibrate)
    - `drift_seconds`: How far off your clock is (positive = ahead)
    - `is_synced`: True if within acceptable range
    - `warning`/`hint`: User-friendly messages if action needed
    """
    sync_result = check_time_sync(request.client_timestamp)
    return TimeSyncInfo(**sync_result)
