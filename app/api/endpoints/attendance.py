"""
Attendance management endpoints.
Allows presidents to create QR windows and students to scan QR codes.
"""
from typing import Annotated
from fastapi import APIRouter, Depends, status, Request
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.dependencies.core import get_session
from app.api.dependencies.auth import get_student_profile
from app.api.dependencies.attendance import (
    get_session_for_president,
    get_window_for_president,
    get_activity_for_registered_student
)
from app.models.student import Student
from app.models.activity import Activity
from app.models.activity_session import ActivitySession
from app.models.attendance_window import AttendanceWindow
from app.services.attendance_service import AttendanceService
from app.schemas.attendance import (
    AttendanceWindowCreateRequest,
    AttendanceWindowResponse,
    QRScanRequest,
    QRScanSuccessResponse,
    AttendanceProgressResponse
)


router = APIRouter()


# ==================== President Endpoints ====================

@router.post(
    "/sessions/{session_id}/windows",
    response_model=AttendanceWindowResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create attendance window"
)
async def create_attendance_window(
    activity_session: Annotated[ActivitySession, Depends(get_session_for_president)],
    request: AttendanceWindowCreateRequest,
    db: Annotated[AsyncSession, Depends(get_session)]
):
    """
    Create an attendance window for a session.
    
    **Permission**: President of the organization that owns this activity
    
    **Modes**:
    - **Live**: Set `is_live=true` and `duration_minutes` (creates window starting now)
    - **Scheduled**: Provide `opens_at` and `closes_at` (for future windows)
    
    The QR token is automatically generated and included in the response.
    Display the QR code on a projector for students to scan.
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
    "/windows/{window_id}/close",
    response_model=AttendanceWindowResponse,
    summary="Close window early"
)
async def close_window(
    window: Annotated[AttendanceWindow, Depends(get_window_for_president)],
    db: Annotated[AsyncSession, Depends(get_session)]
):
    """
    Manually close an attendance window (stop accepting scans).
    
    **Permission**: President of the organization that owns this activity
    
    Use this to end a window early. The window will no longer accept scans
    even if the time hasn't expired yet.
    """
    assert window.id is not None, "Window must have an ID"
    
    updated_window = await AttendanceService.deactivate_window(
        session=db,
        window_id=window.id
    )
    return updated_window


# ==================== Student Endpoints ====================

@router.post(
    "/scan",
    response_model=QRScanSuccessResponse,
    summary="Scan QR code",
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


@router.get(
    "/activities/{activity_id}/progress",
    response_model=AttendanceProgressResponse,
    summary="View attendance progress"
)
async def get_attendance_progress(
    activity: Annotated[Activity, Depends(get_activity_for_registered_student)],
    student: Annotated[Student, Depends(get_student_profile)],
    db: Annotated[AsyncSession, Depends(get_session)]
):
    """
    View your attendance progress for an activity.
    
    **Permission**: Student registered for this activity
    
    Shows:
    - Per-session attendance (windows attended vs total)
    - Per-window scan status with timestamps
    - Overall summary (completed sessions, total windows attended)
    """
    assert student.id is not None, "Student must have an ID"
    assert activity.id is not None, "Activity must have an ID"
    
    progress = await AttendanceService.get_student_attendance_progress(
        session=db,
        student_id=student.id,
        activity_id=activity.id
    )
    
    return AttendanceProgressResponse(**progress)
