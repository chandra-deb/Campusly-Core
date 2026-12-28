"""
Attendance service - Business logic for QR window management and scanning.
Handles window creation (scheduled and live), QR token generation, and scan validation.
"""
import secrets
from datetime import datetime, timedelta, timezone
from typing import Optional
from fastapi import logger
from sqlalchemy.exc import IntegrityError
from sqlalchemy import func
from sqlalchemy.dialects.postgresql import insert
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models.activity import Activity
from app.models.activity_session import ActivitySession
from app.models.attendance_window import AttendanceWindow
from app.models.attendance_check import AttendanceCheck
from app.models.activity_registration import ActivityRegistration
from app.models.student import Student
from app.models.stamp_rule import StampRule
from app.models.stamp import Stamp
from app.models.enums import (
    ActivityEntryMode, ActivityStatus, AttendanceMode, RegistrationSource,
    RegistrationStatus, SessionStatus, StampRuleType,
)
from app.schemas.attendance import (
    AttendanceWindowCreateRequest, 
    QRScanRequest, 
    AttendanceCheckResponse,
    AttendanceEligibilityResponse,
    AttendanceMarkResponse,
    StampRuleEligibility,
    StudentStampEligibility,
    ActivityStampEligibilityResponse
)
from app.exceptions import ValidationError, NotFoundError, AuthorizationError, ConflictError
from app.services.activity_cluster_service import (
    ACTIVE_REGISTRATION_STATUSES,
    LIVE_CLUSTER_STATUSES,
    assert_student_can_join_role,
    ensure_cluster_teams_current,
    find_other_active_role,
    get_cluster_members,
    get_eligible_sessions,
    get_session_eligible_activity_ids,
    has_manual_organizer_cancellation_in_siblings,
    is_clustered_activity,
    lock_cluster_activity,
)
from app.core.constants import ATTENDANCE_EARLY_OPENING_MINUTES
from app.utils.datetime_utils import ensure_timezone_aware
from app.core.attendance_token import (
    create_attendance_token,
    decode_attendance_token,
    AttendanceTokenPayload
)


