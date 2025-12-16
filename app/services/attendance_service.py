"""
Attendance service - Business logic for QR window management and scanning.
Handles window creation (scheduled and live), QR token generation, and scan validation.
"""
import secrets
from datetime import datetime, timedelta, timezone
from typing import Optional
from sqlalchemy.exc import IntegrityError
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models.activity_session import ActivitySession
from app.models.attendance_window import AttendanceWindow
from app.models.attendance_check import AttendanceCheck
from app.models.activity_registration import ActivityRegistration
from app.models.enums import RegistrationStatus
from app.schemas.attendance import AttendanceWindowCreateRequest, QRScanRequest, AttendanceCheckResponse
from app.exceptions import ValidationError, NotFoundError, AuthorizationError, ConflictError
from app.utils.datetime_utils import ensure_timezone_aware


class AttendanceService:
    """Service for managing attendance windows and QR scanning."""
    
    @staticmethod
    def generate_qr_token() -> str:
        """
        Generate a cryptographically secure random QR token.
        
        Returns:
            Secure random token (URL-safe, 43 characters)
        """
        return secrets.token_urlsafe(32)
    
    @staticmethod
    async def check_student_registration(
        session: AsyncSession,
        student_id: int,
        activity_id: int
    ) -> bool:
        """
        Check if a student is registered for an activity.
        
        Only checks for REGISTERED status (not WITHDRAWN or CANCELLED).
        
        Args:
            session: Database session
            student_id: Student ID to check
            activity_id: Activity ID to check against
            
        Returns:
            True if student has active registration, False otherwise
        """
        stmt = select(ActivityRegistration).where(
            ActivityRegistration.student_id == student_id,
            ActivityRegistration.activity_id == activity_id,
            ActivityRegistration.status == RegistrationStatus.REGISTERED
        )
        result = await session.exec(stmt)
        registration = result.first()
        return registration is not None
    
    @staticmethod
    async def create_window(
        session: AsyncSession,
        session_id: int,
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
            # Schema guarantees duration_minutes is present for live windows
            assert request.duration_minutes is not None, "duration_minutes must be set for live windows"
            
            opens_at = datetime.now(timezone.utc)
            closes_at = opens_at + timedelta(minutes=request.duration_minutes)
            
            # Validate that current time is within the session date
            if opens_at.date() != activity_session.session_date:
                raise ValidationError(
                    f"Cannot create live window. Current date ({opens_at.date()}) does not match session date ({activity_session.session_date})."
                )
        else:
            # Scheduled window
            # Schema guarantees opens_at and closes_at are present for scheduled windows
            assert request.opens_at is not None, "opens_at must be set for scheduled windows"
            assert request.closes_at is not None, "closes_at must be set for scheduled windows"
            
            opens_at = request.opens_at
            closes_at = request.closes_at
            
            # Validate closes_at is after opens_at
            if closes_at <= opens_at:
                raise ValidationError(
                    f"Window close time ({closes_at}) must be after open time ({opens_at})."
                )
            
            # Validate maximum duration (24 hours)
            max_duration = timedelta(hours=24)
            if closes_at - opens_at > max_duration:
                raise ValidationError(
                    f"Window duration cannot exceed 24 hours. "
                    f"Requested duration: {closes_at - opens_at}"
                )
            
            # Validate that scheduled times are within the session date
            if opens_at.date() != activity_session.session_date:
                raise ValidationError(
                    f"Window start date ({opens_at.date()}) must match session date ({activity_session.session_date})."
                )
            
            if closes_at.date() != activity_session.session_date:
                raise ValidationError(
                    f"Window end date ({closes_at.date()}) must match session date ({activity_session.session_date})."
                )
        
        # Check for overlapping windows in the same session
        # Overlap condition: (StartA < EndB) and (EndA > StartB)
        # This prevents multiple windows from being active simultaneously in the same session
        overlap_stmt = select(AttendanceWindow).where(
            AttendanceWindow.session_id == session_id,
            AttendanceWindow.opens_at < closes_at,
            AttendanceWindow.closes_at > opens_at
        )
        result = await session.exec(overlap_stmt)
        overlapping_window = result.first()
        
        if overlapping_window:
            raise ConflictError(
                f"Cannot create window: overlaps with existing window {overlapping_window.window_number} "
                f"({overlapping_window.opens_at.strftime('%H:%M')} - {overlapping_window.closes_at.strftime('%H:%M')}). "
                f"Windows in the same session cannot overlap in time."
            )

        # Calculate window number (next in sequence)
        stmt = (
            select(AttendanceWindow)
            .where(AttendanceWindow.session_id == session_id)
            .order_by(AttendanceWindow.window_number.desc())  # type: ignore[arg-type]
        )
        result = await session.exec(stmt)
        last_window = result.first()
        
        next_window_number = 1 if not last_window else last_window.window_number + 1
        
        # Generate unique QR token
        qr_token = AttendanceService.generate_qr_token()
        
        # Create window (id is auto-generated by database)
        window = AttendanceWindow(
            session_id=session_id,
            window_number=next_window_number,
            qr_token=qr_token,
            opens_at=opens_at,
            closes_at=closes_at,
            is_active=True
        )
        
        session.add(window)
        await session.commit()
        await session.refresh(window)
        
        return window
    
    @staticmethod
    async def validate_and_record_scan(
        session: AsyncSession,
        student_id: int,
        request: QRScanRequest,
        device_info: Optional[str] = None
    ) -> AttendanceCheck:
        """
        Validate a QR scan and record attendance if valid.
        
        Performs the following checks:
        1. QR token exists
        2. Student is registered for the activity
        3. Window is active
        4. Current time is within window's time range
        5. Student hasn't already scanned this window (anti-cheat)
        
        Args:
            session: Database session
            student_id: Student ID performing the scan
            request: Scan request with QR token
            device_info: Optional device info (User-Agent) for audit trail
            
        Returns:
            AttendanceCheck record on success
            
        Raises:
            NotFoundError: If QR token is invalid or session not found
            AuthorizationError: If student is not registered for the activity
            ValidationError: If window is closed or outside time range
            ConflictError: If student has already scanned this window
        """
        # 1. Find window by QR token
        stmt = select(AttendanceWindow).where(
            AttendanceWindow.qr_token == request.qr_token
        )
        result = await session.exec(stmt)
        window = result.first()
        
        if not window:
            raise NotFoundError("Invalid QR code. Please try again.")
        
        # Get session to find activity_id (needed for registration check)
        activity_session = await session.get(ActivitySession, window.session_id)
        if not activity_session:
            raise NotFoundError("Session not found for this QR code.")
        
        # 2. Check if student is registered for this activity (403 Forbidden)
        is_registered = await AttendanceService.check_student_registration(
            session=session,
            student_id=student_id,
            activity_id=activity_session.activity_id
        )
        if not is_registered:
            raise AuthorizationError("You are not registered for this activity.")
        
        # 3. Check if window is active (400 Bad Request)
        if not window.is_active:
            raise ValidationError("This attendance window has been closed.")
        
        # 4. Check time validity (400 Bad Request)
        now = datetime.now(timezone.utc)
        if now < ensure_timezone_aware(window.opens_at):
            raise ValidationError("This QR code is not yet active. Please wait.")
        
        if now > ensure_timezone_aware(window.closes_at):
            raise ValidationError("This QR code has expired. Please contact the organizer.")
        
        # 5. Check for duplicate scan (409 Conflict - anti-cheat)
        stmt = select(AttendanceCheck).where(
            AttendanceCheck.student_id == student_id,
            AttendanceCheck.window_id == window.id
        )
        result = await session.exec(stmt)
        existing_check = result.first()
        
        if existing_check:
            raise ConflictError(
                "You have already scanned this QR code.",
                details={
                    "attendance_check_id": existing_check.id,
                    "session_number": activity_session.session_number,
                    "window_number": window.window_number
                }
            )
        
        # All checks passed - Record attendance
        # Note: id and scanned_at are auto-generated by model defaults
        attendance_check = AttendanceCheck(
            student_id=student_id,
            window_id=window.id,  # type: ignore[arg-type]
            device_info=device_info,
            is_valid=True
        )
        
        # Handle race condition: if two requests pass the duplicate check
        # simultaneously, the unique constraint will catch the second one
        try:
            session.add(attendance_check)
            await session.commit()
            await session.refresh(attendance_check)
        except IntegrityError:
            await session.rollback()
            raise ConflictError(
                "You have already scanned this QR code.",
                details={
                    "session_number": activity_session.session_number,
                    "window_number": window.window_number
                }
            )
        
        return attendance_check
    
    @staticmethod
    async def get_session_windows(
        session: AsyncSession,
        session_id: int
    ) -> list[AttendanceWindow]:
        """
        Get all attendance windows for a session.
        
        Args:
            session: Database session
            session_id: ActivitySession ID
            
        Returns:
            List of AttendanceWindow objects ordered by window_number
        """
        stmt = (
            select(AttendanceWindow)
            .where(AttendanceWindow.session_id == session_id)
            .order_by(AttendanceWindow.window_number)  # type: ignore[arg-type]
        )
        
        result = await session.exec(stmt)
        return list(result.all())
    
    @staticmethod
    async def get_window_by_id(
        session: AsyncSession,
        window_id: int
    ) -> AttendanceWindow:
        """
        Get a specific attendance window by ID.
        
        Args:
            session: Database session
            window_id: AttendanceWindow ID
            
        Returns:
            AttendanceWindow object
            
        Raises:
            NotFoundError: If window doesn't exist
        """
        window = await session.get(AttendanceWindow, window_id)
        if not window:
            raise NotFoundError(f"Window with id {window_id} not found")
        return window
    
    @staticmethod
    async def deactivate_window(
        session: AsyncSession,
        window_id: int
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
    
    @staticmethod
    async def get_student_attendance_progress(
        session: AsyncSession,
        student_id: int,
        activity_id: int
    ) -> dict:
        """
        Get a student's attendance progress for an activity.
        
        Returns detailed progress including:
        - Per-session attendance (windows attended vs total)
        - Per-window scan status
        - Overall summary
        
        Args:
            session: Database session
            student_id: Student ID
            activity_id: Activity ID
            
        Returns:
            Dict with activity info, sessions details, and summary
            
        Raises:
            NotFoundError: If activity doesn't exist
        """
        from app.models.activity import Activity
        from sqlalchemy.orm import selectinload
        
        # Get activity with sessions
        stmt = (
            select(Activity)
            .options(selectinload(Activity.sessions))  # type: ignore[arg-type]
            .where(Activity.id == activity_id)
        )
        result = await session.exec(stmt)
        activity = result.first()
        
        if not activity:
            raise NotFoundError(f"Activity with id {activity_id} not found")
        
        # Get all attendance checks for this student in this activity
        # Join through windows to get all checks
        stmt = (
            select(AttendanceCheck)
            .join(AttendanceWindow)
            .join(ActivitySession)
            .where(
                ActivitySession.activity_id == activity_id,
                AttendanceCheck.student_id == student_id,
                AttendanceCheck.is_valid == True  # noqa: E712
            )
        )
        result = await session.exec(stmt)
        student_checks = list(result.all())
        
        # Create a set of window_ids the student has scanned
        scanned_window_ids = {check.window_id for check in student_checks}
        
        # Batch load all windows for all sessions in one query (optimization: avoid N+1)
        session_ids = [s.id for s in activity.sessions if s.id is not None]
        windows_by_session: dict[int, list[AttendanceWindow]] = {}
        
        if session_ids:
            stmt = (
                select(AttendanceWindow)
                .where(AttendanceWindow.session_id.in_(session_ids))  # type: ignore[attr-defined]
                .order_by(AttendanceWindow.session_id, AttendanceWindow.window_number)  # type: ignore[arg-type]
            )
            result = await session.exec(stmt)
            all_windows = list(result.all())
            
            # Group windows by session_id
            for window in all_windows:
                if window.session_id not in windows_by_session:
                    windows_by_session[window.session_id] = []
                windows_by_session[window.session_id].append(window)
        
        # Build response structure
        sessions_data = []
        total_windows = 0
        total_attended = 0
        completed_sessions = 0
        
        for activity_session in sorted(activity.sessions, key=lambda s: s.session_number):
            # Get windows for this session from pre-loaded dict
            windows = windows_by_session.get(activity_session.id, []) if activity_session.id else []
            
            windows_data = []
            session_attended = 0
            
            for window in windows:
                attended = window.id in scanned_window_ids
                if attended:
                    session_attended += 1
                    total_attended += 1
                
                # Find the check for this window if exists
                check_time = None
                for check in student_checks:
                    if check.window_id == window.id:
                        check_time = check.scanned_at
                        break
                
                windows_data.append({
                    "window_id": window.id,
                    "window_number": window.window_number,
                    "attended": attended,
                    "scanned_at": check_time
                })
            
            session_total = len(windows)
            total_windows += session_total
            is_complete = session_total > 0 and session_attended == session_total
            if is_complete:
                completed_sessions += 1
            
            sessions_data.append({
                "session_id": activity_session.id,
                "session_number": activity_session.session_number,
                "session_date": activity_session.session_date.isoformat(),
                "total_windows": session_total,
                "attended_windows": session_attended,
                "is_complete": is_complete,
                "windows": windows_data
            })
        
        return {
            "activity_id": activity_id,
            "activity_title": activity.title,
            "sessions": sessions_data,
            "summary": {
                "total_sessions": len(activity.sessions),
                "completed_sessions": completed_sessions,
                "total_windows": total_windows,
                "attended_windows": total_attended
            }
        }