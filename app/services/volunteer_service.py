"""
Volunteer Service - Business logic for volunteer management.

Handles:
- Assigning/removing volunteers to sessions (president)
- Starting/ending shifts (volunteer)
- Validating volunteer tokens for attendance marking
- Getting volunteer scans and stats
"""
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Literal, Optional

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
    Activity,
    ActivityRegistration,
    SpecialCheckWindow,
    Student,
    User,
)
from app.models.enums import ActivityEntryMode, ActivityStatus, SessionStatus, AttendanceMode, RegistrationStatus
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
    VolunteerStatsResponse,
    SessionVolunteerStatsResponse,
    SessionVolunteerSummary,
    ActivityVolunteerSummaryResponse,
    StudentSearchResult,
    StudentSearchResponse,
    VolunteerHomeWindowResponse,
    VolunteerWindowInfo,
    CurrentAssignmentResponse,
    CurrentAssignmentInfo,
    CurrentAssignmentAttendanceInfo,
    CurrentAssignmentSpecialCheckInfo,
)
from app.utils.datetime_utils import ensure_timezone_aware
from app.utils.volunteer_token import generate_secret_key, validate_token


logger = logging.getLogger(__name__)


# Cutoff after an activity's end during which its assignments remain discoverable.
# This mirrors the inclusive closing boundary used for attendance windows: an
# assignment is eligible while ``now <= activity.end_date + 1 hour``.
ACTIVITY_END_GRACE = timedelta(hours=1)

# Activity statuses that are allowed to surface a current assignment.
_CURRENT_ASSIGNMENT_ACTIVITY_STATUSES = frozenset(
    {ActivityStatus.PUBLISHED, ActivityStatus.ACTIVE, ActivityStatus.COMPLETED}
)


@dataclass
class _AssignmentCandidate:
    """Raw per-assignment context needed to pick the current assignment."""

    activity_id: int
    activity_title: str
    org_name: str
    session_id: int
    session_number: int
    activity_end_date: Optional[datetime]
    activity_status: ActivityStatus
    session_status: SessionStatus
    session_start_time: Optional[datetime]
    attendance_windows: list[AttendanceWindow]
    special_check_window_open: bool


@dataclass
class _SelectedAssignment:
    """A candidate that won discovery, with its computed attendance state."""

    candidate: _AssignmentCandidate
    attendance_status: Literal["ready", "upcoming", "none"]
    attendance_window: Optional[AttendanceWindow]


def _classify_attendance(
    windows: list[AttendanceWindow],
    now: datetime,
) -> tuple[Literal["ready", "upcoming", "none"], Optional[AttendanceWindow]]:
    """Classify a session's volunteer attendance windows against ``now``.

    Only active, VOLUNTEER-mode windows count. A window is ready while
    ``opens_at <= now <= closes_at`` (inclusive, matching the attendance
    service). Otherwise a future window is upcoming. Naive timestamps are
    normalized to UTC before comparison.
    """
    ready: list[AttendanceWindow] = []
    upcoming: list[AttendanceWindow] = []

    for window in windows:
        if not window.is_active or window.attendance_mode != AttendanceMode.VOLUNTEER:
            continue
        opens = ensure_timezone_aware(window.opens_at)
        closes = ensure_timezone_aware(window.closes_at)
        if opens is None or closes is None:
            continue
        if opens <= now <= closes:
            ready.append(window)
        elif now < opens:
            upcoming.append(window)

    def window_order(window: AttendanceWindow) -> tuple[datetime, int]:
        return (ensure_timezone_aware(window.opens_at), window.id or 0)  # type: ignore[arg-type]

    if ready:
        return "ready", min(ready, key=window_order)
    if upcoming:
        return "upcoming", min(upcoming, key=window_order)
    return "none", None


