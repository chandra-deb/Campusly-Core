"""
Student service - Business logic for student-facing features.
Handles participation history and student-specific data views.
"""
import logging
from collections import defaultdict
import json
import httpx

from sqlalchemy import select
from sqlalchemy.orm import selectinload
from sqlalchemy.exc import IntegrityError
from sqlmodel.ext.asyncio.session import AsyncSession
import redis.asyncio as redis

from app.models.activity import Activity
from app.models.activity_registration import ActivityRegistration
from app.models.activity_session import ActivitySession
from app.models.attendance_check import AttendanceCheck
from app.models.attendance_window import AttendanceWindow
from app.models.competition import CompetitionProfile
from app.models.enums import RegistrationStatus, PlatformType
from app.schemas.student import (
    ParticipationHistoryResponse,
    ParticipationSummary,
    CompetitionProfileCreate,
    CompetitionProfileResponse,
)
from app.exceptions import ConflictError, NotFoundError
from app.services.activity_cluster_service import get_eligible_sessions_batch
from app.services.attendance_service import AttendanceService

logger = logging.getLogger(__name__)


class StudentService:
    """Service for student-facing features."""

    @staticmethod
    async def _verify_hackerrank_handle(handle: str) -> bool:
        """
        Verify if a Hackerrank handle exists by calling the Hackerrank API.
        
        Args:
            handle: The Hackerrank username to verify
            
        Returns:
            True if the handle exists, False otherwise
            
        Raises:
            NotFoundError: If the handle does not exist on Hackerrank
        """
        if not handle or not handle.strip():
            return False
            
        url = f"https://www.hackerrank.com/rest/contests/master/hackers/{handle.strip()}"
        logger.info("Checking Hackerrank URL: %s", url)

        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "en-US,en;q=0.9",
            "Referer": "https://www.hackerrank.com/",
        }

        try:
            async with httpx.AsyncClient(headers=headers, timeout=10.0) as client:
                response = await client.get(url)
                logger.warning(
                    "Hackerrank verify response=%s headers=%s body=%s",
                    response.status_code,
                    dict(response.headers),
                    response.text[:1000],
                )

                if response.status_code == 200:
                    try:
                        data = response.json()
                    except ValueError:
                        return False

                    if data.get("status") is True and "model" in data:
                        return True
                    return False

                if response.status_code == 404:
                    return False

                return False
        except Exception:
            # Network error, timeout, or other exception
            # We'll fail open here to avoid blocking users due to external API issues
            # In a production system, you might want to log this and possibly use a circuit breaker
            return False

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
        from app.services.team_registration_service import TeamRegistrationService
        await TeamRegistrationService.student_teams(session, student_id)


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
        # Step 2: Bulk-fetch eligible Host sessions + windows for all activities
        # ------------------------------------------------------------------ #
        sessions_by_activity = await get_eligible_sessions_batch(
            session, activity_ids, include_cancelled=False, with_windows=True
        )
        windows_by_session: dict[int, list[AttendanceWindow]] = defaultdict(list)
        all_window_ids_set: set[int] = set()

        for act_sessions in sessions_by_activity.values():
            for sess in act_sessions:
                assert sess.id is not None, "Session must have an ID"
                if sess.id not in windows_by_session:
                    windows_by_session[sess.id] = list(sess.attendance_windows)
                    for window in sess.attendance_windows:
                        assert window.id is not None, "Window must have an ID"
                        all_window_ids_set.add(window.id)

        # ------------------------------------------------------------------ #
        # Step 3: Bulk-fetch attendance checks for this student (by matched_activity_id)
        # ------------------------------------------------------------------ #
        scanned_windows_by_activity: dict[int, set[int]] = defaultdict(set)

        if all_window_ids_set:
            check_stmt = select(
                AttendanceCheck.matched_activity_id,
                AttendanceCheck.window_id,
            ).where(
                AttendanceCheck.student_id == student_id,
                AttendanceCheck.matched_activity_id.in_(activity_ids),  # type: ignore[attr-defined]
                AttendanceCheck.window_id.in_(list(all_window_ids_set)),  # type: ignore[attr-defined]
                AttendanceCheck.is_valid == True,  # noqa: E712
            )
            check_result = await session.execute(check_stmt)
            for matched_aid, win_id in check_result.all():
                if matched_aid is not None and win_id is not None:
                    scanned_windows_by_activity[int(matched_aid)].add(int(win_id))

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
                # Build windows_by_session scoped to this activity's eligible sessions
                activity_windows: dict[int, list[AttendanceWindow]] = {}
                for sess in activity_sessions:
                    assert sess.id is not None
                    activity_windows[sess.id] = windows_by_session.get(sess.id, [])

                completed = AttendanceService._get_completed_sessions(
                    scanned_window_ids=scanned_windows_by_activity.get(activity_id, set()),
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
                    parent_activity_id=activity.parent_activity_id,
                    role_label=activity.role_label,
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

    @staticmethod
    async def get_organization_participation_history(
        session: AsyncSession,
        student_id: int,
        org_id: int,
    ) -> ParticipationHistoryResponse:
        """Get registered activity summaries for a student in one organization."""
        from app.services.team_registration_service import TeamRegistrationService
        await TeamRegistrationService.student_teams(session, student_id)

        reg_stmt = (
            select(ActivityRegistration)
            .options(selectinload(ActivityRegistration.activity))
            .join(Activity, Activity.id == ActivityRegistration.activity_id)
            .where(
                ActivityRegistration.student_id == student_id,
                ActivityRegistration.status == RegistrationStatus.REGISTERED,
                Activity.org_id == org_id,
            )
        )
        reg_result = await session.execute(reg_stmt)
        registrations = reg_result.scalars().all()

        if not registrations:
            return ParticipationHistoryResponse(total_activities=0, activities=[])

        activity_ids: list[int] = []
        reg_by_activity: dict[int, ActivityRegistration] = {}
        for reg in registrations:
            assert reg.activity is not None, "Activity must be eager-loaded"
            assert reg.activity.id is not None, "Activity must have an ID"
            activity_ids.append(reg.activity.id)
            reg_by_activity[reg.activity.id] = reg

        sessions_by_activity = await get_eligible_sessions_batch(
            session, activity_ids, include_cancelled=False, with_windows=True
        )
        windows_by_session: dict[int, list[AttendanceWindow]] = defaultdict(list)
        all_window_ids_set: set[int] = set()
        for act_sessions in sessions_by_activity.values():
            for activity_session in act_sessions:
                assert activity_session.id is not None
                if activity_session.id not in windows_by_session:
                    windows_by_session[activity_session.id] = list(
                        activity_session.attendance_windows
                    )
                    for window in activity_session.attendance_windows:
                        assert window.id is not None
                        all_window_ids_set.add(window.id)

        scanned_windows_by_activity: dict[int, set[int]] = defaultdict(set)
        if all_window_ids_set:
            check_stmt = select(
                AttendanceCheck.matched_activity_id,
                AttendanceCheck.window_id,
            ).where(
                AttendanceCheck.student_id == student_id,
                AttendanceCheck.matched_activity_id.in_(activity_ids),  # type: ignore[attr-defined]
                AttendanceCheck.window_id.in_(list(all_window_ids_set)),  # type: ignore[attr-defined]
                AttendanceCheck.is_valid == True,  # noqa: E712
            )
            check_result = await session.execute(check_stmt)
            for matched_aid, win_id in check_result.all():
                if matched_aid is not None and win_id is not None:
                    scanned_windows_by_activity[int(matched_aid)].add(int(win_id))

        summaries: list[ParticipationSummary] = []
        for activity_id in activity_ids:
            registration = reg_by_activity[activity_id]
            activity = registration.activity
            assert activity is not None
            sessions = sessions_by_activity.get(activity_id, [])
            total_sessions = len(sessions)
            activity_windows = {
                activity_session.id: windows_by_session.get(activity_session.id, [])
                for activity_session in sessions
                if activity_session.id is not None
            }
            completed = AttendanceService._get_completed_sessions(
                scanned_window_ids=scanned_windows_by_activity.get(activity_id, set()),
                windows_by_session=activity_windows,
            )
            completed_sessions = len(completed)
            completion_percentage = (
                round((completed_sessions / total_sessions) * 100, 1)
                if total_sessions > 0
                else 0.0
            )
            summaries.append(
                ParticipationSummary(
                    activity_id=activity_id,
                    parent_activity_id=activity.parent_activity_id,
                    role_label=activity.role_label,
                    activity_title=activity.title,
                    activity_status=activity.status,
                    registration_status=registration.status,
                    start_date=activity.start_date,
                    end_date=activity.end_date,
                    total_sessions=total_sessions,
                    attended_sessions=completed_sessions,
                    completion_percentage=completion_percentage,
                )
            )

        summaries.sort(key=lambda item: item.start_date, reverse=True)
        return ParticipationHistoryResponse(
            total_activities=len(summaries),
            activities=summaries,
        )

    @staticmethod
    async def get_competition_profiles(
        session: AsyncSession,
        student_id: int,
    ) -> list[CompetitionProfileResponse]:
        """Get all linked competition profiles for a student."""
        stmt = select(CompetitionProfile).where(CompetitionProfile.student_id == student_id)
        result = await session.execute(stmt)
        profiles = result.scalars().all()
        
        return [
            CompetitionProfileResponse(
                platform=p.platform,
                handle=p.handle,
                added_at=p.created_at
            ) for p in profiles
        ]

    @staticmethod
    async def upsert_competition_profile(
        session: AsyncSession,
        redis_client: redis.Redis,
        student_id: int,
        data: CompetitionProfileCreate,
    ) -> CompetitionProfileResponse:
        """
        Create or update a competition profile.
        Also syncs to Redis for fast confirmation during high-concurrency registration.
        """
        # For Hackerrank platform, verify the handle exists before proceeding
        if data.platform == PlatformType.HACKERRANK:
            handle_exists = await StudentService._verify_hackerrank_handle(data.handle)
            if not handle_exists:
                from app.exceptions import NotFoundError
                raise NotFoundError(f"Hackerrank handle '{data.handle}' does not exist.")
        
        # Find existing profile for this platform
        stmt = select(CompetitionProfile).where(
            CompetitionProfile.student_id == student_id,
            CompetitionProfile.platform == data.platform
        )
        result = await session.execute(stmt)
        profile = result.scalars().first()
        
        if profile:
            profile.handle = data.handle
        else:
            profile = CompetitionProfile(
                student_id=student_id,
                platform=data.platform,
                handle=data.handle
            )
            session.add(profile)
            
        try:
            await session.commit()
            await session.refresh(profile)
        except IntegrityError:
            await session.rollback()
            raise ConflictError(f"Handle '{data.handle}' on {data.platform.value} is already claimed by another student.")
             
        # Write to Redis for zero-db validation
        redis_key = f"student:{student_id}:platforms"
        await redis_client.hset(redis_key, data.platform.value, data.handle)
         
        return CompetitionProfileResponse(
            platform=profile.platform,
            handle=profile.handle,
            added_at=profile.created_at
        )
