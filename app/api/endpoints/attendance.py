"""
Attendance management endpoints.
Allows presidents to create QR windows and students to scan QR codes.
"""
from typing import Annotated
from fastapi import APIRouter, Depends, HTTPException, status, Request
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.database import get_session
from app.api.dependencies.auth import get_current_user, require_student
from app.models.user import User
from app.models.enums import UserType
from app.services.attendance_service import AttendanceService
from app.schemas.attendance import (
    AttendanceWindowCreateRequest,
    AttendanceWindowResponse,
    QRScanRequest,
    QRScanResponse
)
from app.exceptions import ValidationError, NotFoundError


router = APIRouter()


@router.post("/sessions/{session_id}/windows", response_model=AttendanceWindowResponse, status_code=status.HTTP_201_CREATED)
async def create_attendance_window(
    session_id: str,
    request: AttendanceWindowCreateRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)]
):
    """
    Create an attendance window for a session.
    
    **Permission**: President or Admin
    
    **Modes**:
    1. **Scheduled**: Provide `opens_at` and `closes_at`
    2. **Live**: Set `is_live=true` and provide `duration_minutes` (creates window starting now)
    
    **Example (Live)**:
    ```json
    {
      "is_live": true,
      "duration_minutes": 10
    }
    ```
    
    **Example (Scheduled)**:
    ```json
    {
      "opens_at": "2025-01-20T09:00:00",
      "closes_at": "2025-01-20T09:30:00",
      "is_live": false
    }
    ```
    """
    # TODO: Add authorization check - verify user is president of the organization
    # that owns the activity containing this session
    
    try:
        window = await AttendanceService.create_window(
            session=session,
            session_id=session_id,
            request=request
        )
        return window
    except NotFoundError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
    except ValidationError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.post("/scan", response_model=QRScanResponse)
async def scan_qr_code(
    request: QRScanRequest,
    http_request: Request,
    current_user: Annotated[User, Depends(require_student)],
    session: Annotated[AsyncSession, Depends(get_session)]
):
    """
    Scan a QR code to record attendance.
    
    **Permission**: Student only
    
    **Validation**:
    - QR token must be valid
    - Window must be active
    - Current time must be within window's time range
    - Student must not have already scanned this window (anti-cheat)
    
    **Returns**:
    - Success message if scan is valid
    - Error message if scan is invalid (with reason)
    """
    # Extract IP address and user agent for audit trail
    ip_address = http_request.client.host if http_request.client else None
    user_agent = http_request.headers.get("user-agent")
    
    # Get student ID from current user
    # TODO: Fetch student profile to get student_id
    # For now, using user.id as student_id (needs to be fixed in Phase 4)
    student_id = current_user.id
    
    result = await AttendanceService.validate_and_record_scan(
        session=session,
        student_id=student_id,
        request=request,
        ip_address=ip_address,
        user_agent=user_agent
    )
    
    return result


@router.get("/sessions/{session_id}/windows", response_model=list[AttendanceWindowResponse])
async def get_session_windows(
    session_id: str,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)]
):
    """
    Get all attendance windows for a session.
    
    **Permission**: President or Admin
    
    Useful for viewing the QR windows configured for a session.
    """
    windows = await AttendanceService.get_session_windows(
        session=session,
        session_id=session_id
    )
    return windows


@router.patch("/windows/{window_id}/deactivate", response_model=AttendanceWindowResponse)
async def deactivate_window(
    window_id: str,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)]
):
    """
    Deactivate an attendance window.
    
    **Permission**: President or Admin
    
    Prevents further scans for this window. Useful if the window was created by mistake
    or needs to be closed early.
    """
    # TODO: Add authorization check - verify user is president of the organization
    
    try:
        window = await AttendanceService.deactivate_window(
            session=session,
            window_id=window_id
        )
        return window
    except NotFoundError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
