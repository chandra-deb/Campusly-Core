"""
Student service - Business logic for student-facing features.
Handles participation history and student-specific data views.
"""
import logging
from collections import defaultdict
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import selectinload
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models.activity import Activity
from app.models.activity_registration import ActivityRegistration
from app.models.activity_session import ActivitySession
from app.models.attendance_check import AttendanceCheck
from app.models.attendance_window import AttendanceWindow
from app.models.enums import ActivityStatus, RegistrationStatus, SessionStatus
from app.models.user import User
from app.schemas.post import PostListFilters
from app.schemas.student import (
    HomeBannerOrganization,
    HomeBannerParticipantSummary,
    HomeBannerSession,
    ParticipationHistoryResponse,
    ParticipationSummary,
    StudentHomeBannerResponse,
    StudentHomeResponse,
)
from app.services.attendance_service import AttendanceService
from app.services.post_service import PostService
from app.services.volunteer_service import VolunteerService

logger = logging.getLogger(__name__)


class StudentService:
    """Service for student-facing features."""

    HOME_FEED_LIMIT = 10

    @staticmethod
    async def get_home(
        session: AsyncSession,
        student_id: int,
        user: User,
    ) -> StudentHomeResponse:
        """Compose the first-render payload for the student home screen."""

        banner = await StudentService.get_home_banner(
            session=session,
            student_id=student_id,
        )
        volunteer_window = await VolunteerService.get_volunteer_home_window(
            session=session,
            student_id=student_id,
        )
        feed_preview = await PostService.list_posts(
            session=session,
            user=user,
            skip=0,
            limit=StudentService.HOME_FEED_LIMIT,
            cursor=None,
            filters=PostListFilters(),
        )

        return StudentHomeResponse(
            generated_at=datetime.now(timezone.utc),
            banner=banner,
            volunteer_window=volunteer_window,
            feed_preview=feed_preview,
        )

    @staticmethod
    async def get_home_banner(
        session: AsyncSession,
        student_id: int,
    ) -> StudentHomeBannerResponse | None:
        """Resolve the student's live or nearest upcoming registered activity banner."""

        now = datetime.now(timezone.utc)
        reg_stmt = (
            select(ActivityRegistration)
            .options(
                selectinload(ActivityRegistration.activity).selectinload(Activity.organization),
                selectinload(ActivityRegistration.activity).selectinload(Activity.sessions),
            )
            .where(
                ActivityRegistration.student_id == student_id,
                ActivityRegistration.status == RegistrationStatus.REGISTERED,
            )
        )
        reg_result = await session.execute(reg_stmt)
        registrations = reg_result.scalars().all()

        live_candidate: tuple[ActivityRegistration, ActivitySession] | None = None
        upcoming_candidate: tuple[ActivityRegistration, ActivitySession] | None = None

        valid_activity_statuses = {
            ActivityStatus.PUBLISHED,
            ActivityStatus.ACTIVE,
            ActivityStatus.COMPLETED,
        }

        for registration in registrations:
            activity = registration.activity
            if activity is None or activity.id is None:
                continue
            if activity.status not in valid_activity_statuses:
                continue

            sessions = [
                activity_session
                for activity_session in activity.sessions
                if activity_session.status != SessionStatus.CANCELLED
            ]

            live_sessions = [
                activity_session
                for activity_session in sessions
                if StudentService._ensure_utc(activity_session.start_time) <= now
                <= StudentService._ensure_utc(activity_session.end_time)
            ]
            if live_sessions:
                live_session = min(
                    live_sessions,
                    key=lambda item: StudentService._ensure_utc(item.start_time),
                )
                if (
                    live_candidate is None
                    or StudentService._ensure_utc(live_session.start_time)
                    < StudentService._ensure_utc(live_candidate[1].start_time)
                ):
                    live_candidate = (registration, live_session)
                continue

            upcoming_sessions = [
                activity_session
                for activity_session in sessions
                if StudentService._ensure_utc(activity_session.start_time) > now
            ]
            if upcoming_sessions:
                upcoming_session = min(
                    upcoming_sessions,
                    key=lambda item: StudentService._ensure_utc(item.start_time),
                )
                if (
                    upcoming_candidate is None
                    or StudentService._ensure_utc(upcoming_session.start_time)
                    < StudentService._ensure_utc(upcoming_candidate[1].start_time)
                ):
                    upcoming_candidate = (registration, upcoming_session)

        selected = live_candidate or upcoming_candidate
        if selected is None:
            return None

        registration, selected_session = selected
        activity = registration.activity
        assert activity is not None
        assert activity.id is not None
        assert registration.id is not None
        assert selected_session.id is not None

        organization = activity.organization
        participant_count = await StudentService._count_registered_participants(
            session=session,
            activity_id=activity.id,
        )

        return StudentHomeBannerResponse(
            activity_id=activity.id,
            registration_id=registration.id,
            registration_status=registration.status,
            title=activity.title,
            type=activity.type,
            status=activity.status,
            organization=HomeBannerOrganization(
                id=organization.id if organization and organization.id is not None else activity.org_id,
                name=organization.name if organization else "Unknown",
                logo_url=organization.logo_url if organization else None,
            ),
            session=HomeBannerSession(
                id=selected_session.id,
                session_date=selected_session.session_date,
                start_time=selected_session.start_time.time(),
                end_time=selected_session.end_time.time(),
                location=selected_session.location,
            ),
            participant_summary=HomeBannerParticipantSummary(
                participant_count=participant_count,
            ),
        )

    @staticmethod
    async def _count_registered_participants(
        session: AsyncSession,
        activity_id: int,
    ) -> int:
        """Count active registrations without fetching participant rows."""

        count_stmt = select(func.count(ActivityRegistration.id)).where(
            ActivityRegistration.activity_id == activity_id,
            ActivityRegistration.status == RegistrationStatus.REGISTERED,
        )
        count_result = await session.execute(count_stmt)
        return int(count_result.scalar_one() or 0)

    @staticmethod
    def _ensure_utc(value: datetime) -> datetime:
        """Normalize DB timestamps to timezone-aware UTC datetimes."""

        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)

    @staticmethod
    async def get_participation_history(
        session: AsyncSession,
        student_id: int,
    ) -> ParticipationHistoryResponse:
        """
        Get a lightweight participation summary across all activities
        the student is registered for.

        Query strategy (avoids N+1):
            1. Fetch REGISTERED registrations with activity eager-loaded.
            2. Bulk-fetch all sessions + windows for those activities.
            3. Bulk-fetch all attendance checks for this student across all windows.
            4. In-memory grouping + completion computation.

        Returns:
            ParticipationHistoryResponse sorted by start_date descending.
        """

        # ------------------------------------------------------------------ #
        # Step 1: REGISTERED registrations only
        # ------------------------------------------------------------------ #
        reg_stmt = (
            select(ActivityRegistration)
            .options(selectinload(ActivityRegistration.activity))
            .where(
                ActivityRegistration.student_id == student_id,
                ActivityRegistration.status == RegistrationStatus.REGISTERED,
            )
        )
        reg_result = await session.execute(reg_stmt)
        registrations = reg_result.scalars().all()

        if not registrations:
            return ParticipationHistoryResponse(total_activities=0, activities=[])

        # Build mapping: activity_id -> (registration, activity)
        activity_ids: list[int] = []
        reg_by_activity: dict[int, ActivityRegistration] = {}

        for reg in registrations:
            assert reg.activity is not None, "Activity must be eager-loaded"
            assert reg.activity.id is not None, "Activity must have an ID"
            activity_ids.append(reg.activity.id)
            reg_by_activity[reg.activity.id] = reg

        # ------------------------------------------------------------------ #
        # Step 2: Bulk-fetch sessions + windows for all activities
        # ------------------------------------------------------------------ #
        session_stmt = (
            select(ActivitySession)
            .options(selectinload(ActivitySession.attendance_windows))
            .where(ActivitySession.activity_id.in_(activity_ids))  # type: ignore[attr-defined]
        )
        session_result = await session.execute(session_stmt)
        all_sessions = session_result.scalars().all()

        # Group sessions by activity, and build windows_by_session mapping
        sessions_by_activity: dict[int, list[ActivitySession]] = defaultdict(list)
        windows_by_session: dict[int, list[AttendanceWindow]] = defaultdict(list)
        all_window_ids: list[int] = []

        for sess in all_sessions:
            sessions_by_activity[sess.activity_id].append(sess)
            assert sess.id is not None, "Session must have an ID"
            for window in sess.attendance_windows:
                assert window.id is not None, "Window must have an ID"
                windows_by_session[sess.id].append(window)
                all_window_ids.append(window.id)

        # ------------------------------------------------------------------ #
        # Step 3: Bulk-fetch attendance checks for this student
        # ------------------------------------------------------------------ #
        scanned_window_ids: set[int] = set()

        if all_window_ids:
            check_stmt = select(AttendanceCheck.window_id).where(
                AttendanceCheck.student_id == student_id,
                AttendanceCheck.window_id.in_(all_window_ids),  # type: ignore[attr-defined]
                AttendanceCheck.is_valid == True,  # noqa: E712
            )
            check_result = await session.execute(check_stmt)
            scanned_window_ids = set(check_result.scalars().all())

        # ------------------------------------------------------------------ #
        # Step 4: In-memory computation of completion per activity
        # ------------------------------------------------------------------ #
        summaries: list[ParticipationSummary] = []

        for activity_id in activity_ids:
            reg = reg_by_activity[activity_id]
            activity = reg.activity
            assert activity is not None

            activity_sessions = sessions_by_activity.get(activity_id, [])
            total_sessions = len(activity_sessions)

            # Count completed sessions using the existing battle-tested helper
            attended_sessions = 0
            if total_sessions > 0 and reg.status == RegistrationStatus.REGISTERED:
                # Build windows_by_session scoped to this activity's sessions
                activity_windows: dict[int, list[AttendanceWindow]] = {}
                for sess in activity_sessions:
                    assert sess.id is not None
                    activity_windows[sess.id] = windows_by_session.get(sess.id, [])

                completed = AttendanceService._get_completed_sessions(
                    scanned_window_ids=scanned_window_ids,
                    windows_by_session=activity_windows,
                )
                attended_sessions = len(completed)

            # Completion percentage (0% for WAITLISTED per decision #4)
            completion_pct = 0.0
            if total_sessions > 0 and attended_sessions > 0:
                completion_pct = round(
                    (attended_sessions / total_sessions) * 100, 1
                )

            summaries.append(
                ParticipationSummary(
                    activity_id=activity_id,
                    activity_title=activity.title,
                    activity_status=activity.status,
                    registration_status=reg.status,
                    start_date=activity.start_date,
                    end_date=activity.end_date,
                    total_sessions=total_sessions,
                    attended_sessions=attended_sessions,
                    completion_percentage=completion_pct,
                )
            )

        # Sort by start_date descending (most recent first) — decision #5
        summaries.sort(key=lambda s: s.start_date, reverse=True)

        return ParticipationHistoryResponse(
            total_activities=len(summaries),
            activities=summaries,
        )
