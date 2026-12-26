"""Synchronous PostgreSQL team registration and logical-deadline reconciliation.

Commands commit their transaction; current() owns a separate session. Helpers flush without committing. All state
writers use the activity row as the serialization point, then team IDs in order.
"""
import asyncio
import hashlib
import json
import logging
from datetime import datetime, timedelta, timezone
from uuid import uuid4
from itertools import groupby

from sqlalchemy import func, or_, text, inspect
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlmodel import select

from app.api.dependencies.activities import ActivityPermissionVerifier
from app.core.config import settings
from app.exceptions import (CAMSException, AuthorizationError, ConflictError,
                            NotFoundError, ValidationError, ServiceUnavailableError)
from app.models import Activity, ActivityRegistration, Student, User, Organization
from app.models.competition import CompetitionProfile
from app.models.enums import ActivityStatus, RegistrationStatus, RegistrationMode
from app.models.team_registration import (
    ActivityTeam, ActivityTeamMembership, TeamRegistrationEvent,
    TeamRegistrationRequest, ACTIVE_TEAM_STATUSES, CONFIRMED_TEAM_STATUSES,
    waitlist_sequence,
)
from app.schemas.team_registration import (
    TeamResponse, TeamMember, TeamActions, MyTeamResponse, TeamListResponse,
    TeamCandidate, TeamCandidatesResponse, TeamEventsResponse, TeamEventResponse,
)
from app.services.block_service import BlockService
from app.services.activity_cluster_service import (
    find_other_active_role,
    has_manual_organizer_cancellation_in_siblings,
    lock_cluster_activity,
    resolve_host_id,
    sync_cluster_redis_caches,
)
from app.services.registration_policy import withdrawal_deadline
from app.utils.datetime_utils import ensure_timezone_aware

logger = logging.getLogger(__name__)


def fail(code, message, *, conflict=False, **details):
    error = ConflictError if conflict else ValidationError
    raise error(message, details={"code": code, **details})


