"""
Attendance management endpoints.
Allows presidents to create QR windows and students to scan QR codes.
"""
from typing import Annotated
from unittest import result
from fastapi import APIRouter, Depends, status, Request, Query
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.dependencies.core import get_session
from app.api.dependencies.auth import get_student_profile
from app.api.dependencies.attendance import (
    get_session_for_president,
    get_window_for_president,
    get_activity_for_registered_student,
    get_window_with_activity_verification,
    get_session_with_activity_verification
)
from app.models.student import Student
from app.models.activity import Activity
from app.models.activity_session import ActivitySession
from app.models.attendance_window import AttendanceWindow
from app.services.attendance_service import AttendanceService
from app.schemas.attendance import (
    AttendanceWindowCreateRequest,
    AttendanceWindowResponse,
    DeleteWindowResponse,
    ExtendWindowRequest,
    QRScanRequest,
    QRScanSuccessResponse,
    AttendanceProgressResponse,
    AttendanceEligibilityResponse,
    AttendanceMarkRequest,
    AttendanceMarkResponse,
    WindowAttendanceStatsResponse,
    SessionAttendanceStatsResponse
)


router = APIRouter()


# ==================== President Endpoints ====================

@router.post(
    "/sessions/{session_id}/windows",
    response_model=AttendanceWindowResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create attendance window",
    responses={
        400: {"description": "Window outside session time boundaries or invalid timing"},
        409: {"description": "Window overlaps with existing windows"}
    }
)
async def create_attendance_window(
    activity_session: Annotated[ActivitySession, Depends(get_session_for_president)],
    request: AttendanceWindowCreateRequest,
    db: Annotated[AsyncSession, Depends(get_session)],
):
    """
    Create an attendance window for a session.
    
    **Permission**: President of the organization that owns this activity
    
    **Modes**:
    - **Live**: Set `is_live=true` and `duration_minutes` (creates window starting now)
    - **Scheduled**: Provide `opens_at` and `closes_at` (for future windows)
    
    **Guardrails** 🛡️:
    - Attendance windows must fall **completely within** the session time boundaries
    - Cannot start more than **20 minutes** before session start time
    - Cannot end after session end time
    - Cannot overlap with existing windows in the same session
    
    **Example Session Times**: If session is 09:00 AM - 05:00 PM
    - ✅ Valid: 09:30 AM - 10:00 AM
    - ❌ Invalid: 08:30 AM - 09:30 AM (starts before session)
    - ❌ Invalid: 04:30 PM - 05:30 PM (ends after session)
    
    **Error Responses**:
    - `400 Bad Request`: Window times fall outside session boundaries or invalid timing
    - `409 Conflict`: Window overlaps with existing windows in the same session
    
    For walk-in activities, choose VOLUNTEER so assigned volunteers can display rotating QR codes.
    Static attendance windows return a QR token suitable for projection.
    """
    assert activity_session.id is not None, "Session must have an ID"
    
    window = await AttendanceService.create_window(
        session=db,
        session_id=activity_session.id,
        request=request
    )
    return window


@router.get(
    "/sessions/{session_id}/windows",
    response_model=list[AttendanceWindowResponse],
    summary="List session windows"
)
async def list_session_windows(
    activity_session: Annotated[ActivitySession, Depends(get_session_for_president)],
    db: Annotated[AsyncSession, Depends(get_session)]
):
    """
    Get all attendance windows for a session.
    
    **Permission**: President of the organization that owns this activity
    
    Returns windows ordered by window_number.
    """
    assert activity_session.id is not None, "Session must have an ID"
    
    windows = await AttendanceService.get_session_windows(
        session=db,
        session_id=activity_session.id
    )
    return windows


@router.get(
    "/windows/{window_id}",
    response_model=AttendanceWindowResponse,
    summary="Get window details"
)
async def get_window(
    window: Annotated[AttendanceWindow, Depends(get_window_for_president)],
):
    """
    Get details of a specific attendance window.
    
    **Permission**: President of the organization that owns this activity
    
    Use this to retrieve the QR token for display.
    """
    return window


@router.post(
    "/windows/{window_id}/deactivate",
    response_model=AttendanceWindowResponse,
    summary="Deactivate attendance window"
)
async def deactivate_window(
    window: Annotated[AttendanceWindow, Depends(get_window_for_president)],
    db: Annotated[AsyncSession, Depends(get_session)]
):
    """
    Deactivate an attendance window (stop accepting scans).
    
    **Permission**: President of the organization that owns this activity
    
    Sets `is_active = false`. The window will no longer accept scans,
    but all data is preserved. Can be reactivated later.
    """
    assert window.id is not None, "Window must have an ID"
    
    updated_window = await AttendanceService.deactivate_window(
        session=db,
        window_id=window.id
    )
    return updated_window


