"""Business logic for team-based registration tracks."""

from __future__ import annotations

import secrets
from datetime import datetime, timezone
from typing import Optional

from sqlmodel import select, func
from sqlmodel.ext.asyncio.session import AsyncSession
from sqlalchemy.orm import selectinload

from app.exceptions import NotFoundError, ValidationError, ConflictError, AuthorizationError
from app.models.activity import Activity
from app.models.activity_registration import ActivityRegistration
from app.models.registration_waitlist import RegistrationWaitlist
from app.models.enums import (
    ActivityStatus,
    RegistrationStatus,
    TeamMemberStatus,
    TeamStatus,
    WaitlistStatus,
)
from app.models.registration_track import RegistrationTrack
from app.models.student import Student
from app.models.team import Team, TeamMember
from app.schemas.team_registration import (
    ApproveTeamRequest,
    RejectTeamRequest,
    TeamAnswersUpdateRequest,
    TeamCreateRequest,
    TeamJoinRequest,
    TeamJoinResponse,
    TeamListResponse,
    TeamMemberAnswersUpdateRequest,
    TeamMemberResponse,
    TeamResponse,
)
from app.services.registration_service import RegistrationService
from app.utils.datetime_utils import ensure_timezone_aware


_ACTIVE_TEAM_STATUSES = {
    TeamStatus.FORMING,
    TeamStatus.PENDING_APPROVAL,
    TeamStatus.WAITLISTED,
    TeamStatus.APPROVED,
}


