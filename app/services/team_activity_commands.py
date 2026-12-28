"""Audited activity cancellation and explicit schedule corrections for team mode."""
from sqlmodel import select
from app.models import ActivitySession
from app.models.enums import ActivityStatus, SessionStatus
from app.models.team_registration import ACTIVE_TEAM_STATUSES
from app.schemas.activity import ActivityResponse
from app.services.activity_service import ActivityService
from app.services.team_registration_service import TeamRegistrationService, fail
from app.utils.datetime_utils import ensure_timezone_aware


class TeamActivityCommandService(TeamRegistrationService):
    response_model = ActivityResponse

    async def command_response(self, result):
        await ActivityService._team_counts(self.session, self.activity)
        return ActivityResponse.model_validate(self.activity)

    async def _execute(self, action, body, team_id, target_id):
        if self.activity.status not in (ActivityStatus.PUBLISHED, ActivityStatus.ACTIVE):
            fail('TEAM_ACTIVITY_UNAVAILABLE', 'Correction requires a published or active activity.')
        before = {'status': self.activity.status, 'start_date': self.activity.start_date.isoformat(),
            'end_date': self.activity.end_date.isoformat() if self.activity.end_date else None,
            'boundary_effective_at': self.activity.team_boundary_effective_at.isoformat() if self.activity.team_boundary_effective_at else None}
        snapshots = {t.id: await self._snapshot(t) for t in self.teams if t.status in ACTIVE_TEAM_STATUSES}
        if action == 'cancel_activity':
            for team in self.teams:
                if team.status in ACTIVE_TEAM_STATUSES:
                    await self._end(team, 'CANCELLED', 'ACTIVITY_CANCELLED', self.now)
                    await self._event(team, 'ADMIN_ACTIVITY_CANCELLED', snapshots[team.id], reason=body.reason, administrative=True)
            self.activity.status = ActivityStatus.CANCELLED
        elif action == 'schedule_correction':
            sessions = list((await self.session.exec(select(ActivitySession).where(ActivitySession.activity_id == self.activity.id))).all())
            target = next((s for s in sessions if s.id == body.session_id), None)
            if body.operation in ('update', 'delete') and not target:
                fail('TEAM_SESSION_NOT_FOUND', 'The session does not belong to this activity.')
            if body.operation == 'delete':
                if len(sessions) == 1:
                    fail('TEAM_SCHEDULE_REQUIRED', 'A published team activity must retain a session.')
                await self.session.delete(target)
                sessions.remove(target)
            else:
                start, end = ensure_timezone_aware(body.start_time), ensure_timezone_aware(body.end_time)
                if not start or not end or not body.session_date or end <= start:
                    fail('TEAM_SCHEDULE_INVALID', 'Supply a session date and valid start/end times.')
                if body.session_date != start.date():
                    fail('TEAM_SCHEDULE_INVALID', 'session_date must match the date of start_time.')
                if any(s.id != body.session_id and s.session_date == body.session_date for s in sessions):
                    fail('TEAM_SCHEDULE_INVALID', 'A session already exists on this date.')
                if body.operation == 'create':
                    target = ActivitySession(activity_id=self.activity.id, session_number=max(s.session_number for s in sessions)+1,
                        session_date=body.session_date, start_time=start, end_time=end, location=body.location, status=SessionStatus.SCHEDULED)
                    self.session.add(target)
                    sessions.append(target)
                else:
                    if target.start_time == start and target.end_time == end and target.session_date == body.session_date and target.location == body.location and body.registration_open is None and body.registration_close is None:
                        fail('TEAM_NO_CHANGE', 'This correction would not change the schedule.')
                    target.session_date, target.start_time, target.end_time, target.location = body.session_date, start, end, body.location
                    self.session.add(target)
            if body.registration_open is not None:
                self.activity.registration_open = ensure_timezone_aware(body.registration_open)
            if body.registration_close is not None:
                self.activity.registration_close = ensure_timezone_aware(body.registration_close)
            self.activity.start_date = min(s.start_time for s in sessions)
            self.activity.end_date = max(s.end_time for s in sessions)
            ActivityService.validate_team_settings(self.activity, publishing=True)
            for team in self.teams:
                if team.status == 'GRACE':
                    # A retrospective cutoff can precede the grace episode.
                    # Reconciliation below cancels it immediately; do not flush
                    # an impossible negative-duration intermediate episode.
                    if self.deadline > team.grace_started_at:
                        team.grace_expires_at = min(team.grace_expires_at, self.deadline)
                    self.session.add(team)
                if team.id in snapshots:
                    await self._event(team, 'ADMIN_SCHEDULE_CORRECTED', snapshots[team.id], reason=body.reason, administrative=True)
            await self.session.flush()
            # An earlier new boundary resolves in the same transaction. Existing
            # markers are retained; moving later never resurrects old outcomes.
            await self.reconcile()
        self.session.add(self.activity)
        await self.session.flush()

        from app.services.scheduled_action_service import (
            reconcile_scheduled_actions_for_activity_tx,
        )
        deleted_sid = (
            body.session_id
            if action == "schedule_correction" and getattr(body, "operation", None) == "delete"
            else None
        )
        await reconcile_scheduled_actions_for_activity_tx(
            self.session,
            self.activity.id,
            event_kind=f"team_{action}",
            deleted_session_id=deleted_sid,
            now_utc=self.now,
        )

        # Keep the informational reminder in step with cancellations and
        # schedule corrections. Local import avoids a module-level cycle.
        from app.services.scheduler_service import (
            cancel_attendance_reminder,
            schedule_attendance_reminder,
        )
        if self.activity.status == ActivityStatus.CANCELLED:
            cancel_attendance_reminder(self.activity.id)
        else:
            schedule_attendance_reminder(self.activity.id, self.activity.start_date)

        after = {'status': self.activity.status, 'start_date': self.activity.start_date.isoformat(),
            'end_date': self.activity.end_date.isoformat() if self.activity.end_date else None,
            'boundary_effective_at': self.activity.team_boundary_effective_at.isoformat() if self.activity.team_boundary_effective_at else None}
        await self.activity_event('ADMIN_'+action.upper(), before, after, reason=body.reason)
        return self.activity