@router.post(
    "/windows/{window_id}/activate",
    response_model=AttendanceWindowResponse,
    summary="Activate attendance window"
)
async def activate_window(
    window: Annotated[AttendanceWindow, Depends(get_window_for_president)],
    db: Annotated[AsyncSession, Depends(get_session)]
):
    """
    Activate an attendance window (allow scans).
    
    **Permission**: President of the organization that owns this activity
    
    Sets `is_active = true`. Students can scan QR codes again.
    Use this to reopen a previously closed window.
    """
    assert window.id is not None, "Window must have an ID"
    
    updated_window = await AttendanceService.activate_window(
        session=db,
        window_id=window.id
    )
    return updated_window


@router.post(
    "/windows/{window_id}/extend",
    response_model=AttendanceWindowResponse,
    summary="Extend window closing time"
)
async def extend_window(
    window: Annotated[AttendanceWindow, Depends(get_window_for_president)],
    request: "ExtendWindowRequest",
    db: Annotated[AsyncSession, Depends(get_session)]
):
    """
    Extend a window's closing time by adding minutes.
    
    **Permission**: President of the organization that owns this activity
    
    Adds the specified minutes to `closes_at`. Useful when you need
    more time for students to scan QR codes.
    
    **Example**: If window closes at 9:30 AM and you add 15 minutes,
    it will now close at 9:45 AM.
    """
    assert window.id is not None, "Window must have an ID"
    
    updated_window = await AttendanceService.extend_window(
        session=db,
        window_id=window.id,
        additional_minutes=request.additional_minutes
    )
    return updated_window


@router.delete(
    "/windows/{window_id}",
    response_model=DeleteWindowResponse,
    summary="Delete attendance window"
)
async def delete_window(
    window: Annotated[AttendanceWindow, Depends(get_window_for_president)],
    db: Annotated[AsyncSession, Depends(get_session)]
):
    """
    Delete an attendance window and all related records.
    
    **Permission**: President of the organization that owns this activity
    
    **Cascading deletes**:
    - All student attendance checks for this window
    - All volunteer scan logs for this window
    
    **Warning**: This action cannot be undone. Use carefully.
    """
    assert window.id is not None, "Window must have an ID"
    
    result = await AttendanceService.delete_window(
        session=db,
        window_id=window.id
    )
    return result


@router.get(
    "/activities/{activity_id}/windows/{window_id}/stats",
    response_model=WindowAttendanceStatsResponse,
    summary="Get window attendance statistics"
)
async def get_window_attendance_stats(
    activity_id: int,
    window_id: int,
    window: Annotated[AttendanceWindow, Depends(get_window_with_activity_verification)],
    db: Annotated[AsyncSession, Depends(get_session)]
):
    """
    Get attendance statistics for a specific window.
    
    **Permission**: President of the organization that owns this activity
    
    Shows:
    - All registered students for the activity
    - Who has scanned this window and who hasn't
    - Window timing and status (active/expired)
    - Total counts for the window

    Walk-in reports list verified attendees for the selected window.
    
    Frontend can filter, search, and sort the student list as needed.
    """
    return await AttendanceService.get_window_attendance_stats(
        session=db,
        activity_id=activity_id,
        window_id=window_id
    )


@router.get(
    "/activities/{activity_id}/sessions/{session_id}/stats",
    response_model=SessionAttendanceStatsResponse,
    summary="Get session attendance statistics"
)
async def get_session_attendance_stats(
    activity_id: int,
    session_id: int,
    activity_session: Annotated[ActivitySession, Depends(get_session_with_activity_verification)],
    db: Annotated[AsyncSession, Depends(get_session)]
):
    """
    Get attendance statistics for a session.
    
    **Permission**: President of the organization that owns this activity
    
    Shows:
    - Session overview (date, location, timing)
    - Per-window counts and, for advance registrations, scan percentages
    - Completion statistics once the session ends for walk-ins
    - Per-student progress by ID for walk-ins
    
    Use this for session overview before drilling into window-level details.
    """
    return await AttendanceService.get_session_attendance_stats(
        session=db,
        activity_id=activity_id,
        session_id=session_id
    )


# ==================== Mobile App Endpoints (Signed Token) ====================