def _select_current_assignment(
    candidates: list[_AssignmentCandidate],
    now: datetime,
) -> Optional[_SelectedAssignment]:
    """Filter and rank assignments, returning at most one winner.

    Kept free of DB/session dependencies so the eligibility and ordering rules
    can be tested directly with naive and aware timestamps.

    Ranking (lowest sort key wins):
      1. Open attendance window or open Special Check window for the activity.
         Within this group: a ready attendance window first, then sessions that
         have started (most recent start first), else earliest upcoming start.
      2. Session has not started, ordered by earliest session start.
      3. Session has started with closed windows, ordered by most recent start.

    All ties break by session ID ascending.
    """
    eligible: list[tuple[_AssignmentCandidate, Literal["ready", "upcoming", "none"], Optional[AttendanceWindow], bool]] = []

    for candidate in candidates:
        if candidate.session_status == SessionStatus.CANCELLED:
            continue
        if candidate.activity_status not in _CURRENT_ASSIGNMENT_ACTIVITY_STATUSES:
            continue

        activity_end = ensure_timezone_aware(candidate.activity_end_date)
        if activity_end is None:
            logger.warning(
                "Excluding volunteer assignment from current-assignment discovery: "
                "activity %s has no end_date (invalid data)",
                candidate.activity_id,
            )
            continue
        if now > activity_end + ACTIVITY_END_GRACE:
            continue

        attendance_status, attendance_window = _classify_attendance(
            candidate.attendance_windows, now
        )
        session_start = ensure_timezone_aware(candidate.session_start_time)
        started = session_start is not None and session_start <= now
        eligible.append((candidate, attendance_status, attendance_window, started))

    if not eligible:
        return None

    def rank(
        item: tuple[_AssignmentCandidate, Literal["ready", "upcoming", "none"], Optional[AttendanceWindow], bool]
    ) -> tuple:
        candidate, attendance_status, _window, started = item
        session_start = ensure_timezone_aware(candidate.session_start_time)
        start_ts = session_start.timestamp() if session_start is not None else 0.0
        has_ready = attendance_status == "ready"

        if has_ready or candidate.special_check_window_open:
            # Group 1: ready attendance first, then started sessions (most
            # recent start first) before upcoming ones (earliest start first).
            return (
                0,
                0 if has_ready else 1,
                0 if started else 1,
                -start_ts if started else start_ts,
                candidate.session_id,
            )
        if not started:
            # Group 2: not-yet-started sessions, soonest first.
            return (1, start_ts, candidate.session_id)
        # Group 3: started sessions with closed windows, most recent first.
        return (2, -start_ts, candidate.session_id)

    chosen = min(eligible, key=rank)
    return _SelectedAssignment(
        candidate=chosen[0],
        attendance_status=chosen[1],
        attendance_window=chosen[2],
    )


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
        await session.commit()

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
        await session.commit()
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

        # Phase 4: Check for device change (security warning)
        device_warning = None
        previous_device = volunteer.shift_device_info
        if previous_device and device_info and previous_device != device_info:
            # Device changed - could be legitimate (phone died) or suspicious
            device_warning = (
                "Your device has changed from a previous session. "
                "If you didn't switch devices, please report this to the organizer."
            )

        # Generate new secret key
        secret_key = generate_secret_key()
        now = datetime.now(timezone.utc)
        server_time = int(now.timestamp())

        volunteer.secret_key = secret_key
        volunteer.shift_started_at = now
        volunteer.shift_device_info = device_info
        volunteer.updated_at = now

        session.add(volunteer)
        await session.flush()
        await session.commit()

        # Return every active volunteer window to every assigned volunteer.
        # Multiple volunteers intentionally cover the same attendance window.
        volunteer_windows = sorted(
            (
                window
                for window in volunteer.session.attendance_windows
                if window.is_active
                and window.attendance_mode == AttendanceMode.VOLUNTEER
            ),
            key=lambda window: (window.opens_at, window.window_number),
        )

        active_windows = [
            ActiveWindowInfo(
                id=window.id,
                window_number=window.window_number,
                opens_at=window.opens_at,
                closes_at=window.closes_at,
            )
            for window in volunteer_windows
        ]

        assert volunteer.id is not None
        return StartShiftResponse(
            assignment_id=volunteer.id,
            student_id=student_id,
            secret_key=secret_key,
            session_id=session_id,
            session_number=volunteer.session.session_number,
            activity_title=volunteer.session.activity.title,
            active_windows=active_windows,
            server_time=server_time,
            device_warning=device_warning,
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
        await session.commit()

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
        window_id: int,
        since: Optional[datetime] = None,
        limit: int = 50,
    ) -> VolunteerScansListResponse:
        """
        Get scans performed by a volunteer for a specific attendance window.
        
        Optimized for polling:
        - Returns scans for the selected window
        - Use `since` param to get only new scans since last poll
        - Response includes `server_time` to use as next `since` value
        
        Args:
            session: Database session
            session_id: Activity session ID
            student_id: Volunteer's student ID
            window_id: Attendance window ID to filter scans by
            since: Only return scans after this timestamp (for polling)
            limit: Maximum scans to return (default 50)
            
        Returns:
            VolunteerScansListResponse with scans and polling metadata
        """
        now = datetime.now(timezone.utc)
        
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

        # Validate window belongs to the same session
        window = await session.get(AttendanceWindow, window_id)
        if not window or window.session_id != session_id:
            raise NotFoundError("Window not found for this session")

        # If not on shift, return empty with server_time
        if not volunteer.is_on_shift or not volunteer.shift_started_at:
            return VolunteerScansListResponse(
                scans=[],
                total_count=0,
                has_more=False,
                server_time=now,
            )

        # Base filter: scans for the selected window
        base_filters = [
            VolunteerScanLog.session_volunteer_id == volunteer.id,
            VolunteerScanLog.window_id == window_id,
        ]

        # Add since filter for polling
        if since:
            base_filters.append(VolunteerScanLog.scanned_at > since)

        # Build query for scan logs (including attendance_check for matched_activity_id/role_label)
        scan_stmt = (
            select(VolunteerScanLog)
            .options(
                selectinload(VolunteerScanLog.scanned_student).selectinload(Student.user),
                selectinload(VolunteerScanLog.window),
                selectinload(VolunteerScanLog.attendance_check),
            )
            .where(*base_filters)
            .order_by(VolunteerScanLog.scanned_at.desc())
            .limit(limit + 1)  # +1 to detect has_more
        )

        scan_result = await session.exec(scan_stmt)
        scans = list(scan_result.all())

        # Check if there are more results
        has_more = len(scans) > limit
        if has_more:
            scans = scans[:limit]

        matched_ids = list(
            dict.fromkeys(
                log.attendance_check.matched_activity_id
                for log in scans
                if log.attendance_check is not None
                and log.attendance_check.matched_activity_id is not None
            )
        )
        role_label_by_id: dict[int, Optional[str]] = {}
        if matched_ids:
            role_rows = (
                await session.exec(
                    select(Activity.id, Activity.role_label).where(Activity.id.in_(matched_ids))
                )
            ).all()
            role_label_by_id = {int(aid): label for aid, label in role_rows if aid is not None}

        # Build response
        scan_responses = [
            VolunteerScanResponse(
                student_name=log.scanned_student.user.name,
                university_student_id=log.scanned_student.student_id,
                scanned_at=log.scanned_at,
                window_number=log.window.window_number,
                matched_activity_id=(
                    log.attendance_check.matched_activity_id
                    if log.attendance_check is not None
                    else None
                ),
                role_label=(
                    role_label_by_id.get(log.attendance_check.matched_activity_id)
                    if log.attendance_check is not None
                    and log.attendance_check.matched_activity_id is not None
                    else None
                ),
            )
            for log in scans
        ]

        # Get total count for the selected window
        total_stmt = select(func.count(VolunteerScanLog.id)).where(
            VolunteerScanLog.session_volunteer_id == volunteer.id,
            VolunteerScanLog.window_id == window_id,
        )
        total_result = await session.exec(total_stmt)
        total_count = total_result.first() or 0

        return VolunteerScansListResponse(
            scans=scan_responses,
            total_count=total_count,
            has_more=has_more,
            server_time=now,
        )

    # ==================== Shift Status (Phase 2: Live Feedback) ====================

    @staticmethod
    async def get_shift_status(
        session: AsyncSession,
        session_id: int,
        student_id: int,
    ) -> "VolunteerShiftStatusResponse":
        """
        Get current shift status and statistics for a volunteer.
        
        Returns comprehensive shift info for UI display:
        - Shift state (on/off, duration)
        - Scan statistics (total, last minute)
        - Active window count
        
        Args:
            session: Database session
            session_id: Activity session ID
            student_id: Volunteer's student ID
            
        Returns:
            VolunteerShiftStatusResponse with shift status
            
        Raises:
            NotFoundError: If volunteer assignment not found
        """
        from datetime import timedelta
        from app.schemas.volunteer import VolunteerShiftStatusResponse
        
        now = datetime.now(timezone.utc)
        
        # Get volunteer with session and activity info
        vol_stmt = (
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
        vol_result = await session.exec(vol_stmt)
        volunteer = vol_result.first()

        if not volunteer:
            raise NotFoundError("Volunteer assignment not found")

        assert volunteer.id is not None

        # Calculate shift duration
        shift_duration_minutes = None
        if volunteer.shift_started_at:
            delta = now - volunteer.shift_started_at
            shift_duration_minutes = round(delta.total_seconds() / 60, 1)

        # Get scan statistics
        total_scans = 0
        scans_last_minute = 0

        if volunteer.shift_started_at:
            # Total scans this shift
            total_stmt = select(func.count(VolunteerScanLog.id)).where(
                VolunteerScanLog.session_volunteer_id == volunteer.id,
                VolunteerScanLog.scanned_at >= volunteer.shift_started_at,
            )
            total_result = await session.exec(total_stmt)
            total_scans = total_result.first() or 0

            # Scans in last minute
            one_minute_ago = now - timedelta(minutes=1)
            recent_stmt = select(func.count(VolunteerScanLog.id)).where(
                VolunteerScanLog.session_volunteer_id == volunteer.id,
                VolunteerScanLog.scanned_at >= one_minute_ago,
            )
            recent_result = await session.exec(recent_stmt)
            scans_last_minute = recent_result.first() or 0

        # Count active windows
        active_window_count = sum(
            1
            for window in volunteer.session.attendance_windows
            if window.is_active
            and window.attendance_mode == AttendanceMode.VOLUNTEER
        )

        return VolunteerShiftStatusResponse(
            volunteer_id=volunteer.id,
            session_id=session_id,
            session_number=volunteer.session.session_number,
            activity_title=volunteer.session.activity.title,
            is_on_shift=volunteer.is_on_shift,
            shift_started_at=volunteer.shift_started_at,
            shift_duration_minutes=shift_duration_minutes,
            total_scans=total_scans,
            scans_last_minute=scans_last_minute,
            active_window_count=active_window_count,
        )

    # ==================== Volunteer Home Window (Me) ====================

    @staticmethod
    async def get_volunteer_home_window(
        session: AsyncSession,
        student_id: int,
    ) -> VolunteerHomeWindowResponse:
        """
        Get the current volunteer window for the student's home quick action.
        
        Returns the most relevant volunteer window across all organizations:
        - Priority 1: Any live window (happening now)
        - Priority 2: The soonest upcoming window

        Returns:
            VolunteerHomeWindowResponse with status ready/upcoming/none.
        """
        now = datetime.now(timezone.utc)

        vol_stmt = (
            select(SessionVolunteer)
            .options(
                selectinload(SessionVolunteer.session)
                .selectinload(ActivitySession.activity)
                .selectinload(Activity.organization),
                selectinload(SessionVolunteer.session)
                .selectinload(ActivitySession.attendance_windows),
            )
            .where(
                SessionVolunteer.student_id == student_id,
                SessionVolunteer.is_active == True,
            )
        )
        vol_result = await session.exec(vol_stmt)
        volunteers = list(vol_result.all())

        if not volunteers:
            return VolunteerHomeWindowResponse(
                status="none",
                message="You don't have any volunteer shifts assigned",
            )

        # Track the best windows across all assignments
        best_live_window = None
        best_live_context = None  # (volunteer, session, activity, org, window)
        
        best_upcoming_window = None
        best_upcoming_context = None
        
        has_assignments = False

        for volunteer in volunteers:
            has_assignments = True
            activity_session = volunteer.session
            activity = activity_session.activity

            # Skip cancelled sessions/activities
            if activity_session.status == SessionStatus.CANCELLED:
                continue
            if activity and activity.status == ActivityStatus.CANCELLED:
                continue

            # Filter volunteer windows
            windows = [
                w for w in activity_session.attendance_windows
                if w.is_active and w.attendance_mode == AttendanceMode.VOLUNTEER
            ]

            if not windows:
                continue

            windows.sort(key=lambda w: w.opens_at)

            # Check for live window
            for window in windows:
                if window.opens_at <= now <= window.closes_at:
                    # Found a live window - take the first one found
                    if not best_live_window:
                        best_live_window = window
                        best_live_context = (volunteer, activity_session, activity, activity.organization)
                    break

            # Check for upcoming window (find the soonest one across all assignments)
            for window in windows:
                if now < window.opens_at:
                    # Found an upcoming window - keep if it's sooner than current best
                    if not best_upcoming_window or window.opens_at < best_upcoming_window.opens_at:
                        best_upcoming_window = window
                        best_upcoming_context = (volunteer, activity_session, activity, activity.organization)
                    break

        # After checking all assignments, return the best window
        if best_live_window and best_live_context:
            volunteer, activity_session, activity, org = best_live_context
            
            assert activity_session.id is not None
            assert activity is not None
            assert org is not None
            assert best_live_window.id is not None

            return VolunteerHomeWindowResponse(
                status="ready",
                session_id=activity_session.id,
                student_id=student_id,
                activity_title=activity.title,
                org_name=org.name,
                session_number=activity_session.session_number,
                window=VolunteerWindowInfo(
                    id=best_live_window.id,
                    starts_at=best_live_window.opens_at,
                    ends_at=best_live_window.closes_at,
                ),
            )

        if best_upcoming_window and best_upcoming_context:
            volunteer, activity_session, activity, org = best_upcoming_context
            
            assert activity_session.id is not None
            assert activity is not None
            assert org is not None
            assert best_upcoming_window.id is not None

            time_str = best_upcoming_window.opens_at.strftime("%I:%M %p").lstrip("0")

            return VolunteerHomeWindowResponse(
                status="upcoming",
                session_id=activity_session.id,
                student_id=student_id,
                activity_title=activity.title,
                org_name=org.name,
                session_number=activity_session.session_number,
                window=VolunteerWindowInfo(
                    id=best_upcoming_window.id,
                    starts_at=best_upcoming_window.opens_at,
                    ends_at=best_upcoming_window.closes_at,
                ),
                message=f"Your shift starts at {time_str}",
            )

        if has_assignments:
            return VolunteerHomeWindowResponse(
                status="none",
                message="You don't have any active volunteer shifts right now",
            )

        return VolunteerHomeWindowResponse(
            status="none",
            message="You don't have any volunteer shifts assigned",
        )

    # ==================== Current Volunteer Assignment (Me) ====================

    @staticmethod
    async def get_current_assignment(
        session: AsyncSession,
        student_id: int,
    ) -> CurrentAssignmentResponse:
        """
        Discover the single current assignment for the volunteer's Home card.

        Returns at most one assignment, chosen by ``_select_current_assignment``.
        ``server_time`` is always returned so the client can run countdowns off
        server time. No shift secret is ever included.
        """
        now = datetime.now(timezone.utc)

        vol_stmt = (
            select(SessionVolunteer)
            .options(
                selectinload(SessionVolunteer.session)
                .selectinload(ActivitySession.activity)
                .selectinload(Activity.organization),
                selectinload(SessionVolunteer.session)
                .selectinload(ActivitySession.attendance_windows),
            )
            .where(
                SessionVolunteer.student_id == student_id,
                SessionVolunteer.is_active == True,  # noqa: E712
            )
        )
        volunteers = list((await session.exec(vol_stmt)).all())

        # One query for every activity involved, instead of one per assignment.
        activity_ids = {
            volunteer.session.activity_id
            for volunteer in volunteers
            if volunteer.session is not None
        }
        open_activity_ids: set[int] = set()
        if activity_ids:
            sc_stmt = select(SpecialCheckWindow.activity_id).where(
                SpecialCheckWindow.activity_id.in_(activity_ids),
                SpecialCheckWindow.is_open == True,  # noqa: E712
            )
            open_activity_ids = set((await session.exec(sc_stmt)).all())

        candidates: list[_AssignmentCandidate] = []
        for volunteer in volunteers:
            activity_session = volunteer.session
            activity = activity_session.activity if activity_session else None
            if activity_session is None or activity is None:
                logger.warning(
                    "Skipping volunteer assignment %s with missing session/activity",
                    volunteer.id,
                )
                continue

            org = activity.organization
            candidates.append(
                _AssignmentCandidate(
                    activity_id=activity.id or 0,
                    activity_title=activity.title,
                    org_name=org.name if org else "",
                    session_id=activity_session.id or 0,
                    session_number=activity_session.session_number,
                    activity_end_date=activity.end_date,
                    activity_status=activity.status,
                    session_status=activity_session.status,
                    session_start_time=activity_session.start_time,
                    attendance_windows=activity_session.attendance_windows or [],
                    special_check_window_open=activity.id in open_activity_ids,
                )
            )

        selected = _select_current_assignment(candidates, now)
        if selected is None:
            return CurrentAssignmentResponse(server_time=now, assignment=None)

        candidate = selected.candidate
        window_info: Optional[VolunteerWindowInfo] = None
        if selected.attendance_window is not None:
            window = selected.attendance_window
            opens_at = ensure_timezone_aware(window.opens_at)
            closes_at = ensure_timezone_aware(window.closes_at)
            assert opens_at is not None and closes_at is not None
            window_info = VolunteerWindowInfo(
                id=window.id or 0,
                starts_at=opens_at,
                ends_at=closes_at,
            )

        assignment = CurrentAssignmentInfo(
            activity_id=candidate.activity_id,
            activity_title=candidate.activity_title,
            org_name=candidate.org_name,
            session_id=candidate.session_id,
            session_number=candidate.session_number,
            activity_ends_at=ensure_timezone_aware(candidate.activity_end_date),  # type: ignore[arg-type]
            attendance=CurrentAssignmentAttendanceInfo(
                status=selected.attendance_status,
                window=window_info,
            ),
            special_check=CurrentAssignmentSpecialCheckInfo(
                window_open=candidate.special_check_window_open,
            ),
        )
        return CurrentAssignmentResponse(server_time=now, assignment=assignment)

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
            raise NotFoundError(
                "Volunteer not found for this session",
                details={
                    "error_code": "VOLUNTEER_NOT_FOUND",
                    "hint": "The volunteer may have been removed, the QR code is for a different session, "
                           "or the QR is using the wrong ID. Make sure the QR 'v' field contains the "
                           "volunteer's STUDENT ID (from StartShiftResponse.student_id), not the assignment_id.",
                    "received_volunteer_id": volunteer_id,
                    "window_session_id": window.session_id,
                }
            )

        if not volunteer.is_on_shift or not volunteer.secret_key:
            raise ValidationError(
                "Volunteer is not currently on shift",
                details={
                    "error_code": "VOLUNTEER_OFF_SHIFT",
                    "hint": "Ask the volunteer to start their shift before scanning."
                }
            )

        # Validate HMAC token
        matching_interval = validate_token(
            secret_key=volunteer.secret_key,
            volunteer_id=volunteer_id,
            window_id=window_id,
            provided_token=provided_token,
        )

        if matching_interval is None:
            import time
            raise ValidationError(
                "Invalid or expired QR code. Please try again.",
                details={
                    "error_code": "TOKEN_INVALID",
                    "hint": "Wait for the QR code to refresh, then scan again. If this keeps happening, check that your phone's clock is set to automatic.",
                    "server_time": int(time.time())
                }
            )

        return volunteer

    # ==================== Phase 3: Analytics ====================

    @staticmethod
    async def get_session_volunteer_stats(
        session: AsyncSession,
        session_id: int,
    ) -> SessionVolunteerStatsResponse:
        """
        Get volunteer performance statistics for a session.
        
        Returns per-volunteer stats including:
        - Scan counts
        - First/last scan timestamps
        - Windows worked
        
        Args:
            session: Database session
            session_id: Activity session ID
            
        Returns:
            SessionVolunteerStatsResponse with per-volunteer stats
            
        Raises:
            NotFoundError: If session not found
        """
        # Get session with activity info
        session_stmt = (
            select(ActivitySession)
            .options(selectinload(ActivitySession.activity))
            .where(ActivitySession.id == session_id)
        )
        session_result = await session.exec(session_stmt)
        activity_session = session_result.first()
        
        if not activity_session:
            raise NotFoundError("Session not found")

        # Get all volunteers for this session with student info
        vol_stmt = (
            select(SessionVolunteer)
            .options(selectinload(SessionVolunteer.student).selectinload(Student.user))
            .where(SessionVolunteer.session_id == session_id)
            .order_by(SessionVolunteer.created_at)
        )
        vol_result = await session.exec(vol_stmt)
        volunteers = list(vol_result.all())

        if not volunteers:
            return SessionVolunteerStatsResponse(
                session_id=session_id,
                session_number=activity_session.session_number,
                activity_title=activity_session.activity.title,
                total_volunteer_scans=0,
                volunteers=[],
            )

        vol_ids = [v.id for v in volunteers]

        # Get aggregate stats per volunteer: count, min/max timestamps
        stats_stmt = (
            select(
                VolunteerScanLog.session_volunteer_id,
                func.count(VolunteerScanLog.id).label("scan_count"),
                func.min(VolunteerScanLog.scanned_at).label("first_scan"),
                func.max(VolunteerScanLog.scanned_at).label("last_scan"),
            )
            .where(VolunteerScanLog.session_volunteer_id.in_(vol_ids))
            .group_by(VolunteerScanLog.session_volunteer_id)
        )
        stats_result = await session.exec(stats_stmt)
        stats_map = {
            row[0]: {
                "count": row[1],
                "first_scan": row[2],
                "last_scan": row[3],
            }
            for row in stats_result.all()
        }

        # Get distinct windows per volunteer
        windows_stmt = (
            select(
                VolunteerScanLog.session_volunteer_id,
                AttendanceWindow.window_number,
            )
            .join(AttendanceWindow, VolunteerScanLog.window_id == AttendanceWindow.id)
            .where(VolunteerScanLog.session_volunteer_id.in_(vol_ids))
            .distinct()
        )
        windows_result = await session.exec(windows_stmt)
        windows_map: dict[int, list[int]] = {}
        for row in windows_result.all():
            vol_id = row[0]
            window_num = row[1]
            if vol_id not in windows_map:
                windows_map[vol_id] = []
            windows_map[vol_id].append(window_num)

        # Build per-volunteer stats
        volunteer_stats = []
        total_scans = 0

        for vol in volunteers:
            assert vol.id is not None
            vol_stat = stats_map.get(vol.id, {"count": 0, "first_scan": None, "last_scan": None})
            scan_count = vol_stat["count"]
            total_scans += scan_count

            volunteer_stats.append(
                VolunteerStatsResponse(
                    student_id=vol.student_id,
                    name=vol.student.user.name,
                    scans_count=scan_count,
                    first_scan_at=vol_stat["first_scan"],
                    last_scan_at=vol_stat["last_scan"],
                    windows_worked=sorted(windows_map.get(vol.id, [])),
                )
            )

        return SessionVolunteerStatsResponse(
            session_id=session_id,
            session_number=activity_session.session_number,
            activity_title=activity_session.activity.title,
            total_volunteer_scans=total_scans,
            volunteers=volunteer_stats,
        )

    @staticmethod
    async def get_activity_volunteer_summary(
        session: AsyncSession,
        activity_id: int,
    ) -> ActivityVolunteerSummaryResponse:
        """
        Get activity-wide volunteer summary across all sessions.
        
        Returns per-session summaries with:
        - Volunteer count
        - Total scans per session
        - Aggregated total across all sessions
        
        Args:
            session: Database session
            activity_id: Activity ID
            
        Returns:
            ActivityVolunteerSummaryResponse with per-session summaries
            
        Raises:
            NotFoundError: If activity not found
        """
        # Get activity
        activity = await session.get(Activity, activity_id)
        if not activity:
            raise NotFoundError("Activity not found")

        # Resolve eligible Host sessions (works for both Host and linked child roles)
        from app.services.activity_cluster_service import get_eligible_sessions

        activity_sessions = await get_eligible_sessions(
            session, activity_id, include_cancelled=True
        )

        if not activity_sessions:
            return ActivityVolunteerSummaryResponse(
                activity_id=activity_id,
                activity_title=activity.title,
                sessions=[],
                total_volunteer_scans=0,
            )

        session_ids = [s.id for s in activity_sessions]

        # Get volunteer counts per session
        vol_counts_stmt = (
            select(
                SessionVolunteer.session_id,
                func.count(SessionVolunteer.id).label("vol_count"),
            )
            .where(SessionVolunteer.session_id.in_(session_ids))
            .group_by(SessionVolunteer.session_id)
        )
        vol_counts_result = await session.exec(vol_counts_stmt)
        vol_counts_map = {row[0]: row[1] for row in vol_counts_result.all()}

        # Get scan counts per session (via volunteer scan logs)
        scan_counts_stmt = (
            select(
                SessionVolunteer.session_id,
                func.count(VolunteerScanLog.id).label("scan_count"),
            )
            .join(VolunteerScanLog, VolunteerScanLog.session_volunteer_id == SessionVolunteer.id)
            .where(SessionVolunteer.session_id.in_(session_ids))
            .group_by(SessionVolunteer.session_id)
        )
        scan_counts_result = await session.exec(scan_counts_stmt)
        scan_counts_map = {row[0]: row[1] for row in scan_counts_result.all()}

        # Build per-session summaries
        session_summaries = []
        total_scans = 0

        for activity_session in activity_sessions:
            assert activity_session.id is not None
            scan_count = scan_counts_map.get(activity_session.id, 0)
            total_scans += scan_count

            session_summaries.append(
                SessionVolunteerSummary(
                    session_id=activity_session.id,
                    session_number=activity_session.session_number,
                    volunteer_count=vol_counts_map.get(activity_session.id, 0),
                    total_scans=scan_count,
                )
            )

        return ActivityVolunteerSummaryResponse(
            activity_id=activity_id,
            activity_title=activity.title,
            sessions=session_summaries,
            total_volunteer_scans=total_scans,
        )

    # ==================== Student Search ====================

    @staticmethod
    async def search_students(
        session: AsyncSession,
        query: str,
        limit: int = 20,
    ) -> StudentSearchResponse:
        """
        Search students by name or university student ID.
        
        Args:
            session: Database session
            query: Search query (name or student ID)
            limit: Maximum results to return
            
        Returns:
            StudentSearchResponse with matching students
        """
        search_pattern = f"%{query}%"
        
        stmt = (
            select(Student)
            .options(selectinload(Student.user))
            .join(User, Student.user_id == User.id)
            .where(
                (User.name.ilike(search_pattern)) |
                (Student.student_id.ilike(search_pattern))
            )
            .order_by(User.name)
            .limit(limit)
        )
        
        result = await session.exec(stmt)
        students = list(result.all())
        
        results = []
        for student in students:
            assert student.id is not None
            results.append(
                StudentSearchResult(
                    student_id=student.id,
                    university_id=student.student_id,
                    name=student.user.name,
                    department=student.department.value,
                    year=student.year,
                )
            )
        
        return StudentSearchResponse(
            query=query,
            results=results,
            total=len(results),
        )

    @staticmethod
    async def search_registered_students(
        session: AsyncSession,
        activity_id: int,
        query: str,
        limit: int = 20,
        *,
        attendance_session: ActivitySession | None = None,
    ) -> StudentSearchResponse:
        """Search eligible registered students across cluster roles, plus walk-in candidates
        when an open VOLUNTEER window exists and an eligible PUBLISHED/ACTIVE WALK_IN role exists.
        """
        from app.models.enums import WaitlistStatus
        from app.models.registration_waitlist import RegistrationWaitlist
        from app.models.team_registration import (
            ACTIVE_TEAM_STATUSES,
            ActivityTeam,
            ActivityTeamMembership,
        )
        from app.services.activity_cluster_service import (
            ACTIVE_REGISTRATION_STATUSES,
            LIVE_CLUSTER_STATUSES,
            ensure_cluster_teams_current,
            get_cluster_members,
            get_session_eligible_activity_ids,
        )

        search_term = query.strip()
        if len(search_term) < 2:
            return StudentSearchResponse(query=query, results=[], total=0)

        if attendance_session is None:
            await ensure_cluster_teams_current(session, activity_id)
            activity = await session.get(Activity, activity_id)
            role_label = activity.role_label if activity else None
            stmt = (
                select(Student)
                .options(selectinload(Student.user))
                .join(User, Student.user_id == User.id)
                .join(ActivityRegistration, ActivityRegistration.student_id == Student.id)
                .where(ActivityRegistration.activity_id == activity_id)
                .where(ActivityRegistration.status == RegistrationStatus.REGISTERED)
                .where(
                    User.name.icontains(search_term, autoescape=True)
                    | Student.student_id.icontains(search_term, autoescape=True)
                )
                .order_by(User.name)
                .limit(limit)
            )
            students = list((await session.exec(stmt)).all())
            results = [
                StudentSearchResult(
                    student_id=student.id,  # type: ignore[arg-type]
                    university_id=student.student_id,
                    name=student.user.name,
                    department=student.department.value,
                    year=student.year,
                    activity_id=activity_id,
                    role_label=role_label,
                    is_walk_in_candidate=False,
                )
                for student in students
                if student.id is not None
            ]
            return StudentSearchResponse(query=query, results=results, total=len(results))

        host_id = attendance_session.activity_id
        await ensure_cluster_teams_current(session, host_id)
        eligible_ids = await get_session_eligible_activity_ids(session, attendance_session)
        _, cluster_members = await get_cluster_members(session, host_id)
        member_by_id = {int(m.id): m for m in cluster_members if m.id is not None}
        all_cluster_ids = list(member_by_id.keys())

        walk_in_role = next(
            (
                member_by_id[aid]
                for aid in eligible_ids
                if aid in member_by_id
                and member_by_id[aid].entry_mode == ActivityEntryMode.WALK_IN
                and member_by_id[aid].status in LIVE_CLUSTER_STATUSES
            ),
            None,
        )
        registered_mode_ids = [
            aid
            for aid in eligible_ids
            if aid in member_by_id
            and member_by_id[aid].entry_mode != ActivityEntryMode.WALK_IN
        ]

        now = datetime.now(timezone.utc)
        has_open_volunteer_window = False
        if attendance_session.status != SessionStatus.CANCELLED and attendance_session.id is not None:
            open_win_id = (
                await session.exec(
                    select(AttendanceWindow.id)
                    .where(
                        AttendanceWindow.session_id == attendance_session.id,
                        AttendanceWindow.attendance_mode == AttendanceMode.VOLUNTEER,
                        AttendanceWindow.is_active == True,  # noqa: E712
                        AttendanceWindow.opens_at <= now,
                        AttendanceWindow.closes_at >= now,
                    )
                    .limit(1)
                )
            ).first()
            has_open_volunteer_window = open_win_id is not None

        # Determine which activity IDs to search for existing REGISTERED rows:
        # - Pre-registered roles are always searchable.
        # - Walk-in role registrants are included while an open VOLUNTEER window exists
        #   (preserving standalone walk-in returning [] when window is closed).
        searchable_reg_ids = list(registered_mode_ids)
        if walk_in_role is not None and walk_in_role.id is not None and has_open_volunteer_window:
            searchable_reg_ids.append(walk_in_role.id)

        results: list[StudentSearchResult] = []
        seen_student_ids: set[int] = set()

        if searchable_reg_ids:
            reg_stmt = (
                select(Student, ActivityRegistration.activity_id)
                .options(selectinload(Student.user))
                .join(User, Student.user_id == User.id)
                .join(ActivityRegistration, ActivityRegistration.student_id == Student.id)
                .where(ActivityRegistration.activity_id.in_(searchable_reg_ids))
                .where(ActivityRegistration.status == RegistrationStatus.REGISTERED)
                .where(
                    User.name.icontains(search_term, autoescape=True)
                    | Student.student_id.icontains(search_term, autoescape=True)
                )
                .order_by(User.name)
                .limit(limit)
            )
            reg_rows = list((await session.exec(reg_stmt)).all())
            for student, reg_aid in reg_rows:
                if student.id is None or student.id in seen_student_ids:
                    continue
                seen_student_ids.add(student.id)
                role_act = member_by_id.get(int(reg_aid))
                results.append(
                    StudentSearchResult(
                        student_id=student.id,
                        university_id=student.student_id,
                        name=student.user.name,
                        department=student.department.value,
                        year=student.year,
                        activity_id=int(reg_aid),
                        role_label=role_act.role_label if role_act else None,
                        is_walk_in_candidate=False,
                    )
                )

        # Include matching unregistered walk-in candidates when open VOLUNTEER window & eligible WALK_IN role W exist
        remaining = limit - len(results)
        if (
            walk_in_role is not None
            and walk_in_role.id is not None
            and has_open_volunteer_window
            and remaining > 0
        ):
            excluded_ids: set[int] = set(seen_student_ids)
            # Exclude students holding ANY active role in the cluster
            active_reg_sids = (
                await session.exec(
                    select(ActivityRegistration.student_id).where(
                        ActivityRegistration.activity_id.in_(all_cluster_ids),
                        ActivityRegistration.status.in_(ACTIVE_REGISTRATION_STATUSES),
                    )
                )
            ).all()
            excluded_ids.update(int(s) for s in active_reg_sids)

            active_wl_sids = (
                await session.exec(
                    select(RegistrationWaitlist.student_id).where(
                        RegistrationWaitlist.activity_id.in_(all_cluster_ids),
                        RegistrationWaitlist.status == WaitlistStatus.WAITING,
                    )
                )
            ).all()
            excluded_ids.update(int(s) for s in active_wl_sids)

            active_team_sids = (
                await session.exec(
                    select(ActivityTeamMembership.student_id)
                    .join(ActivityTeam, ActivityTeam.id == ActivityTeamMembership.team_id)
                    .where(
                        ActivityTeamMembership.activity_id.in_(all_cluster_ids),
                        ActivityTeamMembership.left_at.is_(None),
                        ActivityTeam.status.in_(ACTIVE_TEAM_STATUSES),
                    )
                )
            ).all()
            excluded_ids.update(int(s) for s in active_team_sids)

            # Exclude students manually cancelled by an organizer in any cluster sibling
            if len(all_cluster_ids) > 1:
                cancelled_sids = (
                    await session.exec(
                        select(ActivityRegistration.student_id).where(
                            ActivityRegistration.activity_id.in_(all_cluster_ids),
                            ActivityRegistration.status == RegistrationStatus.CANCELLED,
                            ActivityRegistration.cancelled_by.is_not(None),
                            (ActivityRegistration.cancellation_reason.is_(None))
                            | (ActivityRegistration.cancellation_reason != "LEADER_REMOVAL"),
                        )
                    )
                ).all()
                excluded_ids.update(int(s) for s in cancelled_sids)

            # Also exclude students with a non-REGISTERED terminal row on walk_in_role itself
            # (since _walk_in_registration_status denies them on W)
            walk_in_terminal_sids = (
                await session.exec(
                    select(ActivityRegistration.student_id).where(
                        ActivityRegistration.activity_id == walk_in_role.id,
                        ActivityRegistration.status != RegistrationStatus.REGISTERED,
                    )
                )
            ).all()
            excluded_ids.update(int(s) for s in walk_in_terminal_sids)

            cand_stmt = (
                select(Student)
                .options(selectinload(Student.user))
                .join(User, Student.user_id == User.id)
                .where(
                    User.name.icontains(search_term, autoescape=True)
                    | Student.student_id.icontains(search_term, autoescape=True)
                )
            )
            if excluded_ids:
                cand_stmt = cand_stmt.where(Student.id.notin_(list(excluded_ids)))  # type: ignore[union-attr]
            cand_students = list(
                (await session.exec(cand_stmt.order_by(User.name).limit(remaining))).all()
            )
            for student in cand_students:
                if student.id is None:
                    continue
                results.append(
                    StudentSearchResult(
                        student_id=student.id,
                        university_id=student.student_id,
                        name=student.user.name,
                        department=student.department.value,
                        year=student.year,
                        activity_id=walk_in_role.id,
                        role_label=walk_in_role.role_label,
                        is_walk_in_candidate=True,
                    )
                )

        return StudentSearchResponse(
            query=query,
            results=results,
            total=len(results),
        )