class TeamRegistrationService:
    """Service for team-mode registration lifecycle."""

    @staticmethod
    async def _get_track_or_raise(
        session: AsyncSession,
        activity_id: int,
        track_id: int,
    ) -> RegistrationTrack:
        """Load and validate track for team mode operations."""
        track = await session.get(RegistrationTrack, track_id)
        if not track or track.activity_id != activity_id:
            raise NotFoundError(f"Track {track_id} not found for this activity.")
        if not track.is_active:
            raise ValidationError("This registration track is not active.")
        if not track.team_mode_enabled:
            raise ValidationError("This registration track does not support team registration.")
        return track

    @staticmethod
    def _validate_answers(schema: dict, answers: dict) -> None:
        """Reuse existing questionnaire validation rules."""
        RegistrationService._validate_questionnaire_answers(schema or {}, answers or {})

    @staticmethod
    async def _ensure_registration_open(activity: Activity) -> None:
        """Guard team operations behind same activity window rules as registration."""
        now = datetime.now(timezone.utc)

        if activity.status != ActivityStatus.PUBLISHED:
            raise ValidationError(
                f"Cannot register for activity with status '{activity.status.value}'. "
                "Only PUBLISHED activities accept registrations."
            )

        if activity.registration_open and now < ensure_timezone_aware(activity.registration_open):
            raise ValidationError(
                f"Registration opens on {activity.registration_open.strftime('%Y-%m-%d %H:%M')}. "
                "Please try again later."
            )

        if activity.registration_close and now > ensure_timezone_aware(activity.registration_close):
            raise ValidationError(
                f"Registration closed on {activity.registration_close.strftime('%Y-%m-%d %H:%M')}."
            )

    @staticmethod
    async def _ensure_student_not_registered_anyhow(
        session: AsyncSession,
        activity_id: int,
        track_id: int,
        student_id: int,
    ) -> None:
        """Prevent duplicate participation across individual and team flows."""
        registration_stmt = select(ActivityRegistration).where(
            ActivityRegistration.activity_id == activity_id,
            ActivityRegistration.track_id == track_id,
            ActivityRegistration.student_id == student_id,
            ActivityRegistration.status.in_(
                [
                    RegistrationStatus.PENDING_APPROVAL,
                    RegistrationStatus.REGISTERED,
                ]
            ),
        )
        registration_result = await session.exec(registration_stmt)
        if registration_result.first():
            raise ConflictError("You already have a registration in this track.")

        leader_stmt = select(Team).where(
            Team.activity_id == activity_id,
            Team.track_id == track_id,
            Team.leader_student_id == student_id,
            Team.status.in_(list(_ACTIVE_TEAM_STATUSES)),
        )
        leader_result = await session.exec(leader_stmt)
        if leader_result.first():
            raise ConflictError("You already lead a team in this track.")

        member_stmt = (
            select(TeamMember)
            .join(Team, Team.id == TeamMember.team_id)
            .where(
                Team.activity_id == activity_id,
                Team.track_id == track_id,
                TeamMember.student_id == student_id,
                Team.status.in_(list(_ACTIVE_TEAM_STATUSES)),
                TeamMember.status != TeamMemberStatus.LEFT,
            )
        )
        member_result = await session.exec(member_stmt)
        if member_result.first():
            raise ConflictError("You already joined a team in this track.")

    @staticmethod
    async def _get_team_with_relations(
        session: AsyncSession,
        activity_id: int,
        team_id: int,
    ) -> Team:
        """Load team aggregate with all required relations."""
        stmt = (
            select(Team)
            .options(
                selectinload(Team.track),  # type: ignore[arg-type]
                selectinload(Team.leader)  # type: ignore[arg-type]
                .selectinload(Student.user),  # type: ignore[arg-type]
                selectinload(Team.members)  # type: ignore[arg-type]
                .selectinload(TeamMember.student)  # type: ignore[arg-type]
                .selectinload(Student.user),  # type: ignore[arg-type]
            )
            .where(Team.id == team_id, Team.activity_id == activity_id)
            .limit(1)
        )
        result = await session.exec(stmt)
        team = result.first()
        if not team:
            raise NotFoundError("Team not found.")
        return team

    @staticmethod
    def _to_member_response(member: TeamMember) -> TeamMemberResponse:
        """Map TeamMember model to response schema."""
        student = member.student
        return TeamMemberResponse(
            id=member.id or 0,
            team_id=member.team_id,
            student_id=member.student_id,
            student_name=student.user.name if student and student.user else None,
            student_university_id=student.student_id if student else None,
            student_department=student.department.value if student else None,
            status=member.status,
            answers=member.answers,
            answers_submitted_at=member.answers_submitted_at,
            joined_at=member.joined_at,
        )

    @staticmethod
    def _to_team_response(team: Team, include_join_token: bool = False) -> TeamResponse:
        """Map Team aggregate model to response schema."""
        members = [m for m in team.members if m.status != TeamMemberStatus.LEFT]
        leader = team.leader
        track = team.track

        return TeamResponse(
            id=team.id or 0,
            activity_id=team.activity_id,
            track_id=team.track_id,
            track_name=track.name if track else None,
            leader_student_id=team.leader_student_id,
            leader_name=leader.user.name if leader and leader.user else None,
            leader_university_id=leader.student_id if leader else None,
            leader_department=leader.department.value if leader else None,
            team_name=team.team_name,
            join_token=team.join_token if include_join_token else None,
            status=team.status,
            team_answers=team.team_answers,
            team_answers_submitted_at=team.team_answers_submitted_at,
            submitted_at=team.submitted_at,
            reviewed_by=team.reviewed_by,
            reviewed_at=team.reviewed_at,
            review_note=team.review_note,
            created_at=team.created_at,
            updated_at=team.updated_at,
            total_members_including_leader=1 + len(members),
            members=[TeamRegistrationService._to_member_response(member) for member in members],
        )

    @staticmethod
    def _team_size(team: Team) -> int:
        """Return team size including leader and non-left members."""
        active_members = [m for m in team.members if m.status != TeamMemberStatus.LEFT]
        return 1 + len(active_members)

    @staticmethod
    async def _count_waitlisted_team_slots(
        session: AsyncSession,
        activity_id: int,
        track_id: int,
        exclude_team_id: Optional[int] = None,
    ) -> int:
        """Count occupied waitlist slots by waitlisted teams (leader + active members)."""
        stmt = (
            select(Team)
            .options(selectinload(Team.members))  # type: ignore[arg-type]
            .where(
                Team.activity_id == activity_id,
                Team.track_id == track_id,
                Team.status == TeamStatus.WAITLISTED,
            )
        )
        if exclude_team_id is not None:
            stmt = stmt.where(Team.id != exclude_team_id)

        result = await session.exec(stmt)
        teams = result.all()
        return sum(TeamRegistrationService._team_size(team) for team in teams)

    @staticmethod
    async def _place_team_on_waitlist(
        session: AsyncSession,
        team: Team,
        review_note: str,
        reviewer_user_id: Optional[str] = None,
    ) -> None:
        """Transition a submitted team into WAITLISTED state."""
        now = datetime.now(timezone.utc)

        team.status = TeamStatus.WAITLISTED
        if team.submitted_at is None:
            team.submitted_at = now
        if reviewer_user_id is not None:
            team.reviewed_by = reviewer_user_id
            team.reviewed_at = now
        team.review_note = review_note
        team.updated_at = now
        session.add(team)

    @staticmethod
    async def create_team(
        session: AsyncSession,
        activity_id: int,
        leader_student_id: int,
        request: TeamCreateRequest,
    ) -> TeamResponse:
        """Create a team for a team-enabled registration track."""
        activity = await session.get(Activity, activity_id)
        if not activity:
            raise NotFoundError(f"Activity with id {activity_id} not found")

        await TeamRegistrationService._ensure_registration_open(activity)

        track = await TeamRegistrationService._get_track_or_raise(
            session,
            activity_id,
            request.track_id,
        )

        await TeamRegistrationService._ensure_student_not_registered_anyhow(
            session,
            activity_id,
            track.id or 0,
            leader_student_id,
        )

        team_answers = request.team_answers or {}
        TeamRegistrationService._validate_answers(track.team_questions_schema or {}, team_answers)

        team = Team(
            activity_id=activity_id,
            track_id=track.id or 0,
            leader_student_id=leader_student_id,
            team_name=request.team_name,
            join_token=secrets.token_urlsafe(24),
            status=TeamStatus.FORMING,
            team_answers=team_answers,
            team_answers_submitted_at=datetime.now(timezone.utc),
            created_at=datetime.now(timezone.utc),
            updated_at=datetime.now(timezone.utc),
        )
        session.add(team)
        await session.commit()

        hydrated = await TeamRegistrationService._get_team_with_relations(
            session,
            activity_id,
            team.id or 0,
        )
        return TeamRegistrationService._to_team_response(hydrated, include_join_token=True)

    @staticmethod
    async def join_team(
        session: AsyncSession,
        activity_id: int,
        student_id: int,
        request: TeamJoinRequest,
    ) -> TeamJoinResponse:
        """Join a team via share token and submit member answers in one step."""
        stmt = (
            select(Team)
            .options(selectinload(Team.track), selectinload(Team.members))  # type: ignore[arg-type]
            .where(
                Team.activity_id == activity_id,
                Team.join_token == request.join_token,
            )
            .limit(1)
        )
        result = await session.exec(stmt)
        team = result.first()
        if not team:
            raise NotFoundError("Invalid team join link.")

        if team.status != TeamStatus.FORMING:
            raise ValidationError("This team is no longer accepting new members.")

        if team.leader_student_id == student_id:
            raise ValidationError("Team leader cannot join via invite link.")

        track = team.track
        if not track:
            raise ValidationError("Team track is missing.")

        if not track.team_mode_enabled:
            raise ValidationError("This track does not support team registration.")

        await TeamRegistrationService._ensure_student_not_registered_anyhow(
            session,
            activity_id,
            team.track_id,
            student_id,
        )

        existing_member = next((m for m in team.members if m.student_id == student_id and m.status != TeamMemberStatus.LEFT), None)
        if existing_member:
            raise ConflictError("You are already a member of this team.")

        current_member_count = len([m for m in team.members if m.status != TeamMemberStatus.LEFT])
        current_total_size = 1 + current_member_count
        if track.team_size_max is not None and current_total_size >= track.team_size_max:
            raise ValidationError("This team is full.")

        answers = request.answers or {}
        TeamRegistrationService._validate_answers(track.member_questions_schema or {}, answers)

        member = TeamMember(
            team_id=team.id or 0,
            student_id=student_id,
            status=TeamMemberStatus.COMPLETED,
            answers=answers,
            answers_submitted_at=datetime.now(timezone.utc),
            joined_at=datetime.now(timezone.utc),
            updated_at=datetime.now(timezone.utc),
        )
        session.add(member)

        team.updated_at = datetime.now(timezone.utc)
        session.add(team)
        await session.commit()

        refreshed_stmt = (
            select(TeamMember)
            .options(
                selectinload(TeamMember.student)  # type: ignore[arg-type]
                .selectinload(Student.user)  # type: ignore[arg-type]
            )
            .where(TeamMember.id == member.id)
            .limit(1)
        )
        refreshed_result = await session.exec(refreshed_stmt)
        refreshed_member = refreshed_result.first()
        if not refreshed_member:
            raise NotFoundError("Joined team member not found after creation.")

        return TeamJoinResponse(
            success=True,
            message="Successfully joined team.",
            team_id=team.id or 0,
            member=TeamRegistrationService._to_member_response(refreshed_member),
        )

    @staticmethod
    async def update_leader_team_answers(
        session: AsyncSession,
        activity_id: int,
        team_id: int,
        leader_student_id: int,
        request: TeamAnswersUpdateRequest,
    ) -> TeamResponse:
        """Allow team leader to update team-level answers before submission."""
        team = await TeamRegistrationService._get_team_with_relations(session, activity_id, team_id)
        if team.leader_student_id != leader_student_id:
            raise AuthorizationError("Only team leader can update team answers.")
        if team.status != TeamStatus.FORMING:
            raise ValidationError("Team answers can only be edited while team is forming.")

        track = team.track
        if not track:
            raise ValidationError("Team track is missing.")

        answers = request.answers or {}
        TeamRegistrationService._validate_answers(track.team_questions_schema or {}, answers)

        team.team_answers = answers
        team.team_answers_submitted_at = datetime.now(timezone.utc)
        team.updated_at = datetime.now(timezone.utc)
        session.add(team)
        await session.commit()

        hydrated = await TeamRegistrationService._get_team_with_relations(session, activity_id, team_id)
        return TeamRegistrationService._to_team_response(hydrated, include_join_token=True)

    @staticmethod
    async def update_my_member_answers(
        session: AsyncSession,
        activity_id: int,
        team_id: int,
        student_id: int,
        request: TeamMemberAnswersUpdateRequest,
    ) -> TeamMemberResponse:
        """Allow teammates to update their own answers before team submission."""
        stmt = (
            select(TeamMember)
            .options(
                selectinload(TeamMember.team)  # type: ignore[arg-type]
                .selectinload(Team.track),  # type: ignore[arg-type]
                selectinload(TeamMember.student)  # type: ignore[arg-type]
                .selectinload(Student.user),  # type: ignore[arg-type]
            )
            .where(
                TeamMember.team_id == team_id,
                TeamMember.student_id == student_id,
            )
            .limit(1)
        )
        result = await session.exec(stmt)
        member = result.first()
        if not member:
            raise NotFoundError("You are not a member of this team.")

        team = member.team
        if not team or team.activity_id != activity_id:
            raise NotFoundError("Team not found for this activity.")

        if team.leader_student_id == student_id:
            raise AuthorizationError("Team leader cannot submit teammate answers.")

        if team.status != TeamStatus.FORMING:
            raise ValidationError("Member answers can only be edited while team is forming.")

        track = team.track
        if not track:
            raise ValidationError("Team track is missing.")

        answers = request.answers or {}
        TeamRegistrationService._validate_answers(track.member_questions_schema or {}, answers)

        member.answers = answers
        member.answers_submitted_at = datetime.now(timezone.utc)
        member.status = TeamMemberStatus.COMPLETED
        member.updated_at = datetime.now(timezone.utc)
        session.add(member)

        team.updated_at = datetime.now(timezone.utc)
        session.add(team)

        await session.commit()

        refreshed_stmt = (
            select(TeamMember)
            .options(
                selectinload(TeamMember.student)  # type: ignore[arg-type]
                .selectinload(Student.user),  # type: ignore[arg-type]
            )
            .where(TeamMember.id == member.id)
            .limit(1)
        )
        refreshed_result = await session.exec(refreshed_stmt)
        refreshed_member = refreshed_result.first()
        if not refreshed_member:
            raise NotFoundError("Team member not found after update.")

        return TeamRegistrationService._to_member_response(refreshed_member)

    @staticmethod
    async def _create_registrations_for_approved_team(
        session: AsyncSession,
        team: Team,
        reviewer_user_id: Optional[str],
        review_note: Optional[str],
        allow_waitlist: bool = False,
    ) -> TeamStatus:
        """Create per-student registrations when a team is approved.

        Returns:
            TeamStatus.APPROVED when registrations are created,
            TeamStatus.WAITLISTED when team is parked on waitlist.
        """
        track = team.track
        if not track:
            raise ValidationError("Team track is missing.")

        if not track.team_mode_enabled:
            raise ValidationError("Track is not team-enabled.")

        member_records = [m for m in team.members if m.status != TeamMemberStatus.LEFT]
        student_ids = [team.leader_student_id] + [m.student_id for m in member_records]
        slots_needed = len(student_ids)

        lock_stmt = (
            select(RegistrationTrack)
            .where(RegistrationTrack.id == team.track_id)
            .with_for_update()
        )
        lock_result = await session.exec(lock_stmt)
        locked_track = lock_result.first()
        if not locked_track:
            raise ValidationError("Team track no longer exists.")

        current_registered_stmt = select(func.count(ActivityRegistration.id)).where(
            ActivityRegistration.activity_id == team.activity_id,
            ActivityRegistration.track_id == team.track_id,
            ActivityRegistration.status == RegistrationStatus.REGISTERED,
        )
        current_registered = (await session.exec(current_registered_stmt)).one() or 0

        if (
            locked_track.max_participants is not None
            and current_registered + slots_needed > locked_track.max_participants
        ):
            if not allow_waitlist:
                raise ValidationError(
                    "Track does not have enough capacity for this full team. "
                    "Partial team registration is not allowed."
                )

            if not locked_track.has_waitlist:
                raise ValidationError("Track is full and does not have a waitlist.")

            individual_waiting_stmt = select(func.count(RegistrationWaitlist.id)).where(
                RegistrationWaitlist.activity_id == team.activity_id,
                RegistrationWaitlist.track_id == team.track_id,
                RegistrationWaitlist.status == WaitlistStatus.WAITING,
            )
            individual_waiting = (await session.exec(individual_waiting_stmt)).one() or 0

            team_waitlisted_slots = await TeamRegistrationService._count_waitlisted_team_slots(
                session=session,
                activity_id=team.activity_id,
                track_id=team.track_id,
                exclude_team_id=team.id,
            )
            total_waitlist_slots_in_use = individual_waiting + team_waitlisted_slots

            if (
                locked_track.waitlist_max is not None
                and total_waitlist_slots_in_use + slots_needed > locked_track.waitlist_max
            ):
                raise ValidationError(
                    "Track is full and the waitlist is also full for this team size."
                )

            await TeamRegistrationService._place_team_on_waitlist(
                session=session,
                team=team,
                reviewer_user_id=reviewer_user_id,
                review_note=(
                    review_note
                    or "Track is currently full. Team placed on waitlist as an atomic unit."
                ),
            )
            return TeamStatus.WAITLISTED

        # Double-check no member already has active registration in this track.
        existing_stmt = select(ActivityRegistration).where(
            ActivityRegistration.activity_id == team.activity_id,
            ActivityRegistration.track_id == team.track_id,
            ActivityRegistration.student_id.in_(student_ids),
            ActivityRegistration.status.in_(
                [
                    RegistrationStatus.PENDING_APPROVAL,
                    RegistrationStatus.REGISTERED,
                ]
            ),
        )
        existing_result = await session.exec(existing_stmt)
        if existing_result.first():
            raise ConflictError(
                "At least one team member already has an active registration in this track."
            )

        now = datetime.now(timezone.utc)

        leader_registration = ActivityRegistration(
            activity_id=team.activity_id,
            student_id=team.leader_student_id,
            track_id=team.track_id,
            status=RegistrationStatus.REGISTERED,
            registered_at=now,
            questionnaire_answers={
                "team_id": team.id,
                "role": "LEADER",
                "team_answers": team.team_answers or {},
            },
            questionnaire_submitted_at=team.team_answers_submitted_at,
            questionnaire_updated_at=team.team_answers_submitted_at,
            reviewed_by=reviewer_user_id,
            reviewed_at=now,
            review_note=review_note,
        )
        session.add(leader_registration)

        for member in member_records:
            reg = ActivityRegistration(
                activity_id=team.activity_id,
                student_id=member.student_id,
                track_id=team.track_id,
                status=RegistrationStatus.REGISTERED,
                registered_at=now,
                questionnaire_answers={
                    "team_id": team.id,
                    "role": "MEMBER",
                    "member_answers": member.answers or {},
                },
                questionnaire_submitted_at=member.answers_submitted_at,
                questionnaire_updated_at=member.answers_submitted_at,
                reviewed_by=reviewer_user_id,
                reviewed_at=now,
                review_note=review_note,
            )
            session.add(reg)

        team.status = TeamStatus.APPROVED
        team.reviewed_by = reviewer_user_id
        team.reviewed_at = now
        team.review_note = review_note
        team.updated_at = now
        session.add(team)
        return TeamStatus.APPROVED

    @staticmethod
    async def submit_team(
        session: AsyncSession,
        activity_id: int,
        team_id: int,
        leader_student_id: int,
    ) -> TeamResponse:
        """Submit team for review or auto-approve based on track policy."""
        team = await TeamRegistrationService._get_team_with_relations(session, activity_id, team_id)
        if team.leader_student_id != leader_student_id:
            raise AuthorizationError("Only team leader can submit the team.")
        if team.status != TeamStatus.FORMING:
            raise ValidationError("Only forming teams can be submitted.")

        activity = await session.get(Activity, activity_id)
        if not activity:
            raise NotFoundError(f"Activity with id {activity_id} not found")

        await TeamRegistrationService._ensure_registration_open(activity)

        track = team.track
        if not track:
            raise ValidationError("Team track is missing.")

        members = [m for m in team.members if m.status != TeamMemberStatus.LEFT]
        total_size = 1 + len(members)

        if track.team_size_min is not None and total_size < track.team_size_min:
            raise ValidationError(
                f"Team must have at least {track.team_size_min} members including leader."
            )
        if track.team_size_max is not None and total_size > track.team_size_max:
            raise ValidationError(
                f"Team exceeds maximum size of {track.team_size_max} including leader."
            )

        TeamRegistrationService._validate_answers(
            track.team_questions_schema or {},
            team.team_answers or {},
        )

        for member in members:
            TeamRegistrationService._validate_answers(
                track.member_questions_schema or {},
                member.answers or {},
            )

        now = datetime.now(timezone.utc)
        team.submitted_at = now
        team.updated_at = now

        if track.requires_approval:
            team.status = TeamStatus.PENDING_APPROVAL
            session.add(team)
            await session.commit()

            hydrated = await TeamRegistrationService._get_team_with_relations(session, activity_id, team_id)
            return TeamRegistrationService._to_team_response(hydrated, include_join_token=True)

        await TeamRegistrationService._create_registrations_for_approved_team(
            session=session,
            team=team,
            reviewer_user_id=None,
            review_note="Auto-approved: track does not require approval.",
            allow_waitlist=True,
        )
        await session.commit()

        hydrated = await TeamRegistrationService._get_team_with_relations(session, activity_id, team_id)
        return TeamRegistrationService._to_team_response(hydrated, include_join_token=True)

    @staticmethod
    async def get_team_for_student(
        session: AsyncSession,
        activity_id: int,
        team_id: int,
        student_id: int,
    ) -> TeamResponse:
        """Return team details for leader or members."""
        team = await TeamRegistrationService._get_team_with_relations(session, activity_id, team_id)

        is_leader = team.leader_student_id == student_id
        is_member = any(
            member.student_id == student_id and member.status != TeamMemberStatus.LEFT
            for member in team.members
        )
        if not is_leader and not is_member:
            raise AuthorizationError("You are not a member of this team.")

        return TeamRegistrationService._to_team_response(team, include_join_token=is_leader)

    @staticmethod
    async def list_activity_teams(
        session: AsyncSession,
        activity_id: int,
        track_id: Optional[int] = None,
        status: Optional[TeamStatus] = None,
    ) -> TeamListResponse:
        """List teams for an activity (president/admin scope)."""
        activity = await session.get(Activity, activity_id)
        if not activity:
            raise NotFoundError(f"Activity with id {activity_id} not found")

        stmt = (
            select(Team)
            .options(
                selectinload(Team.track),  # type: ignore[arg-type]
                selectinload(Team.leader)  # type: ignore[arg-type]
                .selectinload(Student.user),  # type: ignore[arg-type]
                selectinload(Team.members)  # type: ignore[arg-type]
                .selectinload(TeamMember.student)  # type: ignore[arg-type]
                .selectinload(Student.user),  # type: ignore[arg-type]
            )
            .where(Team.activity_id == activity_id)
            .order_by(Team.created_at.asc())
        )

        if track_id is not None:
            stmt = stmt.where(Team.track_id == track_id)
        if status is not None:
            stmt = stmt.where(Team.status == status)

        result = await session.exec(stmt)
        teams = result.all()

        return TeamListResponse(
            activity_id=activity_id,
            total=len(teams),
            items=[TeamRegistrationService._to_team_response(team) for team in teams],
        )

    @staticmethod
    async def list_pending_teams(
        session: AsyncSession,
        activity_id: int,
        track_id: Optional[int] = None,
    ) -> TeamListResponse:
        """List pending team applications for review."""
        return await TeamRegistrationService.list_activity_teams(
            session=session,
            activity_id=activity_id,
            track_id=track_id,
            status=TeamStatus.PENDING_APPROVAL,
        )

    @staticmethod
    async def approve_team(
        session: AsyncSession,
        activity_id: int,
        team_id: int,
        reviewer_user_id: str,
        request: ApproveTeamRequest,
    ) -> TeamResponse:
        """Approve pending/waitlisted team and create per-student registrations."""
        team = await TeamRegistrationService._get_team_with_relations(session, activity_id, team_id)
        if team.status not in (TeamStatus.PENDING_APPROVAL, TeamStatus.WAITLISTED):
            raise ValidationError("Only pending or waitlisted teams can be approved.")

        await TeamRegistrationService._create_registrations_for_approved_team(
            session=session,
            team=team,
            reviewer_user_id=reviewer_user_id,
            review_note=request.note,
            allow_waitlist=True,
        )
        await session.commit()

        hydrated = await TeamRegistrationService._get_team_with_relations(session, activity_id, team_id)
        return TeamRegistrationService._to_team_response(hydrated)

    @staticmethod
    async def promote_waitlisted_team_if_possible(
        session: AsyncSession,
        activity_id: int,
        track_id: int,
    ) -> Optional[Team]:
        """Promote earliest waitlisted team for a track if capacity allows now."""
        stmt = (
            select(Team)
            .options(
                selectinload(Team.track),  # type: ignore[arg-type]
                selectinload(Team.members),  # type: ignore[arg-type]
            )
            .where(
                Team.activity_id == activity_id,
                Team.track_id == track_id,
                Team.status == TeamStatus.WAITLISTED,
            )
            .order_by(Team.submitted_at.asc(), Team.created_at.asc(), Team.id.asc())
            .limit(1)
        )
        result = await session.exec(stmt)
        team = result.first()
        if not team:
            return None

        try:
            await TeamRegistrationService._create_registrations_for_approved_team(
                session=session,
                team=team,
                reviewer_user_id=None,
                review_note="Auto-promoted from team waitlist after capacity opened.",
                allow_waitlist=False,
            )
        except ValidationError:
            return None

        return team

    @staticmethod
    async def reject_team(
        session: AsyncSession,
        activity_id: int,
        team_id: int,
        reviewer_user_id: str,
        request: RejectTeamRequest,
    ) -> TeamResponse:
        """Reject pending team application."""
        team = await TeamRegistrationService._get_team_with_relations(session, activity_id, team_id)
        if team.status != TeamStatus.PENDING_APPROVAL:
            raise ValidationError("Only pending teams can be rejected.")

        team.status = TeamStatus.REJECTED
        team.reviewed_by = reviewer_user_id
        team.reviewed_at = datetime.now(timezone.utc)
        team.review_note = request.reason
        team.updated_at = datetime.now(timezone.utc)
        session.add(team)
        await session.commit()

        hydrated = await TeamRegistrationService._get_team_with_relations(session, activity_id, team_id)
        return TeamRegistrationService._to_team_response(hydrated)
