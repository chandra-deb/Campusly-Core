"""
Attendance service - Business logic for QR window management and scanning.
Handles window creation (scheduled and live), QR token generation, and scan validation.
"""
import secrets
from datetime import datetime, timedelta
from typing import Optional
from uuid import uuid4
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models.activity_session import ActivitySession
from app.models.attendance_window import AttendanceWindow
from app.models.attendance_check import AttendanceCheck
from app.models.activity import Activity
from app.schemas.attendance import AttendanceWindowCreateRequest, QRScanRequest
from app.exceptions import ValidationError, NotFoundError


class AttendanceService:
    """Service for managing attendance windows and QR scanning."""
    
    @staticmethod
    def generate_qr_token() -> str:
        """
        Generate a cryptographically secure random QR token.
        
        Returns:
            Secure random token (32 characters hex)
        """
        return secrets.token_urlsafe(32)
    
    @staticmethod
    async def create_window(
        session: AsyncSession,
        session_id: str,
        request: AttendanceWindowCreateRequest
    ) -> AttendanceWindow:
        """
        Create an attendance window for a session.
        Supports both pre-scheduled and live/ad-hoc creation.
        
        Args:
            session: Database session
            session_id: ActivitySession ID
            request: Window creation data
            
        Returns:
            Created AttendanceWindow object
            
        Raises:
            NotFoundError: If session doesn't exist
            ValidationError: If request is invalid
        """
        # Fetch session
        activity_session = await session.get(ActivitySession, session_id)
        if not activity_session:
            raise NotFoundError(f"Session with id {session_id} not found")
        
        # Determine opens_at and closes_at
        if request.is_live:
            # Live window: starts now
            if not request.duration_minutes:
                raise ValidationError("duration_minutes is required for live windows")
            
            opens_at = datetime.utcnow()
            closes_at = opens_at + timedelta(minutes=request.duration_minutes)
        else:
            # Scheduled window
            if not request.opens_at or not request.closes_at:
                raise ValidationError("opens_at and closes_at are required for scheduled windows")
            
            opens_at = request.opens_at
            closes_at = request.closes_at
        
        # Calculate window number (next in sequence)
        stmt = select(AttendanceWindow).where(
            AttendanceWindow.session_id == session_id
        ).order_by(AttendanceWindow.window_number.desc())
        result = await session.exec(stmt)
        last_window = result.first()
        
        next_window_number = 1 if not last_window else last_window.window_number + 1
        
        # Generate unique QR token
        qr_token = AttendanceService.generate_qr_token()
        
        # Create window
        window = AttendanceWindow(
            id=str(uuid4()),
            session_id=session_id,
            window_number=next_window_number,
            qr_token=qr_token,
            opens_at=opens_at,
            closes_at=closes_at,
            is_active=True,
            created_at=datetime.utcnow()
        )
        
        session.add(window)
        await session.commit()
        await session.refresh(window)
        
        return window
    
    @staticmethod
    async def validate_and_record_scan(
        session: AsyncSession,
        student_id: str,
        request: QRScanRequest,
        ip_address: Optional[str] = None,
        user_agent: Optional[str] = None
    ) -> dict:
        """
        Validate a QR scan and record attendance if valid.
        
        Performs the following checks:
        1. QR token exists
        2. Window is active
        3. Current time is within window's time range
        4. Student hasn't already scanned this window (anti-cheat)
        
        Args:
            session: Database session
            student_id: Student ID performing the scan
            request: Scan request with QR token
            ip_address: Optional IP address for audit trail
            user_agent: Optional user agent for audit trail
            
        Returns:
            Dict with success status, message, and optional attendance_check_id
            
        Raises:
            ValidationError: If scan is invalid
        """
        # 1. Find window by QR token
        stmt = select(AttendanceWindow).where(
            AttendanceWindow.qr_token == request.qr_token
        )
        result = await session.exec(stmt)
        window = result.first()
        
        if not window:
            return {
                "success": False,
                "message": "Invalid QR code. Please try again.",
                "attendance_check_id": None
            }
        
        # 2. Check if window is active
        if not window.is_active:
            return {
                "success": False,
                "message": "This attendance window has been deactivated.",
                "attendance_check_id": None,
                "session_number": None,
                "window_number": window.window_number
            }
        
        # 3. Check time validity
        now = datetime.utcnow()
        if now < window.opens_at:
            return {
                "success": False,
                "message": "This QR code is not yet active. Please wait.",
                "attendance_check_id": None,
                "session_number": None,
                "window_number": window.window_number
            }
        
        if now > window.closes_at:
            return {
                "success": False,
                "message": "This QR code has expired. Please contact the organizer.",
                "attendance_check_id": None,
                "session_number": None,
                "window_number": window.window_number
            }
        
        # 4. Check for duplicate scan (anti-cheat)
        stmt = select(AttendanceCheck).where(
            AttendanceCheck.student_id == student_id,
            AttendanceCheck.window_id == window.id
        )
        result = await session.exec(stmt)
        existing_check = result.first()
        
        if existing_check:
            return {
                "success": False,
                "message": "You have already scanned this QR code.",
                "attendance_check_id": existing_check.id,
                "session_number": None,
                "window_number": window.window_number
            }
        
        # Get session info for response
        activity_session = await session.get(ActivitySession, window.session_id)
        
        # All checks passed - Record attendance
        attendance_check = AttendanceCheck(
            id=str(uuid4()),
            student_id=student_id,
            activity_id=activity_session.activity_id if activity_session else "",
            window_id=window.id,
            checked_in_at=datetime.utcnow(),
            is_valid=True,
            scanned_from_ip=ip_address,
            user_agent=user_agent
        )
        
        session.add(attendance_check)
        await session.commit()
        await session.refresh(attendance_check)
        
        return {
            "success": True,
            "message": "Attendance recorded successfully!",
            "attendance_check_id": attendance_check.id,
            "session_number": activity_session.session_number if activity_session else None,
            "window_number": window.window_number
        }
    
    @staticmethod
    async def get_session_windows(
        session: AsyncSession,
        session_id: str
    ) -> list[AttendanceWindow]:
        """
        Get all attendance windows for a session.
        
        Args:
            session: Database session
            session_id: ActivitySession ID
            
        Returns:
            List of AttendanceWindow objects
        """
        stmt = select(AttendanceWindow).where(
            AttendanceWindow.session_id == session_id
        ).order_by(AttendanceWindow.window_number)
        
        result = await session.exec(stmt)
        return list(result.all())
    
    @staticmethod
    async def deactivate_window(
        session: AsyncSession,
        window_id: str
    ) -> AttendanceWindow:
        """
        Deactivate an attendance window (prevents further scans).
        
        Args:
            session: Database session
            window_id: AttendanceWindow ID
            
        Returns:
            Updated AttendanceWindow object
            
        Raises:
            NotFoundError: If window doesn't exist
        """
        window = await session.get(AttendanceWindow, window_id)
        if not window:
            raise NotFoundError(f"Window with id {window_id} not found")
        
        window.is_active = False
        session.add(window)
        await session.commit()
        await session.refresh(window)
        
        return window