@router.get(
    "/check",
    response_model=AttendanceEligibilityResponse,
    summary="Check attendance eligibility"
)
async def check_attendance_eligibility(
    token: Annotated[str, Query(..., min_length=1, description="Signed QR token or rotating volunteer token")],
    student: Annotated[Student, Depends(get_student_profile)],
    db: Annotated[AsyncSession, Depends(get_session)],
    window_id: Annotated[int | None, Query(gt=0, description="Window ID from the rotating QR")] = None,
    volunteer_id: Annotated[int | None, Query(gt=0, description="Volunteer student ID from the rotating QR")] = None,
):
    """
    Check if student can mark attendance for a given QR token.
    
    **Permission**: Any authenticated student
    
    **Mobile App Flow**:
    1. User scans QR code → Deep link opens app
    2. App calls this endpoint to check eligibility
    3. Based on `status` in response, app shows:
       - `status="ready"` → Show "Mark Attendance" button
       - `status="completed"` → Show success state with `marked_at` timestamp
       - Other statuses → Show error `message`
    
    **Response Status Values**:
    - `ready`: Can mark attendance now
    - `completed`: Already marked for this window (includes `marked_at`)
    - `window_closed`: Attendance window has ended
    - `window_not_open`: Window hasn't started yet
    - `not_enrolled`: Student not registered for activity
    - `invalid_token`: QR code is invalid or expired
    
    **Note**: This endpoint never throws HTTP errors for business logic.
    All states are returned in the response body for easier frontend handling.
    """
    assert student.id is not None, "Student must have an ID"
    if window_id is not None and volunteer_id is not None:
        return await AttendanceService.check_volunteer_eligibility(db, token, student.id, window_id, volunteer_id)
    if window_id is not None or volunteer_id is not None:
        return AttendanceEligibilityResponse(status="invalid_token", message="Both QR identifiers are required.")

    return await AttendanceService.check_eligibility(
        session=db,
        token=token,
        student_id=student.id
    )


@router.post(
    "/mark",
    response_model=AttendanceMarkResponse,
    summary="Mark attendance",
    responses={
        400: {"description": "Window closed or QR expired"},
        403: {"description": "Not registered for activity"},
        409: {"description": "Already marked for this window"}
    }
)
async def mark_attendance(
    request: AttendanceMarkRequest,
    http_request: Request,
    student: Annotated[Student, Depends(get_student_profile)],
    db: Annotated[AsyncSession, Depends(get_session)]
):
    """
    Mark attendance after solving the math puzzle.
    
    **Permission**: Any authenticated student
    
    **Mobile App Flow**:
    1. User passes eligibility check (GET /check)
    2. User solves math puzzle on frontend
    3. App calls this endpoint to mark attendance
    4. On success, show celebration animation
    
    **Validation**:
    - Token must be valid (not expired, correct signature)
    - Advance registration is required for registered-entry activities
    - The first verified walk-in check-in creates an activity participation record
    - Window must be active and within time range
    - Student must not have already marked this window
    
    **Error Responses**:
    - `400 Bad Request`: Window closed or token expired
    - `403 Forbidden`: Not registered for this activity
    - `409 Conflict`: Already marked for this window
    """
    assert student.id is not None, "Student must have an ID"
    
    # Extract device info for audit trail
    user_agent = http_request.headers.get("user-agent")
    
    # Check if this is volunteer mode
    if request.type == "volunteer":
        return await AttendanceService.mark_attendance_volunteer(
            session=db,
            window_id=request.window_id,  # type: ignore[arg-type]
            volunteer_id=request.volunteer_id,  # type: ignore[arg-type]
            token=request.token,
            student_id=student.id,
            device_info=user_agent
        )
    
    # Standard mode
    return await AttendanceService.mark_attendance_with_token(
        session=db,
        token=request.token,
        student_id=student.id,
        device_info=user_agent
    )


# ==================== Legacy Student Endpoints ====================

@router.post(
    "/scan",
    response_model=QRScanSuccessResponse,
    summary="Scan QR code (Legacy)",
    deprecated=True,
    responses={
        400: {"description": "Window closed or QR expired"},
        403: {"description": "Not registered for activity"},
        404: {"description": "Invalid QR code"},
        409: {"description": "Already scanned this window"}
    }
)
async def scan_qr_code(
    request: QRScanRequest,
    http_request: Request,
    student: Annotated[Student, Depends(get_student_profile)],
    db: Annotated[AsyncSession, Depends(get_session)]
):
    """
    Scan a QR code to record attendance.
    
    **⚠️ DEPRECATED**: Use GET /check + POST /mark instead.
    This endpoint is kept for backward compatibility with old clients.
    
    **Permission**: Any authenticated student
    
    **Validation performed**:
    1. QR token must be valid (404 if not)
    2. Student must be registered for the activity (403 if not)
    3. Window must be active (400 if closed)
    4. Current time must be within window's time range (400 if outside)
    5. Student must not have already scanned this window (409 if duplicate)
    
    **Error Responses**:
    - `400 Bad Request`: Window closed or QR expired
    - `403 Forbidden`: Not registered for this activity
    - `404 Not Found`: Invalid QR code
    - `409 Conflict`: Already scanned this window
    """
    # Extract device info for audit trail
    user_agent = http_request.headers.get("user-agent")
    
    assert student.id is not None, "Student must have an ID"
    
    # Service raises appropriate exceptions on failure
    attendance_check = await AttendanceService.validate_and_record_scan(
        session=db,
        student_id=student.id,
        request=request,
        device_info=user_agent
    )
    
    return QRScanSuccessResponse(
        message="Attendance recorded successfully!",
        attendance_check_id=attendance_check.id
    )