class AttendanceService:
    """Service for managing attendance windows and QR scanning."""
    
    @staticmethod
    def generate_qr_token() -> str:
        """
        Generate a cryptographically secure random QR token.
        
        Uses 8 bytes (11 characters) for optimal QR code scannability
        while maintaining cryptographic security for time-limited windows.
        
        Returns:
            Secure random token (URL-safe, 11 characters)
        """
        return secrets.token_urlsafe(8)
    
    @staticmethod
    def generate_signed_qr_token(
        window_id: int,
        session_id: int,
        activity_id: int,
        closes_at: datetime
    ) -> str:
        """
        Generate a signed JWT token for attendance QR code.
        
        The token contains window/session/activity IDs and expires when
        the window closes. This is more secure than random tokens as it
        can be verified without database lookup.
        
        Args:
            window_id: The attendance window ID
            session_id: The activity session ID
            activity_id: The activity ID
            closes_at: When the window closes (token expiry)
        
        Returns:
            Signed JWT token string
        """
        return create_attendance_token(
            window_id=window_id,
            session_id=session_id,
            activity_id=activity_id,
            expires_at=closes_at
        )
    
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
        from app.services.team_registration_service import ensure_team_registration_current
        await ensure_team_registration_current(session, activity_id)

        stmt = select(ActivityRegistration).where(
            ActivityRegistration.student_id == student_id,
            ActivityRegistration.activity_id == activity_id,
            ActivityRegistration.status == RegistrationStatus.REGISTERED
        )
        result = await session.exec(stmt)
        registration = result.first()
        return registration is not None

    @staticmethod
    async def _ensure_walk_in_registration(
        session: AsyncSession, activity: Activity, window: AttendanceWindow, student_id: int,
    ) -> None:
        """Join the same transaction as the verified attendance mark and scan log."""
        assert activity.id is not None
        clustered = await is_clustered_activity(session, activity)
        if clustered:
            # Clustered walk-in serializes strictly under the Host root lock first,
            # then target walk-in role W, preventing any deadlock against concurrent
            # registrations/withdrawals/Host cancellations.
            _host, activity, _ = await lock_cluster_activity(session, activity.id)
        else:
            # Standalone walk-in uses shared locks so concurrent check-ins on the same
            # activity do not serialize against each other while still serializing with
            # cancellation, session edits, and closing/deleting the window.
            await session.refresh(activity, with_for_update={"read": True})

        window = (await session.exec(
            select(AttendanceWindow).where(AttendanceWindow.id == window.id)
            .with_for_update(read=True).execution_options(populate_existing=True)
        )).first()
        if not window:
            raise NotFoundError("Attendance window not found.")
        activity_session = await session.get(ActivitySession, window.session_id, populate_existing=True)
        AttendanceService._validate_walk_in_window(activity, activity_session, window)

        if clustered and activity_session is not None:
            eligible_ids = await get_session_eligible_activity_ids(session, activity_session)
            if activity.id not in eligible_ids:
                raise AuthorizationError(
                    "Walk-in registration is not eligible for this session.",
                    details={
                        "error_code": "ROLE_NOT_ELIGIBLE_FOR_SESSION",
                        "code": "ROLE_NOT_ELIGIBLE_FOR_SESSION",
                    },
                )
            await assert_student_can_join_role(session, activity.id, student_id)

        status = await AttendanceService._walk_in_registration_status(session, activity, student_id)
        if status is None:
            inserted = await session.exec(
                insert(ActivityRegistration)
                .values(activity_id=activity.id, student_id=student_id,
                        status=RegistrationStatus.REGISTERED, source=RegistrationSource.WALK_IN)
                .on_conflict_do_nothing(constraint="uq_activity_student")
                .returning(ActivityRegistration.id)
            )
            if inserted.first() is None:
                await AttendanceService._walk_in_registration_status(session, activity, student_id)

    @staticmethod
    async def _resolve_cluster_check_in(
        session: AsyncSession,
        activity_session: ActivitySession,
        window: AttendanceWindow,
        student_id: int,
    ) -> tuple[Activity, bool]:
        """Resolve which cluster activity authorizes `student_id` on `activity_session`.

        Shared by Volunteer Rotating QR (`mark_attendance_volunteer`) and Volunteer
        Manual Mark (`mark_attendance_manual`).

        Returns `(matched_activity, needs_walk_in_enroll)`.
        """
        from app.models.enums import WaitlistStatus
        from app.models.registration_waitlist import RegistrationWaitlist
        from app.models.team_registration import (
            ACTIVE_TEAM_STATUSES,
            ActivityTeam,
            ActivityTeamMembership,
        )

        host_id = activity_session.activity_id
        await ensure_cluster_teams_current(session, host_id)

        eligible_activity_ids = await get_session_eligible_activity_ids(
            session, activity_session
        )
        _, cluster_members = await get_cluster_members(session, host_id)
        member_by_id = {int(m.id): m for m in cluster_members if m.id is not None}
        eligible_set = set(eligible_activity_ids)

        # 1. Student already holds an active REGISTERED record in an eligible role
        if eligible_activity_ids:
            reg = (
                await session.exec(
                    select(ActivityRegistration)
                    .where(
                        ActivityRegistration.student_id == student_id,
                        ActivityRegistration.activity_id.in_(eligible_activity_ids),
                        ActivityRegistration.status == RegistrationStatus.REGISTERED,
                    )
                    .order_by(ActivityRegistration.activity_id.asc())
                    .limit(1)
                )
            ).first()
            if reg is not None and reg.activity_id in member_by_id:
                return member_by_id[reg.activity_id], False

        # 2. Check if student holds an active role in a NON-eligible sibling role
        non_eligible_ids = [aid for aid in member_by_id.keys() if aid not in eligible_set]
        if non_eligible_ids:
            non_elig_reg = (
                await session.exec(
                    select(ActivityRegistration.activity_id)
                    .where(
                        ActivityRegistration.student_id == student_id,
                        ActivityRegistration.activity_id.in_(non_eligible_ids),
                        ActivityRegistration.status.in_(ACTIVE_REGISTRATION_STATUSES),
                    )
                    .limit(1)
                )
            ).first()
            non_elig_wl = (
                None
                if non_elig_reg is not None
                else (
                    await session.exec(
                        select(RegistrationWaitlist.activity_id)
                        .where(
                            RegistrationWaitlist.student_id == student_id,
                            RegistrationWaitlist.activity_id.in_(non_eligible_ids),
                            RegistrationWaitlist.status == WaitlistStatus.WAITING,
                        )
                        .limit(1)
                    )
                ).first()
            )
            non_elig_team = (
                None
                if (non_elig_reg is not None or non_elig_wl is not None)
                else (
                    await session.exec(
                        select(ActivityTeamMembership.activity_id)
                        .join(ActivityTeam, ActivityTeam.id == ActivityTeamMembership.team_id)
                        .where(
                            ActivityTeamMembership.student_id == student_id,
                            ActivityTeamMembership.activity_id.in_(non_eligible_ids),
                            ActivityTeamMembership.left_at.is_(None),
                            ActivityTeam.status.in_(ACTIVE_TEAM_STATUSES),
                        )
                        .limit(1)
                    )
                ).first()
            )
            if non_elig_reg is not None or non_elig_wl is not None or non_elig_team is not None:
                raise AuthorizationError(
                    "Your role is not eligible to check in for this session.",
                    details={
                        "error_code": "ROLE_NOT_ELIGIBLE_FOR_SESSION",
                        "code": "ROLE_NOT_ELIGIBLE_FOR_SESSION",
                    },
                )

        # 3. Check if student was manually cancelled by an organizer in ANY cluster role
        all_cluster_ids = list(member_by_id.keys())
        if len(all_cluster_ids) > 1:
            manual_cancel = (
                await session.exec(
                    select(ActivityRegistration.id)
                    .where(
                        ActivityRegistration.student_id == student_id,
                        ActivityRegistration.activity_id.in_(all_cluster_ids),
                        ActivityRegistration.status == RegistrationStatus.CANCELLED,
                        ActivityRegistration.cancelled_by.is_not(None),
                        (ActivityRegistration.cancellation_reason.is_(None))
                        | (ActivityRegistration.cancellation_reason != "LEADER_REMOVAL"),
                    )
                    .limit(1)
                )
            ).first()
            if manual_cancel is not None:
                raise AuthorizationError(
                    "Your registration for this event was cancelled by an organizer.",
                    details={
                        "error_code": "CANCELLED_FROM_EVENT",
                        "code": "CANCELLED_FROM_EVENT",
                    },
                )

        # 4. Walk-in fallback: find a PUBLISHED/ACTIVE WALK_IN role eligible for this session
        walk_in_role = next(
            (
                member_by_id[aid]
                for aid in eligible_activity_ids
                if aid in member_by_id
                and member_by_id[aid].entry_mode == ActivityEntryMode.WALK_IN
                and member_by_id[aid].status in LIVE_CLUSTER_STATUSES
            ),
            None,
        )
        if walk_in_role is None:
            # Also check if standalone WALK_IN activity is non-live (preserve walk-in error)
            standalone_walk_in = next(
                (
                    member_by_id[aid]
                    for aid in eligible_activity_ids
                    if aid in member_by_id
                    and member_by_id[aid].entry_mode == ActivityEntryMode.WALK_IN
                ),
                None,
            )
            if standalone_walk_in is not None and len(all_cluster_ids) == 1:
                return standalone_walk_in, True
            raise AuthorizationError(
                "You are not registered for this activity.",
                details={
                    "error_code": "NOT_REGISTERED",
                    "code": "NOT_REGISTERED",
                    "hint": "You need to register for this activity before marking attendance.",
                },
            )

        assert walk_in_role.id is not None
        # Ensure student does not hold an active pending/waitlisted role in a sibling
        other_active = await find_other_active_role(session, walk_in_role.id, student_id)
        if other_active is not None:
            raise ConflictError(
                f"You already hold an active role ('{other_active.role_label}') in this event.",
                details={
                    "error_code": "ALREADY_IN_OTHER_ROLE",
                    "code": "ALREADY_IN_OTHER_ROLE",
                    "active_activity_id": other_active.activity_id,
                    "active_role_label": other_active.role_label,
                },
            )
        return walk_in_role, True

    @staticmethod
    async def _walk_in_registration_status(
        session: AsyncSession, activity: Activity, student_id: int,
    ) -> RegistrationStatus | None:
        from app.services.block_service import BlockService

        stmt = select(ActivityRegistration.status).where(
            ActivityRegistration.activity_id == activity.id,
            ActivityRegistration.student_id == student_id,
        )
        status = (await session.exec(stmt)).first()
        if status is None:
            await BlockService.assert_not_blocked_db(session, activity.org_id, student_id)
        elif status != RegistrationStatus.REGISTERED:
            raise AuthorizationError("This student's participation is no longer active.")
        return status

    @staticmethod
    def _validate_walk_in_window(
        activity: Activity, activity_session: ActivitySession | None, window: AttendanceWindow,
    ) -> None:
        if (
            activity.status not in (ActivityStatus.PUBLISHED, ActivityStatus.ACTIVE)
            or not activity_session or activity_session.status == SessionStatus.CANCELLED
        ):
            raise ValidationError("This walk-in activity is unavailable for check-in.")
        if window.attendance_mode != AttendanceMode.VOLUNTEER:
            raise ValidationError("Walk-in activities require volunteer verification.")
        now = datetime.now(timezone.utc)
        if now < window.opens_at:
            raise ValidationError("This attendance window is not yet open.")
        if not window.is_active or now > window.closes_at:
            raise ValidationError("This attendance window has closed.")

    @staticmethod
    async def _require_static_check_in(session: AsyncSession, activity: Activity | None) -> None:
        if activity is None:
            return
        if activity.entry_mode == ActivityEntryMode.WALK_IN:
            raise ValidationError("Walk-in activities require volunteer verification.")
        if await is_clustered_activity(session, activity):
            raise ValidationError(
                "Multi-role activities require volunteer verification.",
                details={
                    "error_code": "VOLUNTEER_VERIFICATION_REQUIRED",
                    "code": "VOLUNTEER_VERIFICATION_REQUIRED",
                },
            )

    # ==================== Session Completion Logic ====================
    # 
    # IMPORTANT BUSINESS RULE: A session is "complete" when a student has
    # scanned ALL windows in that session, not just ANY window.
    # 
    # This is critical for anti-cheating:
    # - Multiple windows per session (check-in, midday, check-out) ensure
    #   students actually attended throughout the entire session.
    # - A student who only shows up briefly to scan once and leaves should
    #   NOT be considered as having "completed" the session.
    # 
    # This rule affects:
    # - Student progress display
    # - Stamp eligibility calculations
    # - Session attendance reports
    # ====================================================================
    
    @staticmethod
    def _is_session_complete(
        session_id: int,
        scanned_window_ids: set[int],
        windows_by_session: dict[int, list[AttendanceWindow]]
    ) -> bool:
        """
        Determine if a student has completed a session.
        
        A session is complete when the student has scanned ALL windows
        in that session. This is the anti-cheating rule that ensures
        students attend throughout the entire session.
        
        Args:
            session_id: The session ID to check
            scanned_window_ids: Set of window IDs the student has scanned
            windows_by_session: Mapping of session_id -> list of windows
        
        Returns:
            True if all windows in the session were scanned, False otherwise
        """
        windows = windows_by_session.get(session_id, [])
        if not windows:
            return False
        
        # Get all window IDs for this session (only those with valid IDs)
        required_window_ids = {w.id for w in windows if w.id is not None}
        
        # Session is complete only if ALL windows are scanned
        return required_window_ids.issubset(scanned_window_ids)
    
    @staticmethod
    def _get_completed_sessions(
        scanned_window_ids: set[int],
        windows_by_session: dict[int, list[AttendanceWindow]]
    ) -> set[int]:
        """
        Get set of session IDs that the student has completed.
        
        Uses _is_session_complete() to check each session.
        
        Args:
            scanned_window_ids: Set of window IDs the student has scanned
            windows_by_session: Mapping of session_id -> list of windows
        
        Returns:
            Set of session IDs where all windows were scanned
        """
        completed = set()
        for session_id in windows_by_session.keys():
            if AttendanceService._is_session_complete(
                session_id=session_id,
                scanned_window_ids=scanned_window_ids,
                windows_by_session=windows_by_session
            ):
                completed.add(session_id)
        return completed
    
    @staticmethod
    async def create_window(
        session: AsyncSession,
        session_id: int,
        request: AttendanceWindowCreateRequest
    ) -> AttendanceWindow:
        """
        Create an attendance window for a session.
        Supports both pre-scheduled and live/ad-hoc creation.
        
        **Guardrails**:
        - Attendance windows must be completely within session start and end times
        - Cannot extend outside the session boundary
        - Meaningful validation messages for all failure cases
        
        Args:
            session: Database session
            session_id: ActivitySession ID
            request: Window creation data
            
        Returns:
            Created AttendanceWindow object
            
        Raises:
            NotFoundError: If session doesn't exist
            ValidationError: If request is invalid or outside session boundaries
        """
        # Fetch session
        activity_session = await session.get(ActivitySession, session_id)
        if not activity_session:
            raise NotFoundError(f"Session with id {session_id} not found")
        activity = await session.get(Activity, activity_session.activity_id)
        if activity.entry_mode == ActivityEntryMode.WALK_IN and request.attendance_mode != AttendanceMode.VOLUNTEER:
            raise ValidationError("Walk-in activities require volunteer attendance windows.")
        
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
            
            # GUARDRAIL: Validate live window is within session time boundaries
            if opens_at < activity_session.start_time - timedelta(minutes=ATTENDANCE_EARLY_OPENING_MINUTES):
                raise ValidationError(
                    f"Cannot create live window. Current time ({opens_at.strftime('%H:%M:%S')}) "
                    f"is more than {ATTENDANCE_EARLY_OPENING_MINUTES} minutes before session start time "
                    f"({activity_session.start_time.strftime('%H:%M:%S')})."
                )
            
            if closes_at > activity_session.end_time + timedelta(hours=1):
                raise ValidationError(
                    f"Cannot create live window. Closing time would be {closes_at.strftime('%H:%M:%S')}, "
                    f"which exceeds one hour after session end "
                    f"({(activity_session.end_time + timedelta(hours=1)).strftime('%H:%M:%S')}). "
                    f"Please use a shorter duration ({((activity_session.end_time + timedelta(hours=1)) - opens_at).total_seconds() / 60:.0f} minutes max)."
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
                    f"Window close time ({closes_at.strftime('%H:%M:%S')}) must be after open time ({opens_at.strftime('%H:%M:%S')})."
                )
            
            # Validate maximum duration (24 hours)
            max_duration = timedelta(hours=24)
            if closes_at - opens_at > max_duration:
                raise ValidationError(
                    f"Window duration cannot exceed 24 hours. "
                    f"Requested duration: {(closes_at - opens_at).total_seconds() / 3600:.1f} hours."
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
            
            # GUARDRAIL: Validate window is within session time boundaries
            if opens_at < activity_session.start_time - timedelta(minutes=ATTENDANCE_EARLY_OPENING_MINUTES):
                raise ValidationError(
                    f"Window cannot open more than {ATTENDANCE_EARLY_OPENING_MINUTES} minutes before session start. "
                    f"Requested: {opens_at.strftime('%H:%M:%S')}, "
                    f"Session starts at: {activity_session.start_time.strftime('%H:%M:%S')}."
                )
            
            if closes_at > activity_session.end_time:
                raise ValidationError(
                    f"Window cannot close after session end. "
                    f"Requested: {closes_at.strftime('%H:%M:%S')}, "
                    f"Session ends at: {activity_session.end_time.strftime('%H:%M:%S')}."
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
        
        # Generate short, secure QR token
        qr_token = AttendanceService.generate_qr_token()
        
        window = AttendanceWindow(
            session_id=session_id,
            window_number=next_window_number,
            qr_token=qr_token,
            opens_at=opens_at,
            closes_at=closes_at,
            is_active=True,
            attendance_mode=request.attendance_mode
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
        await AttendanceService._require_static_check_in(
            session, await session.get(Activity, activity_session.activity_id)
        )
        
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
        window_opens = ensure_timezone_aware(window.opens_at)
        window_closes = ensure_timezone_aware(window.closes_at)
        assert window_opens is not None, "Window opens_at should not be None"
        assert window_closes is not None, "Window closes_at should not be None"
        
        if now < window_opens:
            raise ValidationError("This QR code is not yet active. Please wait.")
        
        if now > window_closes:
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
            matched_activity_id=activity_session.activity_id,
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
    
    # ==================== Mobile App Endpoints (Signed Token) ====================
    
    @staticmethod
    async def check_eligibility(
        session: AsyncSession,
        token: str,
        student_id: int
    ) -> AttendanceEligibilityResponse:
        """
        Check if a student can mark attendance for a given QR token.
        
        This is a lightweight check that returns status without recording anything.
        Used by mobile app to determine what UI to show.
        
        Args:
            session: Database session
            token: The signed JWT token from QR code
            student_id: Student ID to check
        
        Returns:
            AttendanceEligibilityResponse with status
        
        Note:
            This method does NOT raise exceptions for business logic errors.
            Instead, it returns appropriate status in the response.
            Only raises for truly unexpected errors.
        """
        # 1. Try to find window by token directly (for new short tokens)
        stmt = select(AttendanceWindow).where(
            AttendanceWindow.qr_token == token
        )
        result = await session.exec(stmt)
        window = result.first()
        activity_id = None
        
        # If not found, try JWT decode (backward compatibility with old tokens)
        if not window:
            try:
                payload = decode_attendance_token(token)
                window = await session.get(AttendanceWindow, payload.window_id)
                activity_id = payload.activity_id
            except ValidationError as e:
                return AttendanceEligibilityResponse(
                    status="invalid_token",
                    message=str(e)
                )
        
        # 2. Verify window exists
        if not window:
            return AttendanceEligibilityResponse(
                status="invalid_token",
                message="Invalid QR code."
            )
        
        # Get activity_id from window's session if not from JWT
        if activity_id is None:
            activity_session = await session.get(ActivitySession, window.session_id)
            if not activity_session:
                return AttendanceEligibilityResponse(
                    status="invalid_token",
                    message="Invalid QR code."
                )
            activity_id = activity_session.activity_id
        
        activity = await session.get(Activity, activity_id)
        if activity and await is_clustered_activity(session, activity):
            raise ValidationError(
                "Multi-role activities require volunteer verification.",
                details={
                    "error_code": "VOLUNTEER_VERIFICATION_REQUIRED",
                    "code": "VOLUNTEER_VERIFICATION_REQUIRED",
                },
            )
        if activity and activity.entry_mode == ActivityEntryMode.WALK_IN:
            return AttendanceEligibilityResponse(
                status="invalid_token", message="Scan the volunteer's rotating QR code to check in."
            )

        # 3. Check if student is registered for this activity
        is_registered = await AttendanceService.check_student_registration(
            session=session,
            student_id=student_id,
            activity_id=activity_id
        )
        if not is_registered:
            return AttendanceEligibilityResponse(
                status="not_enrolled",
                message="You are not registered for this activity."
            )
        
        # 4. Check if already marked
        stmt = select(AttendanceCheck).where(
            AttendanceCheck.student_id == student_id,
            AttendanceCheck.window_id == window.id
        )
        result = await session.exec(stmt)
        existing_check = result.first()
        
        if existing_check:
            return AttendanceEligibilityResponse(
                status="completed",
                marked_at=existing_check.scanned_at
            )
        
        # 5. Check if window is active
        if not window.is_active:
            return AttendanceEligibilityResponse(
                status="window_closed",
                message="This attendance window has been closed."
            )
        
        # 6. Check time window
        now = datetime.now(timezone.utc)
        window_opens = ensure_timezone_aware(window.opens_at)
        window_closes = ensure_timezone_aware(window.closes_at)
        assert window_opens is not None, "Window opens_at should not be None"
        assert window_closes is not None, "Window closes_at should not be None"
        print(f"Now: {now}, Opens: {window_opens}, Closes: {window_closes}") 
        if now < window_opens:
            return AttendanceEligibilityResponse(
                status="window_not_open",
                message="This QR code is not yet active. Please wait."
            )
        
        if now > window_closes:
            return AttendanceEligibilityResponse(
                status="window_closed",
                message="The attendance window has closed."
            )
        
        # All checks passed - student can mark attendance
        return AttendanceEligibilityResponse(
            status="ready"
        )
    
    @staticmethod
    async def mark_attendance_with_token(
        session: AsyncSession,
        token: str,
        student_id: int,
        device_info: Optional[str] = None
    ) -> AttendanceMarkResponse:
        """
        Mark attendance using a signed JWT token.
        
        This is called after the user completes the math puzzle on frontend.
        Performs all validation checks and records attendance if valid.
        
        Args:
            session: Database session
            token: The signed JWT token from QR code
            student_id: Student ID marking attendance
            device_info: Optional device info for audit trail
        
        Returns:
            AttendanceMarkResponse with success status and timestamp
        
        Raises:
            ValidationError: If token is invalid or window is closed
            AuthorizationError: If student is not registered
            ConflictError: If already marked
        """
        # 1. Try to find window by token directly (for new short tokens)
        stmt = select(AttendanceWindow).where(
            AttendanceWindow.qr_token == token
        )
        result = await session.exec(stmt)
        window = result.first()
        activity_id = None
        
        # If not found, try JWT decode (backward compatibility with old tokens)
        if not window:
            try:
                payload = decode_attendance_token(token)
                window = await session.get(AttendanceWindow, payload.window_id)
                activity_id = payload.activity_id
            except ValidationError:
                raise ValidationError("Invalid QR code.")
        
        # 2. Verify window exists
        if not window:
            raise ValidationError("Invalid QR code.")
        
        # Get activity_session for response metadata and activity_id fallback
        activity_session = await session.get(ActivitySession, window.session_id)
        if not activity_session:
            raise ValidationError("Invalid QR code.")
        if activity_id is None:
            activity_id = activity_session.activity_id
        
        await AttendanceService._require_static_check_in(
            session, await session.get(Activity, activity_id)
        )

        # 3. Verify attendance mode (STATIC_QR only)
        if window.attendance_mode != AttendanceMode.STATIC_QR:
            raise ValidationError(
                "This window uses volunteer mode. Use volunteer scanning.",
                details={
                    "error_code": "WRONG_ATTENDANCE_MODE",
                    "expected": AttendanceMode.STATIC_QR,
                    "actual": window.attendance_mode,
                    "hint": "Ask the volunteer to show their QR code."
                }
            )

        # 4. Check if student is registered
        is_registered = await AttendanceService.check_student_registration(
            session=session,
            student_id=student_id,
            activity_id=activity_id
        )
        if not is_registered:
            raise AuthorizationError("You are not registered for this activity.")
        
        # 5. Check if window is active
        if not window.is_active:
            raise ValidationError("This attendance window has been closed.")
        
        # 6. Check time window
        now = datetime.now(timezone.utc)
        window_opens = ensure_timezone_aware(window.opens_at)
        window_closes = ensure_timezone_aware(window.closes_at)
        assert window_opens is not None, "Window opens_at should not be None"
        assert window_closes is not None, "Window closes_at should not be None"
        
        if now < window_opens:
            raise ValidationError("This QR code is not yet active. Please wait.")
        
        if now > window_closes:
            raise ValidationError("The attendance window has closed.")
        
        # 7. Check for duplicate
        stmt = select(AttendanceCheck).where(
            AttendanceCheck.student_id == student_id,
            AttendanceCheck.window_id == window.id
        )
        result = await session.exec(stmt)
        existing_check = result.first()
        
        if existing_check:
            raise ConflictError("You have already marked attendance for this window.")
        
        # 8. Record attendance
        attendance_check = AttendanceCheck(
            student_id=student_id,
            window_id=window.id,  # type: ignore[arg-type]
            matched_activity_id=activity_id,
            device_info=device_info,
            is_valid=True
        )
        
        try:
            session.add(attendance_check)
            await session.commit()
            await session.refresh(attendance_check)
        except IntegrityError:
            await session.rollback()
            raise ConflictError("You have already marked attendance for this window.")
        
        return AttendanceMarkResponse(
            success=True,
            marked_at=attendance_check.scanned_at,
            message="Attendance marked successfully!",
            matched_activity_id=activity_id,
            session_number=activity_session.session_number,
            window_number=window.window_number,
        )

    @staticmethod
    async def mark_attendance_volunteer(
        session: AsyncSession,
        window_id: int,
        volunteer_id: int,
        token: str,
        student_id: int,
        device_info: Optional[str] = None
    ) -> AttendanceMarkResponse:
        """
        Mark attendance using a volunteer's rotating QR code.
        
        This is called when a student scans a volunteer's rotating QR.
        Validates the HMAC token and records attendance with volunteer tracking.
        
        Args:
            session: Database session
            window_id: Attendance window ID from QR
            volunteer_id: Volunteer's student ID from QR
            token: HMAC token from QR
            student_id: Student ID marking attendance
            device_info: Optional device info for audit trail
        
        Returns:
            AttendanceMarkResponse with success status and volunteer name
        
        Raises:
            ValidationError: If token is invalid or window is closed
            AuthorizationError: If student is not registered
            ConflictError: If already marked
            NotFoundError: If window or volunteer not found
        """
        from app.models import SessionVolunteer, VolunteerScanLog, VerificationMode
        from app.services.volunteer_service import VolunteerService
        from sqlalchemy.orm import selectinload
        
        # 1. Get window first (needed for early duplicate check)
        window = await session.get(AttendanceWindow, window_id)
        if not window:
            raise NotFoundError(
                "Invalid QR code.",
                details={
                    "error_code": "WINDOW_NOT_FOUND",
                    "hint": "This QR code may be outdated. Ask the volunteer to refresh their QR display."
                }
            )
        

        stmt = select(AttendanceCheck).where(
            AttendanceCheck.student_id == student_id,
            AttendanceCheck.window_id == window.id
        )
        result = await session.exec(stmt)
        existing_check = result.first()
        
        if existing_check:
            raise ConflictError(
                "You have already marked attendance for this window.",
                details={
                    "error_code": "ALREADY_MARKED",
                    "hint": "Your attendance was already recorded successfully.",
                    "marked_at": existing_check.scanned_at.isoformat() if existing_check.scanned_at else None
                }
            )
        
        # 3. Validate volunteer token (now that we know they haven't marked yet)
        volunteer = await VolunteerService.validate_volunteer_token(
            session=session,
            window_id=window_id,
            volunteer_id=volunteer_id,
            provided_token=token,
        )
        
        # 4. Get Host session for this window
        activity_session = await session.get(ActivitySession, window.session_id)
        if not activity_session:
            raise ValidationError(
                "Invalid QR code.",
                details={
                    "error_code": "SESSION_NOT_FOUND",
                    "hint": "The session for this QR code no longer exists."
                }
            )
        
        # 5. Verify attendance mode (VOLUNTEER only)
        if window.attendance_mode != AttendanceMode.VOLUNTEER:
            raise ValidationError(
                "This window uses static QR mode. Scan the projected QR code.",
                details={
                    "error_code": "WRONG_ATTENDANCE_MODE",
                    "expected": AttendanceMode.VOLUNTEER,
                    "actual": window.attendance_mode,
                    "hint": "Find the static QR display for this session."
                }
            )

        # 6. Resolve cluster role authorization (registered or walk-in fallback)
        matched_activity, needs_walk_in = await AttendanceService._resolve_cluster_check_in(
            session=session,
            activity_session=activity_session,
            window=window,
            student_id=student_id,
        )
        assert matched_activity.id is not None
        
        # 7. Check if window is active
        if not window.is_active:
            raise ValidationError(
                "This attendance window has been closed.",
                details={
                    "error_code": "WINDOW_CLOSED",
                    "hint": "The organizer has closed this attendance window."
                }
            )
        
        # 8. Check time window
        now = datetime.now(timezone.utc)
        window_opens = ensure_timezone_aware(window.opens_at)
        window_closes = ensure_timezone_aware(window.closes_at)
        assert window_opens is not None, "Window opens_at should not be None"
        assert window_closes is not None, "Window closes_at should not be None"
        
        if now < window_opens:
            raise ValidationError(
                "This QR code is not yet active. Please wait.",
                details={
                    "error_code": "WINDOW_NOT_OPEN",
                    "hint": f"Attendance opens at {window_opens.isoformat()}. Please wait.",
                    "opens_at": window_opens.isoformat()
                }
            )
        
        if now > window_closes:
            raise ValidationError(
                "The attendance window has closed.",
                details={
                    "error_code": "WINDOW_EXPIRED",
                    "hint": "This attendance period has ended. Contact the organizer if you believe this is an error.",
                    "closed_at": window_closes.isoformat()
                }
            )
        
        # 9. Record attendance with volunteer verification (duplicate check done at step 2)
        attendance_check = AttendanceCheck(
            student_id=student_id,
            window_id=window.id,  # type: ignore[arg-type]
            matched_activity_id=matched_activity.id,
            device_info=device_info,
            is_valid=True,
            verified_by_student_id=volunteer_id,
            verification_mode=VerificationMode.VOLUNTEER_VERIFIED,
        )
        
        try:
            if needs_walk_in:
                await AttendanceService._ensure_walk_in_registration(
                    session, matched_activity, window, student_id
                )
            session.add(attendance_check)
            await session.flush()
            
            # 10. Create volunteer scan log for analytics
            assert attendance_check.id is not None
            assert volunteer.id is not None
            scan_log = VolunteerScanLog(
                session_volunteer_id=volunteer.id,
                attendance_check_id=attendance_check.id,
                window_id=window_id,
                scanned_student_id=student_id,
            )
            session.add(scan_log)
            
            await session.commit()
            await session.refresh(attendance_check)
        except IntegrityError as exc:
            await session.rollback()
            from app.api.exception_handlers import _extract_pg_constraint_name

            constraint = _extract_pg_constraint_name(exc) or ""
            orig_text = str(getattr(exc, "orig", exc))
            if constraint == "ck_cluster_single_active_role" or "ck_cluster_single_active_role" in orig_text:
                raise ConflictError(
                    "You already hold an active role in this event.",
                    details={
                        "error_code": "ALREADY_IN_OTHER_ROLE",
                        "code": "ALREADY_IN_OTHER_ROLE",
                    },
                )
            if (
                constraint == "ck_attendance_check_matched_activity"
                or "ck_attendance_check_matched_activity" in orig_text
            ):
                raise AuthorizationError(
                    "Your role is not eligible for this session.",
                    details={
                        "error_code": "ROLE_NOT_ELIGIBLE_FOR_SESSION",
                        "code": "ROLE_NOT_ELIGIBLE_FOR_SESSION",
                    },
                )
            if (
                constraint == "idx_attendance_checks_unique_window_student"
                or "idx_attendance_checks_unique_window_student" in orig_text
            ):
                raise ConflictError("You have already marked attendance for this window.")
            raise
        
        # Get volunteer's name for response
        volunteer_with_student = await session.exec(
            select(SessionVolunteer)
            .options(selectinload(SessionVolunteer.student).selectinload(Student.user))
            .where(SessionVolunteer.id == volunteer.id)
        )
        vol = volunteer_with_student.first()
        volunteer_name = vol.student.user.name if vol else "Volunteer"
        role_label = matched_activity.role_label
        msg = f"Checked in as {role_label}!" if role_label else "Attendance marked successfully!"
        
        return AttendanceMarkResponse(
            success=True,
            marked_at=attendance_check.scanned_at,
            message=msg,
            verified_by=volunteer_name,
            matched_activity_id=matched_activity.id,
            role_label=role_label,
            session_number=activity_session.session_number,
            window_number=window.window_number,
        )

    @staticmethod
    async def mark_attendance_manual(
        session: AsyncSession,
        session_id: int,
        window_id: int,
        volunteer_id: int,
        student_number: str,
        device_info: Optional[str] = None
    ) -> AttendanceMarkResponse:
        """
        Manually mark attendance for a student as an assigned volunteer.

        Used when a student cannot scan the QR code themselves (dead phone,
        failed camera, no network, etc.). A volunteer of the session enters the
        student's university ID and marks the window for them. For a walk-in,
        the first verified mark also creates the activity registration.

        The resulting AttendanceCheck is recorded as VOLUNTEER_VERIFIED, exactly
        like a volunteer QR scan, and a VolunteerScanLog entry is created for
        analytics. Manual entries are distinguishable from QR scans because they
        have no token_interval (QR scans always carry a TOTP interval).

        Args:
            session: Database session
            session_id: The volunteer's session ID (authorization context)
            window_id: Attendance window to mark
            volunteer_id: Volunteer's student ID (who is doing the marking)
            student_number: University student ID of the student to mark
            device_info: Optional device info (User-Agent) for audit trail

        Returns:
            AttendanceMarkResponse with success status and volunteer name

        Raises:
            NotFoundError: If window/session/student not found or window not in session
            AuthorizationError: If student is not registered for the activity
            ValidationError: If window is closed or outside its time range
            ConflictError: If student already marked for this window
        """
        from app.models import SessionVolunteer, VolunteerScanLog, VerificationMode
        from sqlalchemy.orm import selectinload

        # 1. Get window
        window = await session.get(AttendanceWindow, window_id)
        if not window:
            raise NotFoundError(
                "Attendance window not found.",
                details={
                    "error_code": "WINDOW_NOT_FOUND",
                    "hint": "Refresh the volunteer home screen and try again."
                }
            )

        # 2. Ensure the window belongs to the volunteer's session
        if window.session_id != session_id:
            raise NotFoundError(
                "Attendance window does not belong to this session.",
                details={
                    "error_code": "WINDOW_SESSION_MISMATCH",
                    "hint": "Refresh the volunteer home screen and try again."
                }
            )

        # 3. Resolve the student by university student number
        student_stmt = select(Student).where(Student.student_id == student_number)
        result = await session.exec(student_stmt)
        student = result.first()
        if not student or student.id is None:
            raise NotFoundError(
                "No student found with that student number.",
                details={
                    "error_code": "STUDENT_NOT_FOUND",
                    "hint": "Check the student number and try again."
                }
            )
        student_id = student.id

        # 4. Early duplicate check (student already marked for this window)
        stmt = select(AttendanceCheck).where(
            AttendanceCheck.student_id == student_id,
            AttendanceCheck.window_id == window.id
        )
        result = await session.exec(stmt)
        existing_check = result.first()

        if existing_check:
            raise ConflictError(
                "This student has already been marked for this window.",
                details={
                    "error_code": "ALREADY_MARKED",
                    "marked_at": existing_check.scanned_at.isoformat() if existing_check.scanned_at else None
                }
            )

        # 5. Get Host session for this window
        activity_session = await session.get(ActivitySession, window.session_id)
        if not activity_session:
            raise NotFoundError(
                "Session not found for this window.",
                details={"error_code": "SESSION_NOT_FOUND"}
            )

        # 6. Resolve cluster role authorization (registered or walk-in fallback)
        matched_activity, needs_walk_in = await AttendanceService._resolve_cluster_check_in(
            session=session,
            activity_session=activity_session,
            window=window,
            student_id=student_id,
        )
        assert matched_activity.id is not None

        # 7. Window must be active
        if not window.is_active:
            raise ValidationError(
                "This attendance window has been closed.",
                details={
                    "error_code": "WINDOW_CLOSED",
                    "hint": "The organizer has closed this attendance window."
                }
            )

        # 8. Current time must be within the window's time range (strict)
        now = datetime.now(timezone.utc)
        window_opens = ensure_timezone_aware(window.opens_at)
        window_closes = ensure_timezone_aware(window.closes_at)
        assert window_opens is not None, "Window opens_at should not be None"
        assert window_closes is not None, "Window closes_at should not be None"

        if now < window_opens:
            raise ValidationError(
                "This attendance window is not yet open.",
                details={
                    "error_code": "WINDOW_NOT_OPEN",
                    "hint": f"Attendance opens at {window_opens.isoformat()}. Please wait.",
                    "opens_at": window_opens.isoformat()
                }
            )

        if now > window_closes:
            raise ValidationError(
                "The attendance window has closed.",
                details={
                    "error_code": "WINDOW_EXPIRED",
                    "hint": "This attendance period has ended. Ask the organizer to extend or reopen it.",
                    "closed_at": window_closes.isoformat()
                }
            )

        # 9. Resolve the volunteer's assignment (for the scan log + response name)
        volunteer_stmt = (
            select(SessionVolunteer)
            .options(selectinload(SessionVolunteer.student).selectinload(Student.user))
            .where(
                SessionVolunteer.session_id == session_id,
                SessionVolunteer.student_id == volunteer_id,
            )
        )
        result = await session.exec(volunteer_stmt)
        volunteer = result.first()
        if not volunteer or not volunteer.is_active:
            raise AuthorizationError(
                "You are not an active volunteer for this session.",
                details={"error_code": "NOT_A_VOLUNTEER"}
            )

        # 10. Record attendance as volunteer-verified
        attendance_check = AttendanceCheck(
            student_id=student_id,
            window_id=window.id,  # type: ignore[arg-type]
            matched_activity_id=matched_activity.id,
            device_info=device_info,
            is_valid=True,
            verified_by_student_id=volunteer_id,
            verification_mode=VerificationMode.VOLUNTEER_VERIFIED,
        )

        try:
            if needs_walk_in:
                await AttendanceService._ensure_walk_in_registration(
                    session, matched_activity, window, student_id
                )
            session.add(attendance_check)
            await session.flush()

            # 11. Create volunteer scan log (token_interval=None => manual entry)
            assert attendance_check.id is not None
            assert volunteer.id is not None
            scan_log = VolunteerScanLog(
                session_volunteer_id=volunteer.id,
                attendance_check_id=attendance_check.id,
                window_id=window_id,
                scanned_student_id=student_id,
            )
            session.add(scan_log)

            await session.commit()
            await session.refresh(attendance_check)
        except IntegrityError as exc:
            await session.rollback()
            from app.api.exception_handlers import _extract_pg_constraint_name

            constraint = _extract_pg_constraint_name(exc) or ""
            orig_text = str(getattr(exc, "orig", exc))
            if constraint == "ck_cluster_single_active_role" or "ck_cluster_single_active_role" in orig_text:
                raise ConflictError(
                    "This student already holds an active role in this event.",
                    details={
                        "error_code": "ALREADY_IN_OTHER_ROLE",
                        "code": "ALREADY_IN_OTHER_ROLE",
                    },
                )
            if (
                constraint == "ck_attendance_check_matched_activity"
                or "ck_attendance_check_matched_activity" in orig_text
            ):
                raise AuthorizationError(
                    "This student's role is not eligible for this session.",
                    details={
                        "error_code": "ROLE_NOT_ELIGIBLE_FOR_SESSION",
                        "code": "ROLE_NOT_ELIGIBLE_FOR_SESSION",
                    },
                )
            if (
                constraint == "idx_attendance_checks_unique_window_student"
                or "idx_attendance_checks_unique_window_student" in orig_text
            ):
                raise ConflictError("This student has already been marked for this window.")
            raise

        volunteer_name = volunteer.student.user.name if volunteer.student else "Volunteer"
        role_label = matched_activity.role_label
        msg = f"Checked in as {role_label}!" if role_label else "Attendance marked successfully!"

        return AttendanceMarkResponse(
            success=True,
            marked_at=attendance_check.scanned_at,
            message=msg,
            verified_by=volunteer_name,
            matched_activity_id=matched_activity.id,
            role_label=role_label,
            session_number=activity_session.session_number,
            window_number=window.window_number,
        )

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
        print(f"Deactivating window: {window.model_dump()}")        
        window.is_active = False
        session.add(window)
        await session.commit()
        await session.refresh(window)
        
        return window
    
    @staticmethod
    async def activate_window(
        session: AsyncSession,
        window_id: int
    ) -> AttendanceWindow:
        """
        Activate an attendance window (allows scans).
        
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
        
        window.is_active = True
        session.add(window)
        await session.commit()
        await session.refresh(window)
        
        return window
    
    @staticmethod
    async def extend_window(
        session: AsyncSession,
        window_id: int,
        additional_minutes: int
    ) -> AttendanceWindow:
        """
        Extend a window's closing time by adding minutes.
        
        Args:
            session: Database session
            window_id: AttendanceWindow ID
            additional_minutes: Minutes to add to closes_at
            
        Returns:
            Updated AttendanceWindow object
            
        Raises:
            NotFoundError: If window doesn't exist
        """
        window = await session.get(AttendanceWindow, window_id)
        if not window:
            raise NotFoundError(f"Window with id {window_id} not found")
        
        # Add the additional time to closes_at
        window.closes_at = window.closes_at + timedelta(minutes=additional_minutes)
        
        session.add(window)
        await session.commit()
        await session.refresh(window)
        
        return window
    
    @staticmethod
    async def delete_window(
        session: AsyncSession,
        window_id: int
    ) -> dict:
        """
        Delete an attendance window and all related records (CASCADE).
        
        Cascading deletes:
        - All AttendanceCheck records linked to this window
        - All VolunteerScanLog records linked to this window
        
        Args:
            session: Database session
            window_id: Window to delete
            
        Returns:
            Dict with deletion summary
            
        Raises:
            NotFoundError: If window doesn't exist
        """
        from app.models.attendance_check import AttendanceCheck
        from app.models.volunteer_scan_log import VolunteerScanLog
        
        # First verify window exists
        window = await session.get(AttendanceWindow, window_id)
        if not window:
            raise NotFoundError(f"Window with id {window_id} not found")
        
        # Count related records before deletion (for reporting)
        checks_stmt = select(func.count()).select_from(AttendanceCheck).where(
            AttendanceCheck.window_id == window_id
        )
        checks_result = await session.exec(checks_stmt)
        checks_count = checks_result.one()
        
        logs_stmt = select(func.count()).select_from(VolunteerScanLog).where(
            VolunteerScanLog.window_id == window_id
        )
        logs_result = await session.exec(logs_stmt)
        logs_count = logs_result.one()
        
        # Delete the window (CASCADE will handle related records)
        await session.delete(window)
        await session.commit()
        
        return {
            "message": f"Window {window_id} and all related records deleted successfully",
            "deleted_window_id": window_id,
            "deleted_checks_count": checks_count,
            "deleted_scan_logs_count": logs_count,
        }
    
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
        await ensure_cluster_teams_current(session, activity_id)

        activity = await session.get(Activity, activity_id)
        if not activity:
            raise NotFoundError(f"Activity with id {activity_id} not found")

        eligible_sessions = await get_eligible_sessions(
            session, activity_id, include_cancelled=False, with_windows=True
        )
        
        # Get all valid attendance checks matched to this role activity
        stmt = select(AttendanceCheck).where(
            AttendanceCheck.matched_activity_id == activity_id,
            AttendanceCheck.student_id == student_id,
            AttendanceCheck.is_valid == True,  # noqa: E712
        )
        result = await session.exec(stmt)
        student_checks = list(result.all())
        
        scanned_window_ids = {check.window_id for check in student_checks}
        windows_by_session: dict[int, list[AttendanceWindow]] = {}
        for act_sess in eligible_sessions:
            if act_sess.id is not None:
                windows_by_session[act_sess.id] = sorted(
                    list(act_sess.attendance_windows),
                    key=lambda w: w.window_number,
                )
        
        # Build response structure
        sessions_data = []
        total_windows = 0
        total_attended = 0
        completed_sessions = 0
        
        for activity_session in eligible_sessions:
            windows = windows_by_session.get(activity_session.id, []) if activity_session.id else []
            
            windows_data = []
            session_attended = 0
            
            for window in windows:
                attended = window.id in scanned_window_ids
                if attended:
                    session_attended += 1
                    total_attended += 1
                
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
            
            is_complete = AttendanceService._is_session_complete(
                session_id=activity_session.id,  # type: ignore
                scanned_window_ids=scanned_window_ids,
                windows_by_session=windows_by_session
            ) if activity_session.id else False
            
            if is_complete:
                completed_sessions += 1
            
            sessions_data.append({
                "session_id": activity_session.id,
                "session_number": activity_session.session_number,
                "session_date": activity_session.session_date.isoformat(),
                "start_time": activity_session.start_time.isoformat(),
                "end_time": activity_session.end_time.isoformat(),
                "total_windows": session_total,
                "attended_windows": session_attended,
                "is_complete": is_complete,
                "windows": windows_data
            })
        
        completed_session_numbers = [
            s["session_number"] for s in sessions_data if s["is_complete"]
        ]
        total_session_count = len(eligible_sessions)
        
        # Clustered child roles have no stamp rules (return no-op None)
        stamp_status = (
            None
            if activity.parent_activity_id is not None
            else await AttendanceService._get_student_stamp_status(
                session=session,
                activity_id=activity_id,
                student_id=student_id,
                completed_session_numbers=completed_session_numbers,
                total_sessions=total_session_count
            )
        )
        
        return {
            "activity_id": activity_id,
            "activity_title": activity.title,
            "is_competition": activity.required_platform_for_competition is not None,
            "required_platform": activity.required_platform_for_competition,
            "sessions": sessions_data,
            "summary": {
                "total_sessions": total_session_count,
                "completed_sessions": completed_sessions,
                "total_windows": total_windows,
                "attended_windows": total_attended
            },
            "stamp_status": stamp_status
        }
    
    @staticmethod
    async def _get_student_stamp_status(
        session: AsyncSession,
        activity_id: int,
        student_id: int,
        completed_session_numbers: list[int],
        total_sessions: int
    ) -> Optional[dict]:
        """
        Get stamp eligibility status for a student in an activity.
        
        Evaluates all stamp rules and returns:
        - Per-rule eligibility with progress messages
        - General stamp status (max 1 from ALL_SESSIONS, SESSION_RANGE, MANUAL)
        - Per-session stamp status
        - Already issued stamps
        
        Returns None if activity has no stamp rules.
        """
        # Get all stamp rules for this activity
        stmt = (
            select(StampRule)
            .where(StampRule.activity_id == activity_id)
            .order_by(StampRule.display_order)  # type: ignore[arg-type]
        )
        result = await session.exec(stmt)
        rules = list(result.all())
        
        if not rules:
            return None  # No stamp rules configured
        
        # Get all stamps already issued to this student for this activity
        stmt = (
            select(Stamp)
            .where(
                Stamp.activity_id == activity_id,
                Stamp.student_id == student_id,
                Stamp.is_revoked == False  # noqa: E712
            )
        )
        result = await session.exec(stmt)
        issued_stamps = list(result.all())
        
        # Create lookup: rule_id -> list of stamps
        stamps_by_rule: dict[int, list[Stamp]] = {}
        for stamp in issued_stamps:
            if stamp.stamp_rule_id not in stamps_by_rule:
                stamps_by_rule[stamp.stamp_rule_id] = []
            stamps_by_rule[stamp.stamp_rule_id].append(stamp)
        
        # Evaluate each rule
        rule_statuses = []
        general_stamp_eligible = False
        general_stamp_issued = False
        general_stamp_id = None
        general_stamp_rule_name = None
        general_stamp_earned_on = None
        first_eligible_general_rule_id = None
        
        per_session_stamps_eligible = 0
        per_session_stamps_issued = 0
        per_session_stamps_pending = 0
        
        for rule in rules:
            assert rule.id is not None, "Rule must have ID"
            
            # Evaluate eligibility
            is_eligible, reason = AttendanceService._evaluate_stamp_rule(
                rule=rule,
                attended_session_numbers=completed_session_numbers,
                total_sessions=total_sessions
            )
            
            # Check if already issued
            rule_stamps = stamps_by_rule.get(rule.id, [])
            is_issued = len(rule_stamps) > 0
            stamp_id = rule_stamps[0].id if rule_stamps else None
            earned_on = rule_stamps[0].earned_on if rule_stamps else None
            
            # Generate progress message based on rule type
            progress_message = AttendanceService._generate_progress_message(
                rule=rule,
                attended_session_numbers=completed_session_numbers,
                total_sessions=total_sessions,
                is_eligible=is_eligible,
                is_issued=is_issued
            )
            
            # Handle per-session vs general rules
            eligible_session_numbers = None
            rule_per_session_issued = 0
            rule_per_session_pending = 0
            
            if rule.rule_type == StampRuleType.PER_SESSION:
                # For PER_SESSION, eligible for each completed session
                eligible_session_numbers = completed_session_numbers
                rule_per_session_issued = len(rule_stamps)
                rule_per_session_pending = max(0, len(completed_session_numbers) - len(rule_stamps))
                
                per_session_stamps_eligible = len(completed_session_numbers)
                per_session_stamps_issued += rule_per_session_issued
                per_session_stamps_pending += rule_per_session_pending
            else:
                # General rules (ALL_SESSIONS, SESSION_RANGE, MANUAL)
                if is_issued:
                    general_stamp_issued = True
                    general_stamp_id = stamp_id
                    general_stamp_rule_name = rule.name
                    general_stamp_earned_on = earned_on
                elif is_eligible and not general_stamp_eligible:
                    # First eligible general rule wins (deduplication)
                    general_stamp_eligible = True
                    first_eligible_general_rule_id = rule.id
                    general_stamp_rule_name = rule.name
            
            rule_statuses.append({
                "rule_id": rule.id,
                "rule_name": rule.name,
                "rule_type": rule.rule_type.value,
                "is_eligible": is_eligible,
                "is_issued": is_issued,
                "stamp_id": stamp_id,
                "earned_on": earned_on,
                "reason": reason,
                "progress_message": progress_message,
                "eligible_session_numbers": eligible_session_numbers,
                "per_session_stamps_issued": rule_per_session_issued,
                "per_session_stamps_pending": rule_per_session_pending
            })
        
        # Calculate totals
        total_stamps_earned = len(issued_stamps)
        total_stamps_pending = (
            (1 if general_stamp_eligible and not general_stamp_issued else 0) +
            per_session_stamps_pending
        )
        
        return {
            "has_rules": True,
            "total_stamps_earned": total_stamps_earned,
            "total_stamps_pending": total_stamps_pending,
            "general_stamp_eligible": general_stamp_eligible,
            "general_stamp_issued": general_stamp_issued,
            "general_stamp_id": general_stamp_id,
            "general_stamp_rule_name": general_stamp_rule_name,
            "general_stamp_earned_on": general_stamp_earned_on,
            "per_session_stamps_eligible": per_session_stamps_eligible,
            "per_session_stamps_issued": per_session_stamps_issued,
            "per_session_stamps_pending": per_session_stamps_pending,
            "rules": rule_statuses
        }
    
    @staticmethod
    def _generate_progress_message(
        rule: StampRule,
        attended_session_numbers: list[int],
        total_sessions: int,
        is_eligible: bool,
        is_issued: bool
    ) -> str:
        """
        Generate a human-readable progress message for a stamp rule.
        
        Examples:
        - "✅ Stamp earned!" (issued)
        - "✅ Eligible! Attended all 4 sessions" (eligible, not issued)
        - "Attended 2/4 sessions. Need 2 more" (not eligible, ALL_SESSIONS)
        """
        if is_issued:
            return "✅ Stamp earned!"
        
        attended_count = len(attended_session_numbers)
        
        if rule.rule_type == StampRuleType.ALL_SESSIONS:
            if is_eligible:
                return f"✅ Eligible! Attended all {total_sessions} sessions"
            else:
                needed = total_sessions - attended_count
                return f"Attended {attended_count}/{total_sessions} sessions. Need {needed} more"
        
        elif rule.rule_type == StampRuleType.SESSION_RANGE:
            from_session = rule.from_session_number or 1
            to_session = rule.to_session_number or total_sessions
            required = rule.required_sessions or 1
            
            attended_in_range = sum(
                1 for sn in attended_session_numbers
                if from_session <= sn <= to_session
            )
            
            if is_eligible:
                return f"✅ Eligible! Attended {attended_in_range}/{required} required sessions"
            else:
                needed = required - attended_in_range
                return f"Attended {attended_in_range}/{required} sessions (sessions {from_session}-{to_session}). Need {needed} more"
        
        elif rule.rule_type == StampRuleType.PER_SESSION:
            if attended_count > 0:
                return f"✅ Eligible for {attended_count} session stamp(s)"
            else:
                return "Complete at least 1 session to earn a stamp"
        
        elif rule.rule_type == StampRuleType.MANUAL:
            return "President will award this stamp manually"
        
        return "Unknown rule type"

    @staticmethod
    async def get_window_attendance_stats(
        session: AsyncSession,
        activity_id: int,
        window_id: int
    ):
        """
        Get attendance statistics for a specific window.
        
        Returns all registered students with their scan status for the window.
        Uses LEFT JOIN to include all registered students whether they scanned or not.
        
        Args:
            session: Database session
            activity_id: Activity ID (already verified by dependency)
            window_id: Window ID (already verified by dependency)
            
        Returns:
            WindowAttendanceStatsResponse with all student scan statuses
            
        Raises:
            NotFoundError: If window or activity doesn't exist
        """
        from app.models.student import Student
        from app.models.user import User
        from app.models.activity import Activity
        from sqlalchemy.orm import selectinload
        from app.schemas.attendance import (
            RoleAttendanceBreakdown,
            StudentScanStatus,
            WindowAttendanceStatsResponse,
        )
        
        # Fetch window with session info
        stmt = (
            select(AttendanceWindow)
            .options(
                selectinload(AttendanceWindow.session)  # type: ignore
            )
            .where(AttendanceWindow.id == window_id)
        )
        result = await session.exec(stmt)
        window = result.first()
        
        if not window:
            raise NotFoundError(f"Window with id {window_id} not found")
        
        assert window.id is not None, "Window must have an ID"
        assert window.session is not None, "Window must have a session"

        await ensure_cluster_teams_current(session, window.session.activity_id)
        
        # Fetch the Host activity (and resolve all eligible cluster roles for this session)
        activity = await session.get(Activity, window.session.activity_id)
        if not activity:
            raise NotFoundError(f"Activity not found for window {window_id}")
        
        assert activity.id is not None, "Activity must have an ID"
        assert activity.title is not None, "Activity must have a title"

        eligible_activity_ids = await get_session_eligible_activity_ids(
            session, window.session
        )
        _, cluster_members = await get_cluster_members(session, activity.id)
        role_label_by_id = {
            int(m.id): m.role_label for m in cluster_members if m.id is not None
        }
        
        # Calculate window status
        now = datetime.now(timezone.utc)
        is_active = window.opens_at <= now <= window.closes_at
        is_expired = now > window.closes_at
        
        from sqlalchemy import and_
        
        stmt = (
            select(
                Student.id,
                Student.student_id,  # type: ignore
                User.name,
                ActivityRegistration.activity_id,
                AttendanceCheck.scanned_at,
            )
            .select_from(ActivityRegistration)
            .join(Student, Student.id == ActivityRegistration.student_id)  # type: ignore
            .join(User, User.id == Student.user_id)  # type: ignore
            .outerjoin(
                AttendanceCheck,
                and_(
                    AttendanceCheck.student_id == Student.id,  # type: ignore
                    AttendanceCheck.window_id == window_id,  # type: ignore
                    AttendanceCheck.matched_activity_id == ActivityRegistration.activity_id,
                    AttendanceCheck.is_valid == True,  # noqa: E712
                ),
            )
            .where(ActivityRegistration.activity_id.in_(eligible_activity_ids))
            .where(ActivityRegistration.status == RegistrationStatus.REGISTERED)
            .order_by(Student.student_id)  # type: ignore
        )
        
        result = await session.exec(stmt)
        rows = result.all()
        
        reg_by_role: dict[int, int] = {aid: 0 for aid in eligible_activity_ids}
        attended_by_role: dict[int, int] = {aid: 0 for aid in eligible_activity_ids}

        students: list[StudentScanStatus] = []
        for row in rows:
            reg_aid = int(row[3])
            scanned = row[4] is not None
            reg_by_role[reg_aid] = reg_by_role.get(reg_aid, 0) + 1
            if scanned:
                attended_by_role[reg_aid] = attended_by_role.get(reg_aid, 0) + 1
            students.append(
                StudentScanStatus(
                    student_id=row[0] or 0,
                    student_number=row[1],
                    name=row[2],
                    activity_id=reg_aid,
                    role_label=role_label_by_id.get(reg_aid),
                    scanned=scanned,
                    scanned_at=row[4],
                )
            )
        
        total_registered = len(students)
        total_scanned = sum(1 for s in students if s.scanned)
        role_breakdown = [
            RoleAttendanceBreakdown(
                activity_id=aid,
                role_label=role_label_by_id.get(aid),
                total_registered=reg_by_role.get(aid, 0),
                total_attended=attended_by_role.get(aid, 0),
            )
            for aid in eligible_activity_ids
        ]
        
        return WindowAttendanceStatsResponse(
            window_id=window.id or 0,
            window_number=window.window_number,
            opens_at=window.opens_at,
            closes_at=window.closes_at,
            is_active=is_active,
            is_expired=is_expired,
            activity_id=activity.id,
            activity_name=activity.title,
            session_number=window.session.session_number,
            total_registered=total_registered,
            total_scanned=total_scanned,
            role_breakdown=role_breakdown,
            students=students,
        )

    @staticmethod
    async def get_session_attendance_stats(
        session: AsyncSession,
        activity_id: int,
        session_id: int
    ):
        """
        Get aggregate attendance statistics for a session across all eligible roles.
        Preserves `_is_session_complete` (ALL windows of the session scanned).
        """
        from collections import defaultdict
        from app.models.activity import Activity
        from sqlalchemy.orm import selectinload
        from app.schemas.attendance import (
            RoleAttendanceBreakdown,
            SessionAttendanceStatsResponse,
            SessionCompletionStats,
            WindowSummary,
        )
        
        # Fetch session with windows
        stmt = (
            select(ActivitySession)
            .options(selectinload(ActivitySession.attendance_windows))  # type: ignore
            .where(ActivitySession.id == session_id)
        )
        result = await session.exec(stmt)
        activity_session = result.first()
        
        if not activity_session:
            raise NotFoundError(f"Session with id {session_id} not found")
        
        assert activity_session.id is not None, "Session must have an ID"
        await ensure_cluster_teams_current(session, activity_session.activity_id)
        
        # Fetch the Host activity
        activity = await session.get(Activity, activity_session.activity_id)
        if not activity:
            raise NotFoundError(f"Activity with id {activity_id} not found")
        
        assert activity.id is not None, "Activity must have an ID"
        assert activity.title is not None, "Activity must have a title"

        eligible_activity_ids = await get_session_eligible_activity_ids(
            session, activity_session
        )
        _, cluster_members = await get_cluster_members(session, activity.id)
        role_label_by_id = {
            int(m.id): m.role_label for m in cluster_members if m.id is not None
        }
        
        # Get all windows for this session
        windows = sorted(activity_session.attendance_windows, key=lambda w: w.window_number)
        window_ids = [w.id for w in windows if w.id is not None]
        total_windows = len(windows)
        
        # Fetch all registered students across eligible roles
        reg_rows = list(
            (
                await session.exec(
                    select(
                        ActivityRegistration.activity_id,
                        ActivityRegistration.student_id,
                    ).where(
                        ActivityRegistration.activity_id.in_(eligible_activity_ids),
                        ActivityRegistration.status == RegistrationStatus.REGISTERED,
                    )
                )
            ).all()
        )
        reg_by_role: dict[int, int] = {aid: 0 for aid in eligible_activity_ids}
        for reg_aid, _sid in reg_rows:
            reg_by_role[int(reg_aid)] = reg_by_role.get(int(reg_aid), 0) + 1
        total_registered = len(reg_rows)
        
        # Calculate window status
        now = datetime.now(timezone.utc)

        # If no windows, return early with zeros
        if total_windows == 0:
            role_breakdown = [
                RoleAttendanceBreakdown(
                    activity_id=aid,
                    role_label=role_label_by_id.get(aid),
                    total_registered=reg_by_role.get(aid, 0),
                    total_attended=0,
                )
                for aid in eligible_activity_ids
            ]
            return SessionAttendanceStatsResponse(
                session_id=activity_session.id,
                session_number=activity_session.session_number,
                session_date=activity_session.session_date.isoformat(),
                location=activity_session.location,
                start_time=activity_session.start_time,
                end_time=activity_session.end_time,
                activity_id=activity.id,
                activity_name=activity.title,
                total_registered=total_registered,
                total_windows=0,
                completion_stats=SessionCompletionStats(
                    completed_all=0,
                    completed_partial=0,
                    completed_none=total_registered
                ),
                windows=[],
                role_breakdown=role_breakdown,
            )
        
        # Get valid checks for this session's windows across eligible roles
        check_rows = list(
            (
                await session.exec(
                    select(
                        AttendanceCheck.window_id,
                        AttendanceCheck.matched_activity_id,
                        AttendanceCheck.student_id,
                    ).where(
                        AttendanceCheck.window_id.in_(window_ids),  # type: ignore
                        AttendanceCheck.matched_activity_id.in_(eligible_activity_ids),
                        AttendanceCheck.is_valid == True,  # noqa: E712
                    )
                )
            ).all()
        )
        window_scan_map: dict[int, int] = defaultdict(int)
        scanned_by_role_student: dict[tuple[int, int], set[int]] = defaultdict(set)
        for wid, matched_aid, sid in check_rows:
            if wid is not None:
                window_scan_map[int(wid)] += 1
                if matched_aid is not None and sid is not None:
                    scanned_by_role_student[(int(matched_aid), int(sid))].add(int(wid))
        
        # Build WindowSummary list
        window_summaries = []
        for w in windows:
            assert w.id is not None, "Window must have an ID"
            scan_count = window_scan_map.get(w.id, 0)
            scan_percentage = (scan_count / total_registered * 100) if total_registered > 0 else 0.0
            
            window_summaries.append(WindowSummary(
                window_id=w.id,
                window_number=w.window_number,
                opens_at=w.opens_at,
                closes_at=w.closes_at,
                is_active=w.opens_at <= now <= w.closes_at,
                is_expired=now > w.closes_at,
                total_scanned=scan_count,
                scan_percentage=round(scan_percentage, 1)
            ))
        
        # Preserve _is_session_complete (ALL windows in session scanned)
        windows_by_session = {activity_session.id: windows}
        completed_all = 0
        completed_partial = 0
        completed_none = 0
        attended_by_role: dict[int, int] = {aid: 0 for aid in eligible_activity_ids}

        for reg_aid, sid in reg_rows:
            scanned_wids = scanned_by_role_student.get((int(reg_aid), int(sid)), set())
            if AttendanceService._is_session_complete(
                session_id=activity_session.id,
                scanned_window_ids=scanned_wids,
                windows_by_session=windows_by_session,
            ):
                completed_all += 1
                attended_by_role[int(reg_aid)] = attended_by_role.get(int(reg_aid), 0) + 1
            elif len(scanned_wids) > 0:
                completed_partial += 1
            else:
                completed_none += 1

        role_breakdown = [
            RoleAttendanceBreakdown(
                activity_id=aid,
                role_label=role_label_by_id.get(aid),
                total_registered=reg_by_role.get(aid, 0),
                total_attended=attended_by_role.get(aid, 0),
            )
            for aid in eligible_activity_ids
        ]
        
        return SessionAttendanceStatsResponse(
            session_id=activity_session.id,
            session_number=activity_session.session_number,
            session_date=activity_session.session_date.isoformat(),
            location=activity_session.location,
            start_time=activity_session.start_time,
            end_time=activity_session.end_time,
            activity_id=activity.id,
            activity_name=activity.title,
            total_registered=total_registered,
            total_windows=total_windows,
            completion_stats=SessionCompletionStats(
                completed_all=completed_all,
                completed_partial=completed_partial,
                completed_none=completed_none
            ),
            windows=window_summaries,
            role_breakdown=role_breakdown,
        )
    
    @staticmethod
    async def get_activity_stamp_eligibility(
        session: AsyncSession,
        activity_id: int
    ) -> ActivityStampEligibilityResponse:
        """
        Get comprehensive stamp eligibility data for all registered students in an activity.
        
        Evaluates all stamp rules and determines which students are eligible for stamps.
        Handles deduplication: students get max 1 general stamp (from first created eligible rule)
        + per-session stamps (one per session attended, from first created PER_SESSION rule).
        
        Args:
            session: Database session
            activity_id: Activity ID
            
        Returns:
            Complete eligibility overview with per-student and aggregate stats
            
        Raises:
            NotFoundError: If activity doesn't exist
        """
        from app.services.team_registration_service import ensure_team_registration_current
        await ensure_team_registration_current(session, activity_id)

        from app.models.activity import Activity
        from app.models.student import Student
        from app.models.user import User
        from sqlalchemy.orm import selectinload
        from sqlalchemy import func, and_
        
        # Get activity with stamp rules and sessions
        stmt = (
            select(Activity)
            .options(
                selectinload(Activity.stamp_rules),  # type: ignore
                selectinload(Activity.sessions)  # type: ignore
            )
            .where(Activity.id == activity_id)
        )
        result = await session.exec(stmt)
        activity = result.first()
        
        if not activity:
            raise NotFoundError(f"Activity with id {activity_id} not found")
        
        # Get all registered students with user info
        stmt = (
            select(ActivityRegistration, Student, User)
            .join(Student, ActivityRegistration.student_id == Student.id)  # type: ignore
            .join(User, Student.user_id == User.id)  # type: ignore
            .where(ActivityRegistration.activity_id == activity_id)
            .where(ActivityRegistration.status == RegistrationStatus.REGISTERED)
            .order_by(User.name)  # type: ignore
        )
        result = await session.exec(stmt)
        registrations = result.all()
        total_registered = len(registrations)
        
        # Get all stamps already issued for this activity
        stmt = (
            select(Stamp)
            .where(Stamp.activity_id == activity_id)
        )
        result = await session.exec(stmt)
        issued_stamps = list(result.all())
        
        # Create lookup: student_id -> list of stamps
        stamps_by_student: dict[int, list[Stamp]] = {}
        for stamp in issued_stamps:
            if stamp.student_id not in stamps_by_student:
                stamps_by_student[stamp.student_id] = []
            stamps_by_student[stamp.student_id].append(stamp)
        
        # Get all attendance checks for this activity (batch load to avoid N+1)
        stmt = (
            select(AttendanceCheck)
            .where(AttendanceCheck.matched_activity_id == activity_id)
            .where(AttendanceCheck.is_valid == True)  # noqa: E712
        )
        result = await session.exec(stmt)
        all_checks = list(result.all())
        
        # Create lookup: student_id -> list of checks
        checks_by_student: dict[int, list[AttendanceCheck]] = {}
        for check in all_checks:
            if check.student_id not in checks_by_student:
                checks_by_student[check.student_id] = []
            checks_by_student[check.student_id].append(check)
        
        # Load eligible sessions (Host sessions eligible for this activity/role)
        eligible_session_rows = await get_eligible_sessions(
            session, activity_id, include_cancelled=False, with_windows=False
        )
        session_ids = [s.id for s in eligible_session_rows if s.id is not None]
        windows_by_session: dict[int, list[AttendanceWindow]] = {}
        
        if session_ids:
            stmt = (
                select(AttendanceWindow)
                .where(AttendanceWindow.session_id.in_(session_ids))  # type: ignore
                .order_by(AttendanceWindow.session_id, AttendanceWindow.window_number)  # type: ignore
            )
            result = await session.exec(stmt)
            all_windows = list(result.all())
            
            for window in all_windows:
                if window.session_id not in windows_by_session:
                    windows_by_session[window.session_id] = []
                windows_by_session[window.session_id].append(window)
        
        # Create session number lookup
        session_by_id = {s.id: s for s in eligible_session_rows if s.id is not None}
        
        # Sort stamp rules by created_at (for deduplication priority)
        stamp_rules = [] if activity.parent_activity_id is not None else sorted(activity.stamp_rules, key=lambda r: r.created_at)
        
        # Separate general rules from PER_SESSION rules
        general_rules = [r for r in stamp_rules if r.rule_type != StampRuleType.PER_SESSION]
        per_session_rules = [r for r in stamp_rules if r.rule_type == StampRuleType.PER_SESSION]
        
        # First PER_SESSION rule wins (if multiple exist)
        first_per_session_rule = per_session_rules[0] if per_session_rules else None
        
        # Evaluate each student
        student_eligibilities: list[StudentStampEligibility] = []
        general_stamps_issued_count = 0
        general_stamps_pending_count = 0
        per_session_stamps_issued_count = 0
        per_session_stamps_pending_count = 0
        
        for reg, student, user in registrations:
            assert student.id is not None, "Student ID should not be None"
            student_checks = checks_by_student.get(student.id, [])
            student_stamps = stamps_by_student.get(student.id, [])
            
            # Get window IDs attended by this student
            attended_window_ids = {check.window_id for check in student_checks}
            
            # Calculate sessions COMPLETED (session is "complete" when ALL windows are scanned)
            # This uses the helper method that enforces the anti-cheating rule:
            # students must attend throughout the entire session, not just show up briefly.
            attended_sessions = AttendanceService._get_completed_sessions(
                scanned_window_ids=attended_window_ids,
                windows_by_session=windows_by_session
            )
            
            # Map to session numbers
            attended_session_numbers = sorted([
                session_by_id[sess_id].session_number
                for sess_id in attended_sessions
                if sess_id in session_by_id
            ])
            
            # Evaluate all rules for this student
            all_rule_evaluations: list[StampRuleEligibility] = []
            eligible_general_rules: list[int] = []
            
            for rule in stamp_rules:
                is_eligible, reason = AttendanceService._evaluate_stamp_rule(
                    rule=rule,
                    attended_session_numbers=attended_session_numbers,
                    total_sessions=len(eligible_session_rows)
                )
                
                rule_eligible_sessions = None
                if rule.rule_type == StampRuleType.PER_SESSION and is_eligible:
                    rule_eligible_sessions = attended_session_numbers
                
                all_rule_evaluations.append(
                    StampRuleEligibility(
                        rule_id=rule.id,  # type: ignore
                        rule_name=rule.name,
                        rule_type=rule.rule_type.value,
                        rule_description=rule.description,
                        is_eligible=is_eligible,
                        reason=reason,
                        eligible_session_numbers=rule_eligible_sessions
                    )
                )
                
                # Track eligible general rules
                if is_eligible and rule.rule_type != StampRuleType.PER_SESSION:
                    assert rule.id is not None
                    eligible_general_rules.append(rule.id)
            
            # Deduplication: Pick first created eligible general rule
            first_eligible_general_rule = next(
                (r for r in general_rules if r.id in eligible_general_rules),
                None
            )
            
            # Check if general stamp already issued
            general_stamp = next(
                (s for s in student_stamps if s.stamp_rule_id in [r.id for r in general_rules]),
                None
            )
            
            if general_stamp:
                general_status = "issued"
                general_stamps_issued_count += 1
            elif first_eligible_general_rule:
                general_status = "pending"
                general_stamps_pending_count += 1
            else:
                general_status = "not_eligible"
            
            # Per-session stamps logic
            per_session_status = "not_eligible"
            per_session_issued = 0
            per_session_pending = 0
            per_session_eligible_sessions: list[int] = []
            
            if first_per_session_rule and attended_session_numbers:
                per_session_eligible_sessions = attended_session_numbers
                
                # Count how many per-session stamps already issued
                per_session_issued = sum(
                    1 for s in student_stamps
                    if s.stamp_rule_id == first_per_session_rule.id
                )
                
                # Pending = eligible sessions - already issued
                per_session_pending = len(attended_session_numbers) - per_session_issued
                
                if per_session_issued > 0:
                    per_session_status = "issued"
                if per_session_pending > 0:
                    per_session_status = "pending"
                
                per_session_stamps_issued_count += per_session_issued
                per_session_stamps_pending_count += per_session_pending
            
            student_eligibilities.append(
                StudentStampEligibility(
                    student_id=student.id,  # type: ignore
                    student_name=user.name,
                    registration_status=reg.status.value,
                    all_rules_evaluated=all_rule_evaluations,
                    general_stamp_status=general_status,
                    general_stamp_id=general_stamp.id if general_stamp else None,
                    general_stamp_rule_id=first_eligible_general_rule.id if first_eligible_general_rule else None,
                    general_eligible_rules=eligible_general_rules,
                    per_session_stamp_status=per_session_status,
                    per_session_stamps_issued_count=per_session_issued,
                    per_session_stamps_pending_count=per_session_pending,
                    per_session_rule_id=first_per_session_rule.id if first_per_session_rule else None,
                    per_session_eligible_sessions=per_session_eligible_sessions
                )
            )
        
        # Build stamp rules overview (just definitions, no student-specific data)
        rules_overview: list[StampRuleEligibility] = []
        for rule in stamp_rules:
            rules_overview.append(
                StampRuleEligibility(
                    rule_id=rule.id,  # type: ignore
                    rule_name=rule.name,
                    rule_type=rule.rule_type.value,
                    rule_description=rule.description,
                    is_eligible=False,  # Not student-specific
                    reason=AttendanceService._get_rule_description(rule, len(eligible_session_rows))
                )
            )
        
        return ActivityStampEligibilityResponse(
            activity_id=activity.id,  # type: ignore
            activity_name=activity.title,
            total_registered=total_registered,
            stamp_rules=rules_overview,
            students=student_eligibilities,
            general_stamps_issued=general_stamps_issued_count,
            general_stamps_pending=general_stamps_pending_count,
            per_session_stamps_issued=per_session_stamps_issued_count,
            per_session_stamps_pending=per_session_stamps_pending_count
        )
    
    @staticmethod
    def _evaluate_stamp_rule(
        rule: StampRule,
        attended_session_numbers: list[int],
        total_sessions: int
    ) -> tuple[bool, str]:
        """
        Evaluate if attendance meets a stamp rule's requirements.
        
        Args:
            rule: StampRule to evaluate
            attended_session_numbers: List of session numbers the student attended
            total_sessions: Total number of sessions in the activity
            
        Returns:
            Tuple of (is_eligible, reason_string)
        """
        if rule.rule_type == StampRuleType.ALL_SESSIONS:
            is_eligible = len(attended_session_numbers) == total_sessions
            reason = f"Attended {len(attended_session_numbers)} of {total_sessions} sessions (all required)"
            return is_eligible, reason
        
        elif rule.rule_type == StampRuleType.SESSION_RANGE:
            # Determine which sessions this rule applies to
            from_session = rule.from_session_number or 1
            to_session = rule.to_session_number or total_sessions
            required = rule.required_sessions or 1
            
            # Count how many sessions in the range were attended
            attended_in_range = sum(
                1 for sn in attended_session_numbers
                if from_session <= sn <= to_session
            )
            
            is_eligible = attended_in_range >= required
            reason = f"Attended {attended_in_range} of {required} required sessions (sessions {from_session}-{to_session})"
            return is_eligible, reason
        
        elif rule.rule_type == StampRuleType.PER_SESSION:
            # Eligible if attended at least one session
            is_eligible = len(attended_session_numbers) > 0
            reason = f"Attended {len(attended_session_numbers)} sessions (eligible for per-session stamps)"
            return is_eligible, reason
        
        elif rule.rule_type == StampRuleType.MANUAL:
            # Manual stamps are not auto-eligible
            return False, "Manual stamp (issued by president)"
        
        return False, "Unknown rule type"
    
    @staticmethod
    def _get_rule_description(rule: StampRule, total_sessions: int) -> str:
        """Get a human-readable description of a stamp rule."""
        if rule.rule_type == StampRuleType.ALL_SESSIONS:
            return f"Attend all {total_sessions} sessions"
        
        elif rule.rule_type == StampRuleType.SESSION_RANGE:
            from_session = rule.from_session_number or 1
            to_session = rule.to_session_number or total_sessions
            required = rule.required_sessions or 1
            return f"Attend {required} sessions from sessions {from_session}-{to_session}"
        
        elif rule.rule_type == StampRuleType.PER_SESSION:
            return "One stamp per session attended"
        
        elif rule.rule_type == StampRuleType.MANUAL:
            return "Manually issued by president"
        
        return "Unknown rule"
