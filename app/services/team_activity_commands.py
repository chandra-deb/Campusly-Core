"""Audited activity cancellation and explicit schedule corrections for team mode."""
from sqlmodel import select
from app.exceptions import ValidationError
from app.models import Activity, ActivitySession
from app.models.enums import ActivityStatus, RegistrationMode, SessionStatus
from app.models.team_registration import ACTIVE_TEAM_STATUSES, ActivityTeam
from app.schemas.activity import ActivityResponse
from app.services.activity_cluster_service import (
    LIVE_CLUSTER_STATUSES,
    cancel_activity_jobs,
    cascade_host_status_in_tx,
    reschedule_cluster_member_jobs,
    resolve_host_id,
    sync_cluster_dates_in_tx,
    sync_cluster_redis_caches,
    validate_host_session_change_for_cluster,
)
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
        if action == 'schedule_correction' and self.activity.parent_activity_id is not None:
            raise ValidationError(
                'Manage sessions on the Host activity.',
                details={
                    'error_code': 'CHILD_SESSIONS_MANAGED_ON_HOST',
                    'code': 'CHILD_SESSIONS_MANAGED_ON_HOST',
                },
            )

        # Lock children in ascending ID order when acting on a Host so cascades
        # and schedule propagation are strictly ordered under the Host root lock.
        children: list[Activity] = []
        if self.activity.parent_activity_id is None:
            children = list(
                (
                    await self.session.exec(
                        select(Activity)
                        .where(Activity.parent_activity_id == self.activity.id)
                        .order_by(Activity.id.asc())
                        .with_for_update()
                        .execution_options(populate_existing=True)
                    )
                ).all()
            )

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
            if self.activity.parent_activity_id is None and children:
                await cascade_host_status_in_tx(
                    self.session,
                    self.activity,
                    children,
                    ActivityStatus.CANCELLED,
                    now=self.now,
                    actor=self.actor,
                    reason=body.reason,
                )
        elif action == 'schedule_correction':
            sessions = list((await self.session.exec(select(ActivitySession).where(ActivitySession.activity_id == self.activity.id))).all())
            target = next((s for s in sessions if s.id == body.session_id), None)
            if body.operation in ('update', 'delete') and not target:
                fail('TEAM_SESSION_NOT_FOUND', 'The session does not belong to this activity.')
            if body.operation == 'delete':
                if len(sessions) == 1:
                    fail('TEAM_SCHEDULE_REQUIRED', 'A published team activity must retain a session.')
                await validate_host_session_change_for_cluster(
                    self.session, self.activity, children, deleting_session_id=body.session_id
                )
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
            await self.session.flush()
            self.activity.start_date = min(s.start_time for s in sessions)
            self.activity.end_date = max(s.end_time for s in sessions)
            ActivityService.validate_team_settings(self.activity, publishing=True)
            for team in self.teams:
                if team.status == 'GRACE':
                    if self.deadline > team.grace_started_at:
                        team.grace_expires_at = min(team.grace_expires_at, self.deadline)
                    self.session.add(team)
                if team.id in snapshots:
                    await self._event(team, 'ADMIN_SCHEDULE_CORRECTED', snapshots[team.id], reason=body.reason, administrative=True)
            await self.session.flush()
            await self.reconcile()

            # Propagate derived dates, GRACE cutoffs, and team reconciliation to all children
            if children:
                await sync_cluster_dates_in_tx(
                    self.session,
                    self.activity.id,
                    allow_team_boundary_shift=True,
                    now_override=self.now,
                )
                for child in children:
                    if (
                        child.id is not None
                        and child.registration_mode == RegistrationMode.TEAM
                        and child.status in LIVE_CLUSTER_STATUSES
                    ):
                        child_teams = list(
                            (
                                await self.session.exec(
                                    select(ActivityTeam)
                                    .where(ActivityTeam.activity_id == child.id)
                                    .order_by(ActivityTeam.id.asc())
                                    .with_for_update()
                                    .execution_options(populate_existing=True)
                                )
                            ).all()
                        )
                        child_svc = TeamRegistrationService(self.session, self.actor, clock=self.clock)
                        child_svc.activity = child
                        child_svc.now = self.now
                        child_svc.teams = child_teams
                        child_svc.request_id = self.request_id
                        child_snapshots = {
                            c_team.id: await child_svc._snapshot(c_team)
                            for c_team in child_teams
                            if c_team.id is not None
                        }
                        for c_team in child_teams:
                            if c_team.status == 'GRACE' and child_svc.deadline > c_team.grace_started_at:
                                c_team.grace_expires_at = min(c_team.grace_expires_at, child_svc.deadline)
                                self.session.add(c_team)
                            if c_team.id in child_snapshots:
                                await child_svc._event(
                                    c_team,
                                    'ADMIN_SCHEDULE_CORRECTED',
                                    child_snapshots[c_team.id],
                                    reason=body.reason,
                                    administrative=True,
                                )
                        await self.session.flush()
                        await child_svc.reconcile()
                        self.promotions.extend(child_svc.promotions)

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
        reconcile_ids = [self.activity.id]
        if self.activity.parent_activity_id is None:
            reconcile_ids.extend(c.id for c in children if c.id is not None)
        for member_id in reconcile_ids:
            await reconcile_scheduled_actions_for_activity_tx(
                self.session,
                member_id,
                event_kind=f"team_{action}",
                deleted_session_id=deleted_sid,
                now_utc=self.now,
            )
        after = {'status': self.activity.status, 'start_date': self.activity.start_date.isoformat(),
            'end_date': self.activity.end_date.isoformat() if self.activity.end_date else None,
            'boundary_effective_at': self.activity.team_boundary_effective_at.isoformat() if self.activity.team_boundary_effective_at else None}
        await self.activity_event('ADMIN_'+action.upper(), before, after, reason=body.reason)
        return self.activity

    async def after_commit(self, activity_id, redis_client=None):
        await super().after_commit(activity_id, redis_client=redis_client)
        host_id = resolve_host_id(self.activity) if self.activity else activity_id
        if self.activity and self.activity.status == ActivityStatus.CANCELLED:
            cancelled_ids: list[int] = [activity_id]
            if self.activity.parent_activity_id is None:
                child_ids = list(
                    (
                        await self.session.exec(
                            select(Activity.id).where(Activity.parent_activity_id == self.activity.id)
                        )
                    ).all()
                )
                cancelled_ids.extend(int(cid) for cid in child_ids if cid is not None)
            for cid in cancelled_ids:
                cancel_activity_jobs(cid)
            from app.services.activity_cluster_service import clear_cancelled_activity_redis

            await clear_cancelled_activity_redis(redis_client, cancelled_ids)
        else:
            await reschedule_cluster_member_jobs(self.session, host_id)
        await sync_cluster_redis_caches(self.session, redis_client, host_id)