class TeamRegistrationService:
    def __init__(self, session, actor=None, *, clock=None):
        self.session = session
        self.actor = actor
        self.clock = clock
        self.student_id = None
        self.admin = False
        self.activity = None
        self.now = None
        self.teams = []
        self.promotions = []
        self.request_id = None

    response_model = TeamResponse

    async def command_response(self, result):
        return await self.response(result)

    async def _time(self):
        # PostgreSQL now() is transaction-start time and is unsafe after a wait.
        return self.clock() if self.clock else (await self.session.exec(select(func.clock_timestamp()))).one()

    async def _lock(self, activity_id):
        await self.session.exec(text("SET LOCAL lock_timeout = '5s'"))
        try:
            _host, self.activity, _ = await lock_cluster_activity(self.session, activity_id)
        except NotFoundError:
            raise NotFoundError("Activity not found", details={"code": "ACTIVITY_NOT_FOUND"}) from None
        if self.activity.registration_mode != RegistrationMode.TEAM:
            fail("TEAM_MODE_REQUIRED", "This activity uses individual registration.")
        self.now = ensure_timezone_aware(await self._time())
        self.teams = list((await self.session.exec(select(ActivityTeam).where(
            ActivityTeam.activity_id == activity_id).order_by(ActivityTeam.id).with_for_update()
            .execution_options(populate_existing=True))).all())
        return self.activity

    @property
    def deadline(self):
        value = withdrawal_deadline(self.activity.start_date)
        if value is None:
            fail("TEAM_SCHEDULE_REQUIRED", "Team activity requires a first session.")
        return value

    @property
    def locked(self):
        return self.now >= self.deadline or self.activity.team_boundary_resolved_at is not None

    def _ordinary_open(self):
        # Check status before the deadline: self.locked needs start_date, so an
        # unscheduled DRAFT activity must not report TEAM_SCHEDULE_REQUIRED.
        if self.activity.status not in (ActivityStatus.PUBLISHED, ActivityStatus.ACTIVE):
            fail("TEAM_ACTIVITY_UNAVAILABLE", "Activity is not accepting membership changes.")
        if self.locked:
            fail("MEMBERSHIP_LOCKED", "Team memberships are locked.", conflict=True)

    def _creation_open(self):
        self._ordinary_open()
        if not settings.TEAM_REGISTRATION_ENABLED:
            fail("TEAM_REGISTRATION_DISABLED", "New team registration is disabled.")
        if self.activity.status != ActivityStatus.PUBLISHED or not self.activity.registration_open or not self.activity.registration_close:
            fail("TEAM_REGISTRATION_CLOSED", "Team registration is closed.")
        if not ensure_timezone_aware(self.activity.registration_open) <= self.now < ensure_timezone_aware(self.activity.registration_close):
            fail("TEAM_REGISTRATION_CLOSED", "Team registration is outside the registration window.")

    async def _identity(self, activity_id, administrative=False):
        if not self.actor or not self.actor.is_active:
            raise AuthorizationError("An active account is required.", details={"code": "TEAM_ACCOUNT_REQUIRED"})
        student = (await self.session.exec(select(Student).where(Student.user_id == self.actor.id))).first()
        self.student_id = student.id if student else None
        try:
            await ActivityPermissionVerifier(self.actor, self.session).verify_modification_permission(activity_id)
            self.admin = True
        except NotFoundError:
            raise NotFoundError("Activity not found", details={"code": "ACTIVITY_NOT_FOUND"}) from None
        except AuthorizationError:
            self.admin = False
        if administrative and not self.admin:
            raise AuthorizationError("Only the owning president or an administrator may manage teams.", details={"code": "TEAM_AUTHORITY_REQUIRED"})
        if not administrative and self.student_id is None:
            raise AuthorizationError("A student profile is required.", details={"code": "TEAM_STUDENT_REQUIRED"})

    async def _members(self, team):
        return list((await self.session.exec(select(ActivityTeamMembership).where(
            ActivityTeamMembership.team_id == team.id, ActivityTeamMembership.left_at.is_(None))
            .order_by(ActivityTeamMembership.id).execution_options(populate_existing=True))).all())

    async def _snapshot(self, team):
        members = await self._members(team)
        return {"status": team.status, "version": team.version, "leader_student_id": team.leader_student_id,
                "member_count": len(members), "membership_ids": [m.id for m in members],
                "student_ids": [m.student_id for m in members],
                "grace_expires_at": team.grace_expires_at.isoformat() if team.grace_expires_at else None,
                "minimum_size_waiver_event_id": team.minimum_size_waiver_event_id,
                "activity_start_date": self.activity.start_date.isoformat() if self.activity.start_date else None}

    async def _event(self, team, kind, before, *, effective=None, reason=None, administrative=False,
                     event_id=None, system=False, bump=True, waiver_id=None):
        if bump:
            team.version += 1
        self.session.add(team)
        await self.session.flush()
        after = await self._snapshot(team)
        if waiver_id:
            after["minimum_size_waiver_event_id"] = waiver_id
        event = TeamRegistrationEvent(
            id=event_id or str(uuid4()), team_id=team.id, activity_id=team.activity_id,
            event_type=kind, actor_user_id=None if system else (self.actor.id if self.actor else None),
            actor_snapshot=({"origin": "team_reconciliation"} if system or not self.actor else
                            {"id": self.actor.id, "name": self.actor.name, "user_type": self.actor.user_type}),
            affected_student_ids=sorted(set(before.get("student_ids", []) + after["student_ids"])),
            before_state=before, after_state=after, reason=reason,
            effective_at=effective or self.now, recorded_at=self.now,
            request_id=self.request_id, is_administrative_override=administrative)
        self.session.add(event)
        await self.session.flush()
        return event

    async def _selection(self, ids):
        if len(ids) != len(set(ids)):
            fail("TEAM_SIZE_INVALID", "Select each student exactly once.")
        org = await self.session.get(Organization, self.activity.org_id)
        if not org or not org.is_active:
            fail("MEMBER_INELIGIBLE", "The organizing organization is unavailable.")
        conflicting = []
        for sid in ids:
            row = (await self.session.exec(select(Student, User).join(User, Student.user_id == User.id).where(Student.id == sid))).first()
            if not row or not row[1].is_active or row[1].user_type != "STUDENT":
                fail("MEMBER_INELIGIBLE", "A selected student is unavailable.", student_ids=[sid])
            try:
                await BlockService.assert_not_blocked_db(self.session, self.activity.org_id, sid)
            except AuthorizationError:
                # Never disclose another student's private block reason.
                fail("MEMBER_INELIGIBLE", "A selected student is not eligible.", student_ids=[sid])
            if self.activity.required_platform_for_competition:
                profile = (await self.session.exec(select(CompetitionProfile.id).where(
                    CompetitionProfile.student_id == sid,
                    CompetitionProfile.platform == self.activity.required_platform_for_competition))).first()
                if not profile:
                    fail("MEMBER_INELIGIBLE", "A selected student needs a linked competition profile.", student_ids=[sid])
            membership = (await self.session.exec(select(ActivityTeamMembership.id).where(
                ActivityTeamMembership.activity_id == self.activity.id,
                ActivityTeamMembership.student_id == sid, ActivityTeamMembership.left_at.is_(None)))).first()
            if membership:
                conflicting.append(sid)
            other_role = await find_other_active_role(self.session, self.activity.id, sid)
            if other_role is not None:
                raise ConflictError(
                    f"A selected student already holds an active role ('{other_role.role_label}') in this event.",
                    details={
                        "error_code": "ALREADY_IN_OTHER_ROLE",
                        "code": "ALREADY_IN_OTHER_ROLE",
                        "active_activity_id": other_role.activity_id,
                        "active_role_label": other_role.role_label,
                        "student_ids": [sid],
                    },
                )
            if await has_manual_organizer_cancellation_in_siblings(
                self.session, self.activity.id, sid
            ):
                raise AuthorizationError(
                    "A selected student's registration for this event was cancelled by an organizer.",
                    details={
                        "error_code": "CANCELLED_FROM_EVENT",
                        "code": "CANCELLED_FROM_EVENT",
                        "student_ids": [sid],
                    },
                )
            projection = await self._projection(sid)
            if projection and (projection.team_id is None or projection.status not in (RegistrationStatus.WITHDRAWN, RegistrationStatus.CANCELLED)):
                if not membership:
                    fail("TEAM_PROJECTION_CONFLICT", "Student registration requires reconciliation.", conflict=True, student_ids=[sid])
        if conflicting:
            fail("STUDENT_ALREADY_IN_TEAM", "A selected student already belongs to a team.", conflict=True, student_ids=conflicting)

    async def _projection(self, sid):
        return (await self.session.exec(select(ActivityRegistration).where(
            ActivityRegistration.activity_id == self.activity.id,
            ActivityRegistration.student_id == sid))).first()

    async def _project(self, team, members, effective):
        for member in members:
            student = await self.session.get(Student, member.student_id)
            user = await self.session.get(User, student.user_id) if student else None
            if not user or not user.is_active:
                fail("TEAM_PROJECTION_CONFLICT", "A team member's account requires administrative repair.", conflict=True)
            reg = await self._projection(member.student_id)
            if reg and (reg.team_id is None or reg.status not in (RegistrationStatus.REGISTERED, RegistrationStatus.WITHDRAWN, RegistrationStatus.CANCELLED) or
                        (reg.status == RegistrationStatus.REGISTERED and (reg.team_id != team.id or team.status == 'WAITLISTED'))):
                fail("TEAM_PROJECTION_CONFLICT", "Student registration requires administrative repair.", conflict=True)
            if not reg:
                reg = ActivityRegistration(activity_id=self.activity.id, student_id=member.student_id)
            reg.team_id = team.id
            reg.status = RegistrationStatus.REGISTERED
            reg.registered_at = effective
            reg.withdrawn_at = reg.cancelled_at = reg.cancelled_by = reg.cancellation_reason = None
            reg.reviewed_by = reg.reviewed_at = reg.review_note = reg.questionnaire_answers = None
            reg.ticket_number = None
            reg.is_priority = reg.is_level_priority = reg.used_member_invite = False
            self.session.add(reg)
        await self.session.flush()

    async def _add(self, team, ids):
        for sid in ids:
            self.session.add(ActivityTeamMembership(activity_id=self.activity.id, team_id=team.id,
                student_id=sid, joined_at=self.now, added_by_user_id=self.actor.id))
        await self.session.flush()
        if team.status in CONFIRMED_TEAM_STATUSES:
            selected = [m for m in await self._members(team) if m.student_id in ids]
            await self._project(team, selected, self.now)

    async def _depart(self, team, member, kind, effective):
        # An audited retrospective schedule correction may move L before this
        # episode began. Preserve a valid history interval; the event and
        # boundary marker still record the corrected logical cutoff.
        effective = max(effective, ensure_timezone_aware(member.joined_at))
        member.left_at = effective
        member.departure_kind = kind
        member.removed_by_user_id = self.actor.id if self.actor and kind not in ("GRACE_CANCELLATION", "WAITLIST_EXPIRATION", "BOUNDARY_CANCELLATION", "ACTIVITY_CANCELLED") else None
        self.session.add(member)
        reg = await self._projection(member.student_id)
        if reg and reg.team_id == team.id and reg.status == RegistrationStatus.REGISTERED:
            voluntary = kind in ("SELF_WITHDRAWAL", "TEAM_WITHDRAWAL")
            reg.status = RegistrationStatus.WITHDRAWN if voluntary else RegistrationStatus.CANCELLED
            reg.withdrawn_at = effective if voluntary else None
            reg.cancelled_at = None if voluntary else effective
            reg.cancelled_by = member.removed_by_user_id if not voluntary else None
            reg.cancellation_reason = None if voluntary else kind
            self.session.add(reg)
        await self.session.flush()

    async def _end(self, team, status, kind, effective):
        for member in await self._members(team):
            await self._depart(team, member, kind, effective)
        team.status, team.ended_at, team.end_reason = status, effective, kind
        team.grace_started_at = team.grace_expires_at = team.minimum_size_waiver_event_id = None
        self.session.add(team)
        await self.session.flush()

    def _free(self):
        confirmed = sum(t.status in CONFIRMED_TEAM_STATUSES for t in self.teams)
        return self.activity.max_teams is None or confirmed < self.activity.max_teams

    async def _confirm(self, team, effective):
        members = await self._members(team)
        if len(members) < self.activity.team_size_min:
            fail("TEAM_SIZE_INVALID", "A waiting team must be complete to confirm.")
        if not self._free():
            fail("TEAM_CAPACITY_FULL", "All confirmed team places are occupied.", conflict=True)
        # A catch-up promotion can carry the logical time of an earlier slot
        # release, but no member can be registered before joining the team.
        effective = max(effective, max(ensure_timezone_aware(m.joined_at) for m in members))
        await self._project(team, members, effective)
        team.status, team.confirmed_at = "CONFIRMED", effective
        team.grace_started_at = team.grace_expires_at = None
        self.session.add(team)
        self.promotions.extend((m.student_id, team.activity_id) for m in members)
        await self.session.flush()
        return effective

    async def _promote(self, effective):
        for team in sorted((t for t in self.teams if t.status == "WAITLISTED"), key=lambda t: (t.waitlist_sequence, t.id)):
            if not self._free():
                break
            if len(await self._members(team)) < self.activity.team_size_min:
                continue
            before = await self._snapshot(team)
            confirmed_at = await self._confirm(team, effective)
            await self._event(team, "PROMOTED", before, effective=confirmed_at, system=True)

    async def reconcile(self):
        """Settle logical expiry in the caller's locked transaction; never commit."""
        if self.activity.status == ActivityStatus.DRAFT:
            return
        if self.activity.status == ActivityStatus.CANCELLED:
            await self.cancel_activity()
            return
        if self.activity.team_boundary_resolved_at:
            return
        boundary = self.now >= self.deadline
        due = []
        for team in self.teams:
            if team.status not in CONFIRMED_TEAM_STATUSES:
                continue
            complete = len(await self._members(team)) >= self.activity.team_size_min
            # At the boundary the totals loop below is the single normalizer,
            # retaining complete teams at effective L. Clearing grace here too
            # would add a second event and version bump stamped after L.
            if not boundary and complete and (team.status == "GRACE" or team.grace_expires_at):
                before = await self._snapshot(team)
                team.status = "CONFIRMED"
                team.grace_started_at = team.grace_expires_at = None
                await self._event(team, "GRACE_CLEARED", before, system=True)
            elif not complete and (boundary or (team.grace_expires_at and team.grace_expires_at <= self.now)):
                due.append((min(team.grace_expires_at or self.deadline, self.deadline), team.id, team))
        # Recover each missed release at its logical time. Multiple expiries at
        # the same instant settle together before eligible FIFO allocation.
        for effective, episodes in groupby(sorted(due, key=lambda row: row[:2]), key=lambda row: row[0]):
            for _, _, team in episodes:
                before = await self._snapshot(team)
                kind = "GRACE_CANCELLATION" if effective < self.deadline else "BOUNDARY_CANCELLATION"
                await self._end(team, "CANCELLED", kind, effective)
                await self._event(team, kind, before, effective=effective, system=True)
            if not boundary:
                await self._promote(effective)
        await self._promote(self.deadline if boundary else self.now)
        if boundary:
            totals = {"confirmed_teams": 0, "expired_teams": 0, "confirmed_members": 0}
            for team in self.teams:
                if team.status == "WAITLISTED":
                    before = await self._snapshot(team)
                    await self._end(team, "EXPIRED", "WAITLIST_EXPIRATION", self.deadline)
                    await self._event(team, "WAITLIST_EXPIRED", before, effective=self.deadline, system=True)
                    totals["expired_teams"] += 1
                elif team.status in CONFIRMED_TEAM_STATUSES:
                    before = await self._snapshot(team)
                    team.status = "CONFIRMED"
                    team.grace_started_at = team.grace_expires_at = None
                    await self._event(team, "BOUNDARY_RETAINED", before, effective=self.deadline, system=True)
                    totals["confirmed_teams"] += 1
                    totals["confirmed_members"] += before["member_count"]
            self.activity.team_boundary_effective_at = self.deadline
            self.activity.team_boundary_resolved_at = self.now
            self.session.add(self.activity)
            await self.session.flush()
            await self.activity_event("BOUNDARY_FINALIZED", {}, totals, effective=self.deadline, system=True)
            logger.info("Team boundary finalized activity=%s totals=%s", self.activity.id, totals)

    async def cancel_activity(self):
        for team in self.teams:
            if team.status in ACTIVE_TEAM_STATUSES:
                before = await self._snapshot(team)
                await self._end(team, "CANCELLED", "ACTIVITY_CANCELLED", self.now)
                await self._event(team, "ACTIVITY_CANCELLED", before, system=True)

    async def _size_transition(self, team, body=None, waiver_id=None):
        count = len(await self._members(team))
        if count > self.activity.team_size_max:
            fail("TEAM_SIZE_INVALID", "The team exceeds its maximum size.")
        if count < self.activity.team_size_min and body and getattr(body, "cancel_if_under_minimum", False):
            await self._end(team, "CANCELLED", "ADMINISTRATIVE_REMOVAL", self.now)
            return
        if team.status not in CONFIRMED_TEAM_STATUSES:
            return
        if count >= self.activity.team_size_min:
            team.status = "CONFIRMED"
            team.grace_started_at = team.grace_expires_at = team.minimum_size_waiver_event_id = None
        elif self.locked:
            if body and getattr(body, "cancel_if_under_minimum", False):
                await self._end(team, "CANCELLED", "ADMINISTRATIVE_REMOVAL", self.now)
            elif body and getattr(body, "retain_confirmed_under_minimum", False):
                team.status = "CONFIRMED"
                team.minimum_size_waiver_event_id = waiver_id
            else:
                fail("TEAM_MINIMUM_WAIVER_REQUIRED", "Cancel the team or explicitly retain the place with an audited minimum-size waiver.")
        elif team.status != "GRACE":
            team.status = "GRACE"
            team.minimum_size_waiver_event_id = None
            team.grace_started_at = self.now
            team.grace_expires_at = min(self.now + timedelta(seconds=self.activity.team_grace_seconds), self.deadline)
        self.session.add(team)
        # A waiver's audit FK is inserted by the caller before the next flush.

    async def _team(self, team_id):
        team = next((t for t in self.teams if t.id == team_id), None)
        if not team:
            raise NotFoundError("Team not found", details={"code": "TEAM_NOT_FOUND"})
        return team

    async def _execute(self, action, body, team_id, target_id):
        if action == "create":
            self._creation_open()
            ids = body.member_student_ids
            if ids.count(self.student_id) != 1 or not self.activity.team_size_min <= len(ids) <= self.activity.team_size_max:
                fail("TEAM_SIZE_INVALID", "Include yourself exactly once and submit a complete roster within the team size limits.")
            await self._selection(ids)
            # Reconciliation has already given eligible existing teams first claim.
            status = "CONFIRMED" if self._free() else "WAITLISTED"
            if status == "WAITLISTED":
                if not self.activity.has_waitlist:
                    fail("TEAM_CAPACITY_FULL", "All team places are occupied.", conflict=True)
                waiting = sum(t.status == "WAITLISTED" for t in self.teams)
                if self.activity.max_waitlisted_teams is not None and waiting >= self.activity.max_waitlisted_teams:
                    fail("TEAM_WAITLIST_FULL", "The team waitlist is full.", conflict=True)
            team = ActivityTeam(activity_id=self.activity.id, name=body.name, leader_student_id=self.student_id,
                status=status, created_at=self.now, confirmed_at=self.now if status == "CONFIRMED" else None,
                waitlisted_at=self.now if status == "WAITLISTED" else None,
                waitlist_sequence=(await self.session.exec(select(waitlist_sequence.next_value()))).one() if status == "WAITLISTED" else None)
            self.session.add(team)
            await self.session.flush()
            self.teams.append(team)
            await self._add(team, ids)
            await self._event(team, "CREATED", {}, bump=False)
            return team

        team = await self._team(team_id)
        members = await self._members(team)
        administrative = action == "admin"
        mine = next((m for m in members if m.student_id == self.student_id), None)
        leader = mine is not None and team.leader_student_id == self.student_id
        if not administrative and not mine:
            raise NotFoundError("Team is not accessible", details={"code": "TEAM_NOT_FOUND"})
        if not administrative and action != "leave" and not leader:
            raise AuthorizationError("Only the current leader may perform this action.", details={"code": "TEAM_LEADER_REQUIRED"})
        if team.version != body.expected_version:
            fail("TEAM_VERSION_CONFLICT", "The team changed. Refresh the roster and retry.", conflict=True, current_version=team.version, refetch=True)
        if not administrative:
            self._ordinary_open()
        if team.status not in ACTIVE_TEAM_STATUSES and not (administrative and body.action == "reinstate_team"):
            fail("TEAM_NOT_ACTIVE", "The team is no longer active.", conflict=True)
        if administrative and getattr(body, "retain_confirmed_under_minimum", False) and not self.locked:
            fail("TEAM_MINIMUM_WAIVER_NOT_AVAILABLE", "Before the membership deadline, repair the team during grace or explicitly cancel it.")
        before = await self._snapshot(team)
        event_id = str(uuid4())
        kind = action.upper()
        if action == "admin":
            if self.activity.status not in (ActivityStatus.PUBLISHED, ActivityStatus.ACTIVE):
                fail("TEAM_ACTIVITY_UNAVAILABLE", "Administrative correction requires a published or active activity.")
            kind = "ADMIN_" + body.action.upper()
            if body.action == "cancel_team":
                await self._end(team, "CANCELLED", "ADMINISTRATIVE_REMOVAL", self.now)
            elif body.action == "confirm_team":
                if self.locked:
                    fail("MEMBERSHIP_LOCKED", "Waiting teams cannot be confirmed after the boundary.", conflict=True)
                if team.status != "WAITLISTED":
                    fail("TEAM_NOT_WAITLISTED", "Only a waiting team may be confirmed.")
                await self._confirm(team, self.now)
            elif body.action == "reinstate_team":
                if team.status in ACTIVE_TEAM_STATUSES:
                    fail("TEAM_ALREADY_ACTIVE", "Only a terminal team can be reinstated.", conflict=True)
                ids = body.member_student_ids
                if ids.count(body.leader_student_id) != 1 or not self.activity.team_size_min <= len(ids) <= self.activity.team_size_max:
                    fail("TEAM_SIZE_INVALID", "Supply a complete roster including the leader exactly once.")
                await self._selection(ids)
                if not self._free():
                    fail("TEAM_CAPACITY_FULL", "No confirmed team place is available.", conflict=True)
                team.leader_student_id = body.leader_student_id
                team.status = "CONFIRMED"
                team.confirmed_at = self.now
                team.ended_at = team.end_reason = team.grace_started_at = team.grace_expires_at = team.minimum_size_waiver_event_id = None
                await self._add(team, ids)
            elif body.action == "replace_leader":
                if team.leader_student_id == body.leader_student_id:
                    fail("TEAM_NO_CHANGE", "This student is already the leader.")
                old_leader = next(m for m in members if m.student_id == team.leader_student_id)
                if body.leader_student_id not in [m.student_id for m in members]:
                    await self._selection([body.leader_student_id])
                    await self._add(team, [body.leader_student_id])
                team.leader_student_id = body.leader_student_id
                if body.remove_old_leader:
                    await self._depart(team, old_leader, "ADMINISTRATIVE_REMOVAL", self.now)
                await self._size_transition(team, body, event_id)
            elif body.action == "add_member":
                await self._selection(body.student_ids)
                await self._add(team, body.student_ids)
                await self._size_transition(team)
            elif body.action == "remove_member":
                member = next((m for m in members if m.student_id == body.student_id), None)
                if not member:
                    raise NotFoundError("Member not found", details={"code": "TEAM_MEMBER_NOT_FOUND"})
                if member.student_id == team.leader_student_id:
                    fail("LEADER_MUST_WITHDRAW_TEAM", "Replace the leader or cancel the team.")
                await self._depart(team, member, "ADMINISTRATIVE_REMOVAL", self.now)
                await self._size_transition(team, body, event_id)
        elif action == "add":
            await self._selection(body.student_ids)
            await self._add(team, body.student_ids)
            await self._size_transition(team)
        elif action in ("leave", "remove"):
            sid = self.student_id if action == "leave" else target_id
            member = next((m for m in members if m.student_id == sid), None)
            if not member:
                raise NotFoundError("Member not found", details={"code": "TEAM_MEMBER_NOT_FOUND"})
            if sid == team.leader_student_id:
                fail("LEADER_MUST_WITHDRAW_TEAM", "Leaders must withdraw the whole team.")
            await self._depart(team, member, "SELF_WITHDRAWAL" if action == "leave" else "LEADER_REMOVAL", self.now)
            await self._size_transition(team)
        elif action == "withdraw":
            await self._end(team, "WITHDRAWN", "TEAM_WITHDRAWAL", self.now)
        # Insert waiver event first because the team has an immediate reference.
        waiver = team.minimum_size_waiver_event_id
        if waiver == event_id:
            team.minimum_size_waiver_event_id = None
        await self._event(team, kind, before, reason=body.reason if administrative else None,
                          administrative=administrative, event_id=event_id,
                          waiver_id=event_id if waiver == event_id else None)
        if waiver == event_id:
            team.minimum_size_waiver_event_id = event_id
            self.session.add(team)
        if not self.locked and not (administrative and body.action == "cancel_team"):
            await self._promote(self.now)
        await self.session.flush()
        return team

    async def _reconcile_for_cancellation(self, activity_id):
        """Keep audited cancellation available during an allocation incident.

        A failed allocation must not partially promote teams or enqueue notices.
        Roll it back to a savepoint and refresh the locked state before allowing
        cancellation to remove the offending roster. If another broken roster
        remains, later cancellation commands can remove it in the same way.
        Ordinary commands and reads still fail closed on these conflicts.
        """
        promotion_count = len(self.promotions)
        try:
            async with self.session.begin_nested():
                await self.reconcile()
        except ConflictError as exc:
            if (exc.details or {}).get("code") != "TEAM_PROJECTION_CONFLICT":
                raise
            self.promotions = self.promotions[:promotion_count]
            logger.error("Team allocation requires repair; allowing audited cancellation activity=%s", activity_id)
            # Savepoint rollback expires changed ORM objects. Reload them under
            # the existing activity lock before version checks or serialization.
            await self._lock(activity_id)

    async def command(self, activity_id, action, body, key, *, path, method="POST", team_id=None, target_id=None, redis_client=None):
        if not key or not key.strip() or len(key.strip()) > 200:
            fail("IDEMPOTENCY_KEY_REQUIRED", "Supply a nonempty Idempotency-Key of at most 200 characters.")
        # Normalize once so retries with surrounding whitespace share a receipt.
        key = key.strip()
        await self._identity(activity_id, administrative=action in ("admin", "cancel_activity", "schedule_correction"))
        fingerprint = hashlib.sha256(json.dumps({"method": method, "path": path,
            "body": body.model_dump(mode="json")}, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        self.request_id = key
        cancellation = action == "cancel_activity" or (action == "admin" and body.action == "cancel_team")
        for attempt in range(3):
            try:
                await self._lock(activity_id)
                receipt = (await self.session.exec(select(TeamRegistrationRequest).where(
                    TeamRegistrationRequest.activity_id == activity_id, TeamRegistrationRequest.actor_user_id == self.actor.id,
                    TeamRegistrationRequest.idempotency_key == key))).first()
                if receipt:
                    if receipt.request_hash != fingerprint:
                        await self.session.commit()
                        fail("IDEMPOTENCY_KEY_REUSED", "This key was used for a different request.", conflict=True)
                    response = self.response_model.model_validate(receipt.response)
                    await self.session.commit()
                    return response
                # Ending the activity overrides allocation: never promote or
                # notify waiting teams immediately before cancelling them all.
                if action != "cancel_activity":
                    if cancellation:
                        await self._reconcile_for_cancellation(activity_id)
                    else:
                        await self.reconcile()
                        # Reconciliation writes live in the outer transaction;
                        # verify they did not leave a stale projection before
                        # running the command that depends on it.
                        if await self.consistency():
                            fail("TEAM_PROJECTION_CONFLICT", "Team records require administrative repair.", conflict=True)
                error = None
                response = None
                promotion_count = len(self.promotions)
                try:
                    async with self.session.begin_nested():
                        team = await self._execute(action, body, team_id, target_id)
                        if cancellation:
                            await self._reconcile_for_cancellation(activity_id)
                        if await self.consistency():
                            fail("TEAM_PROJECTION_CONFLICT", "Team projections require administrative repair.", conflict=True)
                        response = await self.command_response(team)
                        serialized = response.model_dump(mode="json")
                        self.session.add(TeamRegistrationRequest(actor_user_id=self.actor.id, activity_id=activity_id,
                            idempotency_key=key, request_hash=fingerprint, response=serialized, created_at=self.now))
                        await self.session.flush()
                        # Check deferred invariants inside the command savepoint so
                        # an integrity conflict cannot discard due housekeeping.
                        await self.session.exec(text("SET CONSTRAINTS ALL IMMEDIATE"))
                        await self.session.exec(text("SET CONSTRAINTS ALL DEFERRED"))
                except CAMSException as exc:
                    if (exc.details or {}).get("code") == "TEAM_PROJECTION_CONFLICT":
                        logger.error("Team projection conflict during command activity=%s students=%s",
                            activity_id, sorted((exc.details or {}).get("student_ids", [])))
                    error = exc
                    self.promotions = self.promotions[:promotion_count]
                except IntegrityError as exc:
                    orig = getattr(exc, "orig", None)
                    constraint_name = (
                        getattr(orig, "constraint_name", None)
                        or getattr(getattr(orig, "__cause__", None), "constraint_name", None)
                        or getattr(getattr(orig, "diag", None), "constraint_name", None)
                        or ""
                    )
                    if (
                        str(constraint_name) == "ck_cluster_single_active_role"
                        or "ck_cluster_single_active_role" in str(orig)
                    ):
                        error = ConflictError(
                            "A selected student already holds an active role in this event.",
                            details={
                                "error_code": "ALREADY_IN_OTHER_ROLE",
                                "code": "ALREADY_IN_OTHER_ROLE",
                            },
                        )
                    else:
                        # Expose the candidate IDs from this request so the caller
                        # can refresh exactly the rosters that raced.
                        students = []
                        for attr in ("student_ids", "member_student_ids"):
                            students.extend(getattr(body, attr, None) or [])
                        for attr in ("student_id", "leader_student_id"):
                            value = getattr(body, attr, None)
                            if value is not None:
                                students.append(value)
                        error = ConflictError("Team membership or capacity changed. Refresh and retry.",
                            details={"code": "TEAM_MEMBERSHIP_CONFLICT", "refetch": True,
                                     "student_ids": sorted(set(students))})
                    self.promotions = self.promotions[:promotion_count]
                try:
                    await self.session.commit()
                except IntegrityError:
                    # A deferred invariant failed on housekeeping writes in the
                    # outer transaction. The whole transaction is rolled back;
                    # surface a typed conflict instead of a redacted 503.
                    await self.session.rollback()
                    fail("TEAM_PROJECTION_CONFLICT", "Team state requires administrative repair.", conflict=True, retriable=True)
                await self.after_commit(activity_id, redis_client)
                if error:
                    raise error
                return response
            except CAMSException:
                # A domain failure after commit is safe; before commit releases locks.
                await self.session.rollback()
                raise
            except DBAPIError as exc:
                await self.session.rollback()
                sqlstate = getattr(exc.orig, "sqlstate", None) or getattr(exc.orig, "pgcode", None)
                if sqlstate in ("40P01", "40001") and attempt < 2:
                    self.promotions.clear()
                    await self.session.refresh(self.actor)
                    await self._identity(activity_id, administrative=action in ("admin", "cancel_activity", "schedule_correction"))
                    await asyncio.sleep(0.02 * (attempt + 1))
                    continue
                if sqlstate in ("55P03", "57014", "40P01", "40001"):
                    raise ConflictError("Team registration is busy. Retry with the same key.", details={"code": "TEAM_RETRY_REQUIRED", "retriable": True}) from None
                logger.exception("Team database transaction failed activity=%s", activity_id)
                raise ServiceUnavailableError("Team registration is temporarily unavailable. Retry with the same key.",
                    details={"code": "TEAM_SERVICE_UNAVAILABLE", "retriable": True}) from None
            except Exception:
                await self.session.rollback()
                raise

    async def after_commit(self, activity_id, redis_client=None):
        try:
            from app.services.team_scheduler import schedule_team_activity
            await schedule_team_activity(activity_id)
        except Exception:
            logger.exception("Team scheduling failed; sweep will recover activity=%s", activity_id)
        if redis_client:
            try:
                await redis_client.delete(f"activity:{activity_id}:details")
                if self.activity is not None:
                    await sync_cluster_redis_caches(
                        self.session, redis_client, resolve_host_id(self.activity)
                    )
            except Exception:
                logger.exception("Team metadata invalidation failed activity=%s", activity_id)
        try:
            from app.services.notification_service import notify_waitlist_promoted_background
        except Exception:
            logger.exception("Team promotion notifier unavailable; sweep will retry activity=%s", activity_id)
            self.promotions.clear()
            return
        for sid, aid in self.promotions:
            try:
                notify_waitlist_promoted_background(sid, aid)
            except Exception:
                logger.exception("Team promotion notification failed student=%s activity=%s", sid, aid)
        self.promotions.clear()

    async def response(self, team, *, historical_student=None):
        members = await self._members(team)
        historical = historical_student is not None
        if historical:
            # A former member sees their own episode, never later replacements.
            members = list((await self.session.exec(select(ActivityTeamMembership).where(
                ActivityTeamMembership.team_id == team.id,
                ActivityTeamMembership.student_id == historical_student,
                ActivityTeamMembership.left_at.is_not(None)).order_by(ActivityTeamMembership.id.desc()).limit(1))).all())
        views = []
        for member in members:
            row = (await self.session.exec(select(Student, User).join(User, Student.user_id == User.id)
                .where(Student.id == member.student_id))).one()
            student, user = row
            views.append(TeamMember(student_id=student.id, name=user.name,
                university_id=student.student_id, department=student.department,
                membership_id=member.id, joined_at=member.joined_at))
        count = len(members)
        active = team.status in ACTIVE_TEAM_STATUSES and not historical
        leader = active and team.leader_student_id == self.student_id
        mine = active and self.student_id in [m.student_id for m in members]
        mutable = active and not self.locked and self.activity.status in (ActivityStatus.PUBLISHED, ActivityStatus.ACTIVE)
        waiting = sorted((t for t in self.teams if t.status == "WAITLISTED"), key=lambda t: (t.waitlist_sequence, t.id))
        queue = next((i+1 for i,t in enumerate(waiting) if t.id == team.id), None) if not historical else None
        ended = members[0] if historical and members else None
        return TeamResponse(team_id=team.id, activity_id=team.activity_id, activity_title=self.activity.title,
            activity_status=self.activity.status, activity_start_date=self.activity.start_date, activity_end_date=self.activity.end_date,
            name=team.name, status=("WITHDRAWN" if ended and ended.departure_kind in ("SELF_WITHDRAWAL", "TEAM_WITHDRAWAL") else
                "EXPIRED" if ended and ended.departure_kind == "WAITLIST_EXPIRATION" else "CANCELLED") if historical else team.status,
            version=team.version, leader_student_id=None if historical else team.leader_student_id,
            members=views, member_count=count, team_size_min=self.activity.team_size_min, team_size_max=self.activity.team_size_max,
            complete=count >= self.activity.team_size_min and not historical,
            queue_position=queue, promotion_eligible=team.status == "WAITLISTED" and count >= self.activity.team_size_min and not self.locked and not historical,
            grace_started_at=None if historical else team.grace_started_at, grace_expires_at=None if historical else team.grace_expires_at,
            withdrawal_deadline=self.deadline, membership_locked=self.locked, server_time=self.now,
            minimum_size_waiver_event_id=None if historical else team.minimum_size_waiver_event_id,
            ended_at=ended.left_at if ended else team.ended_at,
            end_reason=ended.departure_kind if ended else team.end_reason, historical_view=historical,
            actions=TeamActions(can_add_members=bool(mutable and leader and count < self.activity.team_size_max),
                can_leave=bool(mutable and mine and not leader), can_remove_members=bool(mutable and leader and count > 1),
                can_withdraw_team=bool(mutable and leader), can_administer=self.admin))

    async def load_read(self, activity_id, *, administrative=False):
        await self._identity(activity_id, administrative=administrative)
        await ensure_team_registration_current(self.session, activity_id, clock=self.clock)
        # A fresh statement after the committed reconciliation; do not authorize
        # attendance or render rosters from an old projection snapshot.
        self.activity = (await self.session.exec(select(Activity).where(Activity.id == activity_id)
            .execution_options(populate_existing=True))).one()
        self.now = ensure_timezone_aware(await self._time())
        self.teams = list((await self.session.exec(select(ActivityTeam).where(ActivityTeam.activity_id == activity_id)
            .order_by(ActivityTeam.id).execution_options(populate_existing=True))).all())

    async def me(self, activity_id):
        await self.load_read(activity_id)
        membership = (await self.session.exec(select(ActivityTeamMembership).where(
            ActivityTeamMembership.activity_id == activity_id, ActivityTeamMembership.student_id == self.student_id)
            .order_by(ActivityTeamMembership.id.desc()))).all()
        current = next((m for m in membership if m.left_at is None), None)
        ended = next((m for m in membership if m.left_at is not None), None)
        can_create = False
        if not current:
            try:
                self._creation_open()
                await self._selection([self.student_id])
                can_create = self._free() or (self.activity.has_waitlist and (self.activity.max_waitlisted_teams is None or
                    sum(t.status == 'WAITLISTED' for t in self.teams) < self.activity.max_waitlisted_teams))
            except CAMSException:
                pass
        return MyTeamResponse(student_id=self.student_id, team=await self.response(await self._team(current.team_id)) if current else None,
            latest_ended=await self.response(await self._team(ended.team_id), historical_student=self.student_id) if ended else None,
            can_create_team=can_create, withdrawal_deadline=self.deadline, membership_locked=self.locked, server_time=self.now)

    async def detail(self, activity_id, team_id):
        await self.load_read(activity_id, administrative=self.actor.user_type == "ADMIN")
        team = await self._team(team_id)
        membership = (await self.session.exec(select(ActivityTeamMembership).where(
            ActivityTeamMembership.team_id == team_id, ActivityTeamMembership.student_id == self.student_id)
            .order_by(ActivityTeamMembership.id.desc()))).first() if self.student_id else None
        if not self.admin and not membership:
            raise NotFoundError("Team not found", details={"code": "TEAM_NOT_FOUND"})
        return await self.response(team, historical_student=self.student_id if membership and membership.left_at and not self.admin else None)

    async def listing(self, activity_id, status=None, cursor=0, limit=20):
        await self.load_read(activity_id, administrative=True)
        teams = [t for t in self.teams if t.id > cursor and (not status or t.status == status)]
        return TeamListResponse(teams=[await self.response(t) for t in teams[:limit]],
            next_cursor=teams[limit-1].id if len(teams) > limit else None)

    async def candidates(self, activity_id, q, limit):
        try:
            await self.load_read(activity_id, administrative=self.actor.user_type == "ADMIN")
        except ConflictError as exc:
            if (exc.details or {}).get('code') != 'TEAM_PROJECTION_CONFLICT':
                raise
            raise ServiceUnavailableError('Student search is temporarily unavailable.',
                details={'code': 'TEAM_SEARCH_UNAVAILABLE', 'retriable': True}) from None
        if not self.admin:
            current = (await self.session.exec(select(ActivityTeamMembership).where(
                ActivityTeamMembership.activity_id == activity_id, ActivityTeamMembership.student_id == self.student_id,
                ActivityTeamMembership.left_at.is_(None)))).first()
            if current:
                team = await self._team(current.team_id)
                if team.leader_student_id != self.student_id:
                    raise AuthorizationError("Only the team leader can search for members.", details={"code": "TEAM_LEADER_REQUIRED"})
                self._ordinary_open()
            else:
                self._creation_open()
                await self._selection([self.student_id])
        literal = q.strip().replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')
        rows = (await self.session.exec(select(Student, User).join(User, Student.user_id == User.id).where(
            or_(User.name.ilike(f'%{literal}%', escape='\\'), Student.student_id.ilike(f'%{literal}%', escape='\\')))
            .order_by(User.name, Student.student_id, Student.id).limit(limit))).all()
        candidates = []
        for student, user in rows:
            code = None
            try:
                await self._selection([student.id])
            except CAMSException as exc:
                internal_code = (exc.details or {}).get('code')
                code = 'STUDENT_ALREADY_IN_TEAM' if internal_code == 'STUDENT_ALREADY_IN_TEAM' else 'MEMBER_INELIGIBLE'
                if internal_code == 'TEAM_PROJECTION_CONFLICT':
                    logger.warning('Candidate projection conflict activity=%s student=%s', activity_id, student.id)
            candidates.append(TeamCandidate(student_id=student.id, name=user.name, university_id=student.student_id,
                department=student.department, selectable=code is None, unavailability_code=code))
        return TeamCandidatesResponse(candidates=candidates)

    async def events(self, activity_id, team_id=None, cursor=0, limit=20):
        # Immutable history remains readable during a projection incident and
        # does not need to trigger state reconciliation.
        await self._identity(activity_id, administrative=True)
        mode = (await self.session.exec(select(Activity.registration_mode).where(Activity.id == activity_id))).one()
        if mode != RegistrationMode.TEAM:
            fail('TEAM_MODE_REQUIRED', 'This activity uses individual registration.')
        if team_id is not None:
            exists = (await self.session.exec(select(ActivityTeam.id).where(ActivityTeam.activity_id == activity_id,
                ActivityTeam.id == team_id))).first()
            if exists is None:
                raise NotFoundError('Team not found', details={'code': 'TEAM_NOT_FOUND'})
        stmt = select(TeamRegistrationEvent).where(TeamRegistrationEvent.activity_id == activity_id,
            TeamRegistrationEvent.event_sequence > (cursor or 0))
        if team_id is not None:
            stmt = stmt.where(TeamRegistrationEvent.team_id == team_id)
        rows = list((await self.session.exec(stmt.order_by(TeamRegistrationEvent.event_sequence).limit(limit+1))).all())
        return TeamEventsResponse(events=[TeamEventResponse.model_validate(e) for e in rows[:limit]],
            next_cursor=rows[limit-1].event_sequence if len(rows)>limit else None)

    # Cheap, unlocked state probe. It intentionally does NOT take FOR UPDATE:
    # most consuming reads have nothing to reconcile, and serializing all of
    # them on the activity row caused spurious 5s lock-timeout 503s on scans.
    READY_CHECK_SQL = text("""
        SELECT a.registration_mode, a.status, a.start_date,
               a.team_boundary_resolved_at, a.max_teams,
               EXISTS (SELECT 1 FROM activity_teams t
                       WHERE t.activity_id = a.id AND t.status = 'GRACE'),
               EXISTS (SELECT 1 FROM activity_teams t
                       WHERE t.activity_id = a.id AND t.status IN ('CONFIRMED','GRACE')
                         AND t.grace_expires_at IS NOT NULL AND t.grace_expires_at <= :now),
               EXISTS (SELECT 1 FROM activity_teams t
                       WHERE t.activity_id = a.id AND t.status = 'WAITLISTED'
                         AND (SELECT count(*) FROM activity_team_memberships m
                              WHERE m.team_id = t.id AND m.left_at IS NULL) >= a.team_size_min),
               (SELECT count(*) FROM activity_teams t
                WHERE t.activity_id = a.id AND t.status IN ('CONFIRMED','GRACE'))
        FROM activities a WHERE a.id = :activity_id
    """)

    # Same rules as consistency(), but one unlocked query. A committed
    # projection cannot be transiently inconsistent to a READ COMMITTED read.
    MISMATCH_CHECK_SQL = text("""
        WITH expected AS (
            SELECT m.student_id AS sid, t.id AS tid
            FROM activity_team_memberships m
            JOIN activity_teams t ON t.id = m.team_id
            WHERE t.activity_id = :activity_id AND m.left_at IS NULL
              AND t.status IN ('CONFIRMED','GRACE')
        ), actual AS (
            SELECT student_id AS sid, team_id AS tid
            FROM activity_registrations
            WHERE activity_id = :activity_id AND status = 'REGISTERED'
        ), bad AS (
            (SELECT sid FROM expected EXCEPT SELECT sid FROM actual)
            UNION
            (SELECT sid FROM actual EXCEPT SELECT sid FROM expected)
            UNION
            SELECT e.sid FROM expected e JOIN actual a ON a.sid = e.sid
                  WHERE e.tid IS DISTINCT FROM a.tid
        )
        SELECT count(*) FROM bad
    """)

    @classmethod
    async def current(cls, activity_id, *, clock=None, session_factory=None):
        """Commit due work in an owned session, never a consuming caller's session.

        A cheap unlocked pre-check handles the common "nothing due" case: it
        still fails closed on projection mismatches, but avoids taking FOR
        UPDATE on the activity and every team (and re-adding scheduler jobs)
        for reads that have no state to settle. Command transactions use
        _lock()/reconcile() directly. The separate factory is injectable for
        independent-connection recovery tests.
        """
        if session_factory is None:
            from app.core.database import async_session_maker
            session_factory = async_session_maker
        async with session_factory() as session:
            service = cls(session, clock=clock)
            now = ensure_timezone_aware(await service._time())
            state = (await session.exec(cls.READY_CHECK_SQL.bindparams(
                activity_id=activity_id, now=now))).first()
            if state is None:
                return False
            (mode, status, start_date, boundary_resolved, max_teams,
             any_grace, due_grace, waiting_ready, confirmed) = state
            if mode != RegistrationMode.TEAM:
                return False
            boundary_due = (start_date is not None and
                            now >= ensure_timezone_aware(withdrawal_deadline(start_date)))
            work_due = status == ActivityStatus.CANCELLED or (
                status != ActivityStatus.DRAFT and boundary_resolved is None and
                (boundary_due or any_grace or due_grace or
                 (waiting_ready and (max_teams is None or confirmed < max_teams)))
            )
            if not work_due:
                mismatch = (await session.exec(cls.MISMATCH_CHECK_SQL.bindparams(
                    activity_id=activity_id))).scalar_one()
                if mismatch:
                    fail("TEAM_PROJECTION_CONFLICT", "Team registrations require repair. Please retry later.",
                         conflict=True, retriable=True)
                return False
            mismatch = False
            try:
                await service._lock(activity_id)
                await service.reconcile()
                mismatches = await service.consistency()
                if mismatches:
                    logger.error("Team projection mismatch activity=%s students=%s", activity_id, sorted(mismatches))
                    mismatch = True
                # Housekeeping must survive an ordinary domain rejection:
                # committing first means a mismatch cannot discard the boundary
                # marker, cancellations, promotions, or events.
                await session.commit()
            except DBAPIError:
                await session.rollback()
                logger.exception("Team reconciliation database failure activity=%s", activity_id)
                raise ServiceUnavailableError("Team registration recovery is temporarily unavailable.",
                    details={"code": "TEAM_RECONCILIATION_UNAVAILABLE", "retriable": True}) from None
            except Exception:
                await session.rollback()
                raise
            await service.after_commit(activity_id)
            if mismatch:
                fail("TEAM_PROJECTION_CONFLICT", "Team registrations require repair. Please retry later.", conflict=True, retriable=True)
            return True

    async def consistency(self):
        """Return stale/missing/wrong projections, for operations and tests."""
        expected = {}
        for team in self.teams:
            if team.status in CONFIRMED_TEAM_STATUSES:
                expected.update({m.student_id: team.id for m in await self._members(team)})
        actual = {r.student_id: r.team_id for r in (await self.session.exec(select(ActivityRegistration).where(
            ActivityRegistration.activity_id == self.activity.id, ActivityRegistration.status == RegistrationStatus.REGISTERED))).all()}
        return {sid: {"expected_team_id": expected.get(sid), "actual_team_id": actual.get(sid)}
                for sid in expected.keys() | actual.keys() if sid not in expected or sid not in actual or expected[sid] != actual[sid]}

    async def activity_event(self, kind, before, after, *, reason=None, effective=None, system=False):
        self.session.add(TeamRegistrationEvent(id=str(uuid4()), activity_id=self.activity.id,
            team_id=None, event_type=kind, actor_user_id=None if system else self.actor.id,
            actor_snapshot={"origin": "team_reconciliation"} if system else {"id": self.actor.id, "name": self.actor.name},
            affected_student_ids=[], before_state=before, after_state=after, reason=reason,
            effective_at=effective or self.now, recorded_at=self.now, request_id=self.request_id,
            is_administrative_override=not system))
        await self.session.flush()

    @classmethod
    async def student_teams(cls, session, student_id, include_ended=False):
        ids = (await session.exec(select(ActivityTeamMembership.activity_id).where(
            ActivityTeamMembership.student_id == student_id).distinct())).all()
        for activity_id in ids:
            await ensure_team_registration_current(session, activity_id)
        service = cls(session)
        service.student_id = student_id
        rows = (await session.exec(select(ActivityTeamMembership).where(
            ActivityTeamMembership.student_id == student_id).order_by(ActivityTeamMembership.id.desc()))).all()
        seen, responses = set(), []
        for row in rows:
            if row.activity_id in seen or (row.left_at is not None and not include_ended):
                continue
            seen.add(row.activity_id)
            service.activity = await session.get(Activity, row.activity_id)
            service.now = ensure_timezone_aware(await service._time())
            service.teams = list((await session.exec(select(ActivityTeam).where(ActivityTeam.activity_id == row.activity_id))).all())
            team = await service._team(row.team_id)
            response = await service.response(team, historical_student=student_id if row.left_at else None)
            responses.append({**response.model_dump(mode="json"), "student_id": student_id})
        return responses


async def ensure_team_registration_current(session, activity_id, *, clock=None):
    """Reconcile in an owned session, then refresh this caller's clean read state.

    Run before command writes/locks. Pending caller changes are never flushed,
    committed, discarded, or overwritten by this read preflight.
    """
    with session.no_autoflush:
        mode = (await session.exec(select(Activity.registration_mode).where(Activity.id == activity_id))).first()
    if mode != RegistrationMode.TEAM:
        return
    await TeamRegistrationService.current(activity_id, clock=clock)
    with session.no_autoflush:
        for obj in list(session.identity_map.values()):
            state = inspect(obj)
            belongs = (isinstance(obj, Activity) and state.identity[0] == activity_id) or (
                isinstance(obj, (ActivityTeam, ActivityTeamMembership, ActivityRegistration)) and
                state.dict.get('activity_id') == activity_id)
            if belongs and obj not in session.dirty and obj not in session.new and obj not in session.deleted:
                await session.refresh(obj, attribute_names=[column.key for column in state.mapper.column_attrs])
