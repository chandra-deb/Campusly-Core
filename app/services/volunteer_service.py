"""
Volunteer Service - Business logic for volunteer management.

Handles:
- Assigning/removing volunteers to sessions (president)
- Starting/ending shifts (volunteer)
- Validating volunteer tokens for attendance marking
- Getting volunteer scans and stats
"""
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import func
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession
from sqlalchemy.orm import selectinload

from app.exceptions import NotFoundError, ValidationError, ConflictError
from app.models import (
    SessionVolunteer,
    VolunteerScanLog,
    AttendanceWindow,
    ActivitySession,
    Student,
)
from app.schemas.volunteer import (
    AssignVolunteersResponse,
    VolunteerInfoResponse,
    VolunteerListResponse,
    VolunteerDetailResponse,
    StartShiftResponse,
    ActiveWindowInfo,
    EndShiftResponse,
    ShiftStatsInfo,
    VolunteerScansListResponse,
    VolunteerScanResponse,
    RemoveVolunteerResponse,
)
from app.utils.volunteer_token import generate_secret_key, validate_token


class VolunteerService:
    """Service for volunteer management operations."""

    # ==================== President Operations ====================

    @staticmethod
    async def assign_volunteers(
        session: AsyncSession,
        session_id: int,
        student_ids: list[int],
        assigned_by_user_id: str,
    ) -> AssignVolunteersResponse:
        """
        Assign students as volunteers for a session.
        
        Args:
            session: Database session
            session_id: Activity session ID
            student_ids: List of student IDs to assign
            assigned_by_user_id: User ID of the president assigning
            
        Returns:
            AssignVolunteersResponse with assigned volunteers
            
        Raises:
            NotFoundError: If session or any student not found
            ConflictError: If any student already assigned
        """
        # Verify session exists
        activity_session = await session.get(ActivitySession, session_id)
        if not activity_session:
            raise NotFoundError("Session not found")

        # Get all students with their user info
        stmt = (
            select(Student)
            .options(selectinload(Student.user))
            .where(Student.id.in_(student_ids))
        )
        result = await session.exec(stmt)
        students = list(result.all())

        found_ids = {s.id for s in students}
        missing_ids = set(student_ids) - found_ids
        if missing_ids:
            raise NotFoundError(f"Students not found: {missing_ids}")

        # Check for existing assignments
        existing_stmt = select(SessionVolunteer).where(
            SessionVolunteer.session_id == session_id,
            SessionVolunteer.student_id.in_(student_ids),
        )
        existing_result = await session.exec(existing_stmt)
        existing = list(existing_result.all())
        if existing:
            existing_ids = [v.student_id for v in existing]
            raise ConflictError(f"Students already assigned as volunteers: {existing_ids}")

        # Create volunteer assignments
        volunteers: list[tuple[SessionVolunteer, Student]] = []
        for student in students:
            volunteer = SessionVolunteer(
                session_id=session_id,
                student_id=student.id,
                assigned_by_user_id=assigned_by_user_id,
            )
            session.add(volunteer)
            volunteers.append((volunteer, student))

        await session.flush()

        # Build response
        volunteer_responses = []
        for volunteer, student in volunteers:
            assert volunteer.id is not None
            assert student.id is not None
            volunteer_responses.append(
                VolunteerInfoResponse(
                    volunteer_id=volunteer.id,
                    student_id=student.id,
                    university_student_id=student.student_id,
                    name=student.user.name,
                )
            )

        return AssignVolunteersResponse(
            message=f"{len(volunteers)} volunteers assigned",
            session_id=session_id,
            volunteers=volunteer_responses,
        )

    @staticmethod
    async def list_volunteers(
        session: AsyncSession,
        session_id: int,
    ) -> VolunteerListResponse:
        """
        List all volunteers for a session with their status.
        
        Args:
            session: Database session
            session_id: Activity session ID
            
        Returns:
            VolunteerListResponse with volunteer details
        """
        # Get session with activity
        stmt = (
            select(ActivitySession)
            .options(selectinload(ActivitySession.activity))
            .where(ActivitySession.id == session_id)
        )
        result = await session.exec(stmt)
        activity_session = result.first()
        if not activity_session:
            raise NotFoundError("Session not found")

        # Get volunteers with student info
        vol_stmt = (
            select(SessionVolunteer)
            .options(
                selectinload(SessionVolunteer.student).selectinload(Student.user)
            )
            .where(SessionVolunteer.session_id == session_id)
            .order_by(SessionVolunteer.created_at)
        )
        vol_result = await session.exec(vol_stmt)
        volunteers = list(vol_result.all())

        # Get scan counts per volunteer
        scan_counts: dict[int, int] = {}
        if volunteers:
            vol_ids = [v.id for v in volunteers]
            count_stmt = (
                select(
                    VolunteerScanLog.session_volunteer_id,
                    func.count(VolunteerScanLog.id).label("count"),
                )
                .where(VolunteerScanLog.session_volunteer_id.in_(vol_ids))
                .group_by(VolunteerScanLog.session_volunteer_id)
            )
            count_result = await session.exec(count_stmt)
            scan_counts = {row[0]: row[1] for row in count_result.all()}

        # Build response
        volunteer_details = []
        for vol in volunteers:
            assert vol.id is not None
            volunteer_details.append(
                VolunteerDetailResponse(
                    volunteer_id=vol.id,
                    student_id=vol.student_id,
                    university_student_id=vol.student.student_id,
                    name=vol.student.user.name,
                    is_active=vol.is_active,
                    is_on_shift=vol.is_on_shift,
                    shift_started_at=vol.shift_started_at,
                    total_scans=scan_counts.get(vol.id, 0),
                )
            )

        return VolunteerListResponse(
            session_id=session_id,
            session_number=activity_session.session_number,
            activity_title=activity_session.activity.title,
            volunteers=volunteer_details,
        )

    @staticmethod
    async def remove_volunteer(
        session: AsyncSession,
        session_id: int,
        student_id: int,
    ) -> RemoveVolunteerResponse:
        """
        Remove a volunteer from a session.
        
        Args:
            session: Database session
            session_id: Activity session ID
            student_id: Student ID to remove
            
        Returns:
            RemoveVolunteerResponse
            
        Raises:
            NotFoundError: If volunteer assignment not found
        """
        stmt = select(SessionVolunteer).where(
            SessionVolunteer.session_id == session_id,
            SessionVolunteer.student_id == student_id,
        )
        result = await session.exec(stmt)
        volunteer = result.first()

        if not volunteer:
            raise NotFoundError("Volunteer assignment not found")

        await session.delete(volunteer)
        return RemoveVolunteerResponse(message="Volunteer removed")

    # ==================== Volunteer Operations ====================

    @staticmethod
    async def start_shift(
        session: AsyncSession,
        session_id: int,
        student_id: int,
        device_info: Optional[str] = None,
    ) -> StartShiftResponse:
        """
        Start a volunteer's shift - generates new secret key.
        
        Args:
            session: Database session
            session_id: Activity session ID
            student_id: Volunteer's student ID
            device_info: Optional device fingerprint
            
        Returns:
            StartShiftResponse with secret key and window info
            
        Raises:
            NotFoundError: If volunteer assignment not found
            ValidationError: If volunteer is not active
        """
        # Get volunteer assignment with session info
        stmt = (
            select(SessionVolunteer)
            .options(
                selectinload(SessionVolunteer.session)
                .selectinload(ActivitySession.activity),
                selectinload(SessionVolunteer.session)
                .selectinload(ActivitySession.attendance_windows),
            )
            .where(
                SessionVolunteer.session_id == session_id,
                SessionVolunteer.student_id == student_id,
            )
        )
        result = await session.exec(stmt)
        volunteer = result.first()

        if not volunteer:
            raise NotFoundError("You are not assigned as a volunteer for this session")

        if not volunteer.is_active:
            raise ValidationError("Your volunteer status has been deactivated")

        # Generate new secret key
        secret_key = generate_secret_key()
        now = datetime.now(timezone.utc)

        volunteer.secret_key = secret_key
        volunteer.shift_started_at = now
        volunteer.shift_device_info = device_info
        volunteer.updated_at = now

        session.add(volunteer)
        await session.flush()

        # Get active windows
        active_windows = [
            ActiveWindowInfo(
                id=w.id,
                window_number=w.window_number,
                opens_at=w.opens_at,
                closes_at=w.closes_at,
            )
            for w in volunteer.session.attendance_windows
            if w.is_active
        ]

        assert volunteer.id is not None
        return StartShiftResponse(
            volunteer_id=volunteer.id,
            student_id=student_id,
            secret_key=secret_key,
            session_id=session_id,
            session_number=volunteer.session.session_number,
            activity_title=volunteer.session.activity.title,
            active_windows=active_windows,
        )

    @staticmethod
    async def end_shift(
        session: AsyncSession,
        session_id: int,
        student_id: int,
    ) -> EndShiftResponse:
        """
        End a volunteer's shift - clears secret key.
        
        Args:
            session: Database session
            session_id: Activity session ID
            student_id: Volunteer's student ID
            
        Returns:
            EndShiftResponse with shift stats
            
        Raises:
            NotFoundError: If volunteer assignment not found
            ValidationError: If not currently on shift
        """
        stmt = select(SessionVolunteer).where(
            SessionVolunteer.session_id == session_id,
            SessionVolunteer.student_id == student_id,
        )
        result = await session.exec(stmt)
        volunteer = result.first()

        if not volunteer:
            raise NotFoundError("Volunteer assignment not found")

        if not volunteer.is_on_shift:
            raise ValidationError("You are not currently on shift")

        # Calculate shift duration
        assert volunteer.shift_started_at is not None
        now = datetime.now(timezone.utc)
        duration = now - volunteer.shift_started_at
        duration_minutes = int(duration.total_seconds() / 60)

        # Count scans during this shift
        assert volunteer.id is not None
        count_stmt = select(func.count(VolunteerScanLog.id)).where(
            VolunteerScanLog.session_volunteer_id == volunteer.id,
            VolunteerScanLog.scanned_at >= volunteer.shift_started_at,
        )
        count_result = await session.exec(count_stmt)
        total_scans = count_result.first() or 0

        # Clear shift data
        volunteer.secret_key = None
        volunteer.shift_started_at = None
        volunteer.shift_device_info = None
        volunteer.updated_at = now

        session.add(volunteer)

        return EndShiftResponse(
            message="Shift ended",
            stats=ShiftStatsInfo(
                duration_minutes=duration_minutes,
                total_scans=total_scans,
            ),
        )

    @staticmethod
    async def get_volunteer_scans(
        session: AsyncSession,
        session_id: int,
        student_id: int,
        since: Optional[datetime] = None,
    ) -> VolunteerScansListResponse:
        """
        Get scans performed by a volunteer.
        
        Args:
            session: Database session
            session_id: Activity session ID
            student_id: Volunteer's student ID
            since: Optional timestamp to filter scans after
            
        Returns:
            VolunteerScansListResponse with scan list
        """
        # Get volunteer assignment
        vol_stmt = select(SessionVolunteer).where(
            SessionVolunteer.session_id == session_id,
            SessionVolunteer.student_id == student_id,
        )
        vol_result = await session.exec(vol_stmt)
        volunteer = vol_result.first()

        if not volunteer:
            raise NotFoundError("Volunteer assignment not found")

        assert volunteer.id is not None

        # Build query for scan logs
        scan_stmt = (
            select(VolunteerScanLog)
            .options(
                selectinload(VolunteerScanLog.scanned_student).selectinload(Student.user),
                selectinload(VolunteerScanLog.window),
            )
            .where(VolunteerScanLog.session_volunteer_id == volunteer.id)
            .order_by(VolunteerScanLog.scanned_at.desc())
        )

        if since:
            scan_stmt = scan_stmt.where(VolunteerScanLog.scanned_at > since)

        scan_result = await session.exec(scan_stmt)
        scans = list(scan_result.all())

        # Build response
        scan_responses = [
            VolunteerScanResponse(
                student_name=log.scanned_student.user.name,
                university_student_id=log.scanned_student.student_id,
                scanned_at=log.scanned_at,
                window_number=log.window.window_number,
            )
            for log in scans
        ]

        # Get total count (ignoring since filter)
        total_stmt = select(func.count(VolunteerScanLog.id)).where(
            VolunteerScanLog.session_volunteer_id == volunteer.id
        )
        total_result = await session.exec(total_stmt)
        total_count = total_result.first() or 0

        return VolunteerScansListResponse(
            scans=scan_responses,
            total_count=total_count,
        )

    # ==================== Token Validation ====================

    @staticmethod
    async def validate_volunteer_token(
        session: AsyncSession,
        window_id: int,
        volunteer_id: int,
        provided_token: str,
    ) -> SessionVolunteer:
        """
        Validate a volunteer's rotating QR token.
        
        Args:
            session: Database session
            window_id: Attendance window ID
            volunteer_id: Volunteer's student ID (from QR)
            provided_token: Token from scanned QR
            
        Returns:
            SessionVolunteer if valid
            
        Raises:
            NotFoundError: If window or volunteer not found
            ValidationError: If token is invalid or volunteer not on shift
        """
        # Get window to find session
        window = await session.get(AttendanceWindow, window_id)
        if not window:
            raise NotFoundError("Window not found")

        # Get volunteer assignment
        vol_stmt = select(SessionVolunteer).where(
            SessionVolunteer.session_id == window.session_id,
            SessionVolunteer.student_id == volunteer_id,
            SessionVolunteer.is_active == True,
        )
        vol_result = await session.exec(vol_stmt)
        volunteer = vol_result.first()

        if not volunteer:
            raise NotFoundError("Volunteer not found for this session")

        if not volunteer.is_on_shift or not volunteer.secret_key:
            raise ValidationError("Volunteer is not currently on shift")

        # Validate HMAC token
        matching_interval = validate_token(
            secret_key=volunteer.secret_key,
            volunteer_id=volunteer_id,
            window_id=window_id,
            provided_token=provided_token,
        )

        if matching_interval is None:
            raise ValidationError("Invalid or expired QR code. Please try again.")

        return volunteer
