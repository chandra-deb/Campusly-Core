# Campusly team registration implementation specification

Status: implementation specification; feature not implemented by this document.  
Date: 2026-11-11.  
Source baseline: CAMS `af64fb6` on `feature/campusly-team-registration`; H5 `91bcd34`.

## 1. Scope and agreed rules

Add leader-managed team registration while preserving the current individual registration behavior. The leader selects existing students by name or university student ID; selection immediately creates membership. There are no invitations, acceptance steps, separate roster-lock controls, Redis Streams, or external queues for teams.

Each student may belong to one active team per activity, including confirmed, temporarily incomplete confirmed, and waitlisted teams. Capacity and waitlisting operate on whole teams. Before the existing withdrawal deadline, ordinary members can leave, leaders can remove ordinary members, and leaders can withdraw the whole team. Confirmed teams that fall below minimum size retain their place temporarily during a grace period. Presidents retain administrative intervention authority, with a required reason and durable audit record.

The single deadline is:

```text
L = ensure_timezone_aware(activity.start_date)
    - timedelta(hours=WITHDRAWAL_LOCKDOWN_HOURS)
WITHDRAWAL_LOCKDOWN_HOURS = 1
ordinary membership mutations require now < L
```

At `now >= L`, existing team memberships are locked. Additions, member departures, leader removals, team withdrawals, and ordinary new team creation are disabled. Team APIs and individual APIs use the same deadline calculation; there is no manual lock endpoint, independently configurable team lock time, or second lock policy.

### Explicit implementation choices

The following make the supplied rules executable where they do not specify an exact outcome. They are proposed implementation choices, rather than claims about decisions made earlier:

1. **Incomplete at the boundary:** an incomplete confirmed team is cancelled effective at `L`, before the final roster is established. A complete team is retained. There is no grace-based removal after finalization. This resolves incomplete teams rather than grandfathering undersized rosters.
2. **Final allocation:** capacity released by boundary cancellations is filled once from complete waiting teams in FIFO order, effective at `L`; remaining waiting teams expire. This is part of the boundary transaction, not promotion after locking.
3. **Grace duration:** require a positive deployment setting `TEAM_MEMBERSHIP_GRACE_MINUTES`, persisted as a duration snapshot on each team activity. No numeric duration was supplied in the finalized brief; enablement must provide it explicitly. Existing activity snapshots do not change when the deployment setting changes.
4. **Initial submission:** creation requires the complete initial roster, including the leader, within the configured size limits. Unsaved selection remains client state; there is no server-side draft team holding members or capacity.
5. **Leader departure:** the ordinary leader action is whole-team withdrawal. Leaders cannot remove themselves or leave a leaderless team. Leader transfer is available through administrative correction; a separate student transfer flow is outside this specification.
6. **Incomplete waiting teams:** keep their FIFO sequence and memberships, but do not promote them until complete. FIFO applies among eligible complete teams. They hold no confirmed spot and receive no confirmed-team grace period.
7. **Rejoining:** team mode permits a departed student to be selected again before the deadline if otherwise eligible and free of another active membership. This follows the stated one-*active*-team rule. Individual mode keeps its existing no-re-registration rules. Administrative cancellation is not a new organization block; use the existing block mechanism if future selection must be prevented.
8. **Feature combinations:** the initial release supports one registration mode per activity. Team mode uses FIFO and does not support manual application approval, questionnaires, department/academic-level allocation, or member-invite priority. Reject those combinations explicitly; individual activities retain them. Audience/participant categories and team results/awards are separate future work.

## 2. Existing architecture and consequences

The following are observations from the checked-out source, not descriptions of the proposed team feature.

| Current owner | Observed behavior | Consequence for teams |
| --- | --- | --- |
| [`activities.py`](../../app/api/endpoints/activities.py), `POST /api/activities/{id}/register`; [`RegistrationService.register_atomic`](../../app/services/registration_service.py) | Ordinary registration reads Redis configuration, uses Lua, returns a receipt, and queues persistence. | Team requests must never enter this path. Preserve it for individuals. |
| [`lua_scripts.py`](../../app/core/lua_scripts.py), [`registration_worker.py`](../../app/workers/registration_worker.py), `save_atomic_registration` | Individual allocation and eventual PostgreSQL persistence are separate steps. Persistence locks the activity. | Teams commit synchronously in PostgreSQL and never issue individual allocation receipts. Add mode guards to prevent bypass. |
| `register_application`, `review_application` in [`registration_service.py`](../../app/services/registration_service.py) | Approval-based applications use PostgreSQL and activity-row locking. | Reuse the transaction pattern, not the individual approval state machine. |
| [`ActivityRegistration`](../../app/models/activity_registration.py) | `UNIQUE(activity_id, student_id)` spans historical as well as active rows. Status and cancellation metadata are per student. | Keep this invariant; team participation needs a compatible per-student projection. |
| [`RegistrationWaitlist`](../../app/models/registration_waitlist.py) | Unique student/activity entry; ordinary FIFO uses `joined_at`; priority allocation has separate ordering metadata. | Do not store one individual waitlist entry for every team member. |
| `withdraw_registration`, `leave_waitlist`, `cancel_registration`, `_promote_from_waitlist` | Withdrawals lock the activity; student withdrawal uses the one-hour deadline. Administrative cancellation has no corresponding withdrawal cutoff. Promotion also writes Redis. | Use a dedicated team service; do not call individual promotion or individual cancellation helpers for team membership changes. |
| [`constants.py`](../../app/core/constants.py), [`ActivityService._calculate_withdrawal_deadline`](../../app/services/activity_service.py) | Shared policy constant is one hour. Student action flags derive from `start_date`. | Extract/reuse one pure deadline helper without changing individual semantics. |
| [`scheduler_service.py`](../../app/services/scheduler_service.py), [`scheduler.py`](../../app/core/scheduler.py), [`main.py`](../../app/main.py) | In-memory APScheduler schedules individual waitlist expiration. Startup reconstructs future waitlist jobs; overdue individual expiration is not recovered by that query. | Team recovery must include overdue grace and boundary work. Scheduler timing is not the authority. |
| [`ActivityService._sync_activity_dates`](../../app/services/activity_service.py) | Activity start/end come from session minimum/maximum times and change after session mutations. Publish schedules waitlist expiration. | Team deadlines must be re-evaluated on session create/update/delete, not only activity publish. |
| [`AttendanceService.check_student_registration`](../../app/services/attendance_service.py), [`attendance.py`](../../app/api/dependencies/attendance.py), [`volunteer_service.py`](../../app/services/volunteer_service.py) | Attendance, registered-student search, and roster queries depend on student-level `REGISTERED` rows. | Materialize a registration for every current confirmed team member in the same transaction. Attendance remains individual. |
| [`ActivityPermissionVerifier`](../../app/api/dependencies/activities.py) | Modification authority is owning-organization president or admin; review authority is broader. | Team overrides require modification authority. Being a reviewer or volunteer is insufficient. |
| [`GET /api/students/search`](../../app/api/endpoints/volunteer.py), `VolunteerService.search_students` | Existing name/university-ID lookup returns internal `student_id` and display `university_id`; endpoint currently requires an authenticated user. | Reuse query logic behind an activity-scoped team-candidate endpoint with team eligibility and bounded results. Do not assume the existing endpoint is president-only based on its docstring. |
| [`BlockService`](../../app/services/block_service.py), [`CompetitionProfile`](../../app/models/competition.py) | Organization blocking has a DB assertion; platform profiles are persisted per student. | Check every selected member in PostgreSQL; do not bypass eligibility through leader selection. |

Existing documentation such as the [post-MVP roadmap](../roadmap/POST_MVP_FEATURE_PLANNING.md) contains invitation and explicit team-lock proposals. Those proposals are superseded for this feature by this specification. Existing individual Redis infrastructure remains in use; “no Redis Streams” applies to the new team workflow.

The individual promotion helper currently relies on waiting status and the separate expiry job; it has no explicit deadline guard in its implementation. Do not copy that scheduling dependency into team promotion or change it incidentally in this feature.

## 3. Data model

Use additive Alembic migrations. All timestamps below are timezone-aware PostgreSQL `TIMESTAMPTZ` in UTC. Existing rows default to individual mode; existing registration and waitlist enums are unchanged.

### Activity settings

Add to `activities`, create/update schemas, summaries, and detail responses:

| Field | Definition |
| --- | --- |
| `registration_mode` | `INDIVIDUAL` or `TEAM`, non-null, database/server default `INDIVIDUAL` |
| `team_size_min`, `team_size_max` | Required positive integers for team mode; `min <= max`; leader counts toward size |
| `max_teams` | Positive integer or null for unlimited; confirmed team capacity |
| `max_waitlisted_teams` | Positive integer or null for unlimited when `has_waitlist=true` |
| `team_grace_seconds` | Positive snapshot of the configured grace duration, required for team mode |
| `team_boundary_resolved_at` | Nullable execution timestamp, recording completion of boundary reconciliation |
| `team_boundary_effective_at` | Nullable logical cutoff used by that reconciliation; equal to `L` |

Keep `max_participants` and `waitlist_max` exclusively in their existing individual units. For team activities they must be null; use the new team limits. Reuse `has_waitlist` as the enablement flag. Add database checks for valid mode/settings combinations and positive bounds. Individual rows have null team-specific settings and boundary markers.

Validate mode and all team size/capacity/grace settings while DRAFT; freeze them on publication for this release. Changing registration mode after publication is prohibited even if lists appear empty: individual receipts or worker events may still be in flight. Published team activities require a known first session and `registration_open < registration_close <= L`; both registration times are required for team mode.

### `activity_teams`

Fields: `id`, `activity_id`, `name` (trimmed, 1–100 characters), `leader_student_id`, `status`, `created_at`, `confirmed_at`, `waitlist_sequence`, `waitlisted_at`, `grace_started_at`, `grace_expires_at`, `ended_at`, `end_reason`, `minimum_size_waiver_event_id` (nullable audit reference), `version` (positive integer, starts at 1).

Statuses:

| Status | Active membership? | Consumes confirmed capacity? |
| --- | --- | --- |
| `CONFIRMED` | Yes | One team |
| `GRACE` | Yes | One team |
| `WAITLISTED` | Yes, even if incomplete | No |
| `WITHDRAWN` | No | No |
| `CANCELLED` | No | No |
| `EXPIRED` | No | No |

An undersized waiting team is represented by `WAITLISTED` plus derived member count. Team size is calculated from active memberships, not a separately authoritative counter. Preserve queue sequence after promotion for history; current queue position counts only `WAITLISTED` teams ordered by sequence. Include completeness separately in responses.

Assign `waitlist_sequence` using a PostgreSQL sequence on entry to the queue while holding the activity lock. Uniqueness is `(activity_id, waitlist_sequence)` when non-null; sequence gaps are harmless and not user-visible positions. A newly submitted team joins behind all existing waiting teams eligible for promotion. Team names need not be unique; team IDs are identity.

Indexes: `(activity_id, status)`, `(activity_id, status, waitlist_sequence)`, and a partial due-grace index on `grace_expires_at WHERE status='GRACE'`. Add `UNIQUE(id, activity_id)` for composite references.

### `activity_team_memberships`

Fields: `id`, `activity_id`, `team_id`, `student_id`, `joined_at`, `left_at`, `departure_kind`, `added_by_user_id`, `removed_by_user_id`. Departure kinds include self-withdrawal, leader removal, team withdrawal, administrative removal, grace cancellation, and waitlist expiration. Memberships are historical records: end a row rather than deleting it; rejoining creates a new row.

Required database constraints:

```sql
CREATE UNIQUE INDEX uq_active_team_student
  ON activity_team_memberships (activity_id, student_id)
  WHERE left_at IS NULL;

ALTER TABLE activity_team_memberships
  ADD CONSTRAINT fk_membership_team_activity
  FOREIGN KEY (team_id, activity_id)
  REFERENCES activity_teams (id, activity_id);
```

Also require student and actor foreign keys, `left_at IS NULL OR left_at >= joined_at`, and non-null team/activity/student keys. Use restrictive team/student deletion for active membership history and explicit lifecycle handling; do not let an account cascade silently remove a leader or bypass the grace transition. Actor deletion may null the actor reference while preserving the recorded identity snapshot in audit events.

Cross-row invariants are enforced under the activity lock, with a deferred constraint trigger as the database backstop: every active team has exactly one active membership for `leader_student_id`, never exceeds `team_size_max`, and terminal teams have no active memberships. The trigger should validate final transaction state, allowing atomic creation/withdrawal. Minimum size depends on team status: `CONFIRMED` normally meets minimum; `GRACE` and `WAITLISTED` may be below it. Administrative minimum-size exceptions must have an audit reference as described below.

### Student registration compatibility projection

Add nullable `team_id` to `activity_registrations`, with a composite FK `(team_id, activity_id)` to the owning team. Keep `uq_activity_student` unchanged. `team_id=NULL` identifies an individual-mode record; individual code does not repurpose team-linked records.

For a confirmed or grace team, each current member has exactly one `ActivityRegistration(status=REGISTERED, team_id=...)`. Waiting team members have no `REGISTERED` projection. On promotion create/reactivate every member projection atomically. On departure set the former projection to `WITHDRAWN` for self/whole-team voluntary departure, or `CANCELLED` for leader removal, administrator action, grace cancellation, or expiry; record cause in team audit history. Never physically delete registration, attendance, stamp, or result history.

Rejoining in team mode may reuse that student's existing *terminal team-linked* registration row, retaining its primary key, updating `team_id`, setting `registered_at` to the new confirmation time, and clearing stale terminal metadata. Membership/audit rows preserve previous episodes. If a departed student joins a waiting team, keep the existing projection terminal until promotion; team status reads must prioritize current membership over that historical registration. An existing individual-mode row or unexpected active projection is a conflict requiring reconciliation, not silent conversion.

The team service owns projections. Add a consistency check for `REGISTERED` projections versus active confirmed/grace membership, including stale projections, missing projections, and wrong team IDs. This projection avoids rewriting every attendance query, but does not make student-row counts the team capacity authority.

### Audit and retry records

Add append-only `team_registration_events`: team/activity IDs, event ID/type, monotonic `event_sequence`, actor user ID and identity snapshot, affected student IDs, before/after state (membership IDs and size included), reason, `effective_at`, `recorded_at`, request ID, and `is_administrative_override`. System events identify their system origin. Administrative changes require a nonempty reason. Event writes commit with the state change; event insertion failure rolls back the intervention. Restrict application permissions against event updates/deletes and prevent audit loss through deletion cascades.

Add `team_registration_requests` for mutation idempotency: actor, activity, idempotency key, canonical request hash (method/path/body), committed response, and creation time; unique `(actor_user_id, activity_id, idempotency_key)`. Save the receipt in the same transaction as the mutation. Same key and same hash replays the committed result; different hash returns 409. After a replay, clients fetch the latest team version because the saved response may be historical. Retain receipts at least through activity completion and the supported client retry window.

## 4. Transaction and authorization contract

Implement `TeamRegistrationService` and a small shared pure withdrawal-deadline helper. Service helpers flush but never commit. One command boundary owns commit/rollback; serialize its typed response before committing, so response validation cannot fail after a successful write.

Every team write follows this order:

1. Authenticate and verify action authority. Students act as themselves; never accept an actor or leader identity supplied by the client. Check president/admin authority with `verify_modification_permission`, not review permission.
2. Lock the activity using `SELECT ... FOR UPDATE` and refresh previously loaded ORM state (`populate_existing=True`). Validate mode and recheck activity state. All writers, jobs, session date edits, and team administrative corrections use this same serialization point.
3. Read the current UTC decision time **after acquiring the lock**. Use PostgreSQL `clock_timestamp()` or equivalent actual clock, not transaction-start `now()` for a request that may have waited across `L`.
4. Replay a completed idempotency receipt when present. Otherwise reconcile due transitions under the lock before evaluating the requested mutation. Reconciliation is committed even if the subsequent ordinary action is rejected for being locked or for a stale version: return a domain outcome from the transaction, commit housekeeping, then translate that outcome to the API error. Do not raise an exception that rolls back boundary reconciliation.
5. Lock affected teams by ascending ID and load memberships; require `expected_version` for existing-team changes. Resolve all client student IDs to internal `students.id`, validate membership authority, member count, eligibility, and uniqueness inside the transaction. On candidate additions check existing student/account eligibility, `BlockService.assert_not_blocked_db`, and any required `CompetitionProfile` for every added student, including the leader at creation. Existing membership is not retroactively revoked merely because an organization block was later created.
6. Apply the entire command, projection changes, capacity reconciliation, audit events, version increments, and receipt. Use a savepoint for the requested command after due housekeeping, so a domain rejection or translated integrity conflict rolls back command writes while preserving valid housekeeping. Commit once. Infrastructure failures roll back the entire transaction and leave reconciliation available for retry. Increment versions for system transitions as well as user changes; return a version conflict if housekeeping invalidates the caller's expected version.
7. Schedule/rebuild jobs and invalidate optional caches after commit. Notifications run after commit, using existing background notification conventions. Failed scheduling/notification cannot change registration success; the database sweep recovers transitions.

Audited cancellation is the recovery exception to step 4. Cancelling the entire
activity skips allocation and ends its teams directly. For `cancel_team`, attempt
reconciliation in a savepoint; on `TEAM_PROJECTION_CONFLICT`, roll back that attempt
and its pending promotion notifications, refresh locked state, and evaluate the
authorized cancellation with the usual version check. Retry reconciliation after
the cancellation. If another broken waiting roster still prevents allocation, its
failed attempt rolls back while the audited cancellation and receipt can commit,
provided the remaining registered projections are consistent. Log the unresolved
allocation and keep ordinary reads/commands failing closed until it is repaired.
Other failures retain their normal rollback behavior.

Use the activity lock as the capacity serialization point, including waitlist limit checks. Membership unique-index conflicts return a stable 409 with conflicting selected student IDs visible to that caller; no partial team is created. Catch and translate integrity violations within the command transaction/savepoint rather than relying on the current generic DB exception handler, which maps database errors to 400.

For deadlock/serialization failures, retry the full transaction a bounded number of times using the same idempotency key; re-read time and state each attempt. Lock timeout returns a retriable failure without partial writes. Concurrency tests must use independent PostgreSQL connections, not a shared test savepoint connection.

## 5. State transitions, capacity, and FIFO

| Trigger before `L` | Result |
| --- | --- |
| Leader creates valid roster during `[registration_open, registration_close)` | Reconcile existing waiting teams first; confirm if a team slot remains, otherwise waitlist if enabled and queue has room, otherwise reject atomically. Leader is included once. |
| Leader adds member | Validate eligibility/one active membership/max size; add immediately. New team creation follows the registration window; repairs/additions to an already active team are allowed until `L`, including after registration close. |
| Ordinary member leaves / leader removes ordinary member | End membership and update projection. A confirmed team dropping below minimum enters `GRACE`; a waiting team remains waiting and becomes ineligible for promotion until complete. |
| Grace team returns to minimum | `GRACE -> CONFIRMED`, clear active grace fields and invalidate the old timer via version/deadline checks. No capacity or queue change. |
| More members leave during grace | Keep the original grace start/deadline; do not extend the running episode. |
| Grace expires while still incomplete | `GRACE -> CANCELLED`, release all remaining active memberships, end projections, audit, and fill freed team slots from eligible waiting teams. |
| Leader withdraws team | `CONFIRMED/GRACE/WAITLISTED -> WITHDRAWN`; release all memberships and any confirmed slot. Promote if before `L`. |
| President/admin intervenes | Explicit atomic command with reason; preserve capacity/uniqueness, update projections and audit. See section 8 for after-lock behavior. |

Count `CONFIRMED + GRACE` teams against `max_teams`; member departures within a team never free a team slot. Waiting teams count as one each against `max_waitlisted_teams`, including temporarily incomplete waiting teams. An invalid/full submission must not reserve selected students.

Promotion takes the earliest eligible `WAITLISTED` team by `waitlist_sequence` and confirms its entire roster. Fill all available team slots within the transaction; never allocate members independently. Incomplete waiting teams are skipped without losing sequence; once repaired, they are considered for the next available slot, without displacing a confirmed team. Report both queue position and `promotion_eligible` so the UI does not imply that an incomplete first entry will be promoted next.

Admission checks apply when members are selected. Promotion does not retroactively apply newly created blocks to existing memberships. Detect unexpected deleted/inactive identities or projection conflicts and stop that candidate with an audit/operational error instead of partially promoting it; continue only under a defined repair outcome. A systemic consistency failure aborts the allocation transaction and alerts operators.

No student-generated promotion occurs at or after `L`. The only allocation effective at `L` is the single boundary procedure below. Administrative additions after `L` are explicit overrides rather than automatic queue promotion.

## 6. Grace expiry and the withdrawal boundary

On the first confirmed-to-incomplete transition at `t < L`:

```text
grace_started_at = t
grace_expires_at = min(t + activity.team_grace_seconds, L)
```

Each grace episode has its own version and deadline. A subsequent completed roster may start a new grace episode if it later becomes incomplete; repeated removals during the same episode cannot reset the clock. A stale job must match the stored episode/deadline and re-read the live roster before acting.

### Reconcile before the boundary

At `now < L`, cancel every incomplete `GRACE` team whose `grace_expires_at <= now`, in deterministic `(grace_expires_at, team_id)` order; clear obsolete grace data on any complete team; promote eligible waiting teams into freed capacity. An addition arriving at the exact grace deadline cannot rescue a team that has already expired logically, even if the timer has not run.

### Resolve the boundary atomically

At the first reconciliation with `now >= L`, while holding the activity lock:

1. If `team_boundary_resolved_at` is set, do no boundary work. Ordinary actions still use the shared deadline helper; the marker records processing, not a separate lock policy.
2. Settle earlier overdue grace episodes in logical deadline order. All incomplete confirmed/grace teams are cancelled with effective time no later than `L`; a complete team with stale grace metadata is retained and normalized to `CONFIRMED`.
3. Fill available slots once from complete waiting teams by FIFO, effective at `L`, including those freed by incomplete-team cancellation. These promoted teams must meet minimum without a new grace period.
4. Expire every remaining waiting team, end its active memberships, and record the outcome effective at `L`.
5. Clear pending grace fields on final confirmed teams. Write `team_boundary_effective_at=L` and `team_boundary_resolved_at=actual execution time`, events, versions, and student projections in this same commit.

This ordering establishes the final roster. It is incorrect to mark an incomplete team final and then let an earlier grace timer cancel it afterward. A stale timer after this procedure must be a no-op, even if its original requested run time is now in the past. Cancel scheduled timers after commit as cleanup, but correctness must not depend on their cancellation.

Example: activity begins at 18:00, so `L=17:00`. A team drops below minimum at 16:50 with a configured 30-minute grace duration. Its effective grace deadline is 17:00, not 17:20. A repair at 16:59 can retain the place. If still incomplete at 17:00, cancellation and final FIFO backfill occur at the boundary. Nothing may later revoke a retained team at 17:20 because of the old timer.

### Delayed execution and reads

Logical expiry must not depend on an exact scheduler wakeup. Team detail, team status, candidate eligibility where affected, participant lists, and attendance authorization for a team activity must ensure due reconciliation has committed before returning/using the projection. Route through one `ensure_team_registration_current(activity_id)` service with the same activity lock and transaction ownership; do not commit inside a pre-existing unrelated command transaction. Then issue the consuming read from a fresh READ COMMITTED statement. Individual activities skip this hook.

When the server is offline through a deadline, persisted membership history is sufficient because every membership writer reconciles first: a late request cannot backdate a repair. Recovery applies the missed outcomes with `effective_at` equal to the logical deadline and `recorded_at` equal to actual execution. The overdue preflight prevents stale registrations from granting attendance while boundary handling is delayed. An operational failure returns a retriable error rather than authorizing from a known stale projection.

## 7. Scheduling and session-date changes

Extend the existing APScheduler deployment, with team jobs separate from individual waitlist jobs:

- `team_grace_{team_id}`: current episode expiry; receives the expected deadline/version and rechecks state under the activity lock.
- `team_boundary_{activity_id}`: the same `start_date - WITHDRAWAL_LOCKDOWN_HOURS` cutoff; no job is required to disable student controls.
- A periodic team reconciliation sweep, proposed every 30 seconds, queries overdue grace rows and unresolved team boundaries. Process bounded batches, one activity transaction at a time. Multiple API workers may all schedule jobs; activity locking and transition predicates make duplicates safe.

On startup, reconstruct future **and overdue** team jobs, including published/active activities whose deadline passed while offline. Do not copy the current future-only individual waitlist query. Recover unfinished boundaries even if the activity has since completed; an explicitly cancelled activity follows the cancellation cleanup below. Log failures, retry with bounded backoff, and let the periodic sweep retry failed work. Team jobs use their own sessions from `async_session_maker`.

At publish, validate and snapshot team settings, schedule the team boundary, and skip individual waitlist/priority jobs for a team activity. Team registration commits do not wait for Redis cache writes. A Redis outage elsewhere may still affect existing authentication/startup behavior; this design does not claim to remove that application-wide dependency.

For session creation/update/deletion that changes the earliest activity start:

1. Lock the parent activity before changing the session. Reconcile against the existing deadline first.
2. If the team boundary is already effective/resolved, reject ordinary schedule changes that would move the cutoff; any such correction requires a reasoned administrative workflow and must not automatically reopen membership or resurrect cancelled/expired teams.
3. Before the old boundary, compute the new earliest session time. Reject removal of the last session from a published team activity and invalid registration-window ordering. Reject ordinary schedule edits moving `L` into the past; use an explicit administrative correction to apply immediate boundary resolution when necessary.
4. For open grace episodes, update `grace_expires_at = min(existing grace_expires_at, new L)`; moving the activity later never lengthens an already granted grace episode. Save the changed schedule, deadline changes, and any immediately due resolution together; reschedule jobs only after commit.
5. Every job recomputes/checks the current deadline under lock, so an obsolete earlier boundary job cannot freeze a postponed activity.

Cancelling the activity ends all active teams/memberships and corresponding projections with cancellation reasons, records audit events, and cancels team jobs after commit. Activity deletion must respect retained audit/attendance history; do not add broad cascading deletes for convenience. Individual session edit and cancellation behavior remains as currently implemented.

## 8. API contract and administration

All routes below have the existing `/api` prefix. Introduce typed team schemas and a dedicated router; activity-scoped routes avoid cross-activity team-ID mistakes. Every mutation accepts `Idempotency-Key`; existing-team commands include `expected_version` in the JSON body.

| Method/path | Authority and behavior |
| --- | --- |
| `GET /activities/{id}/team-candidates?q=...&limit=20` | Authenticated student eligible to create, current leader, or owning president/admin. Minimum 2 characters, maximum 50 results, deterministic ordering. Return internal student ID, name, display university ID, department, `selectable`, and a non-sensitive unavailability code. Reuse search logic, escape SQL LIKE wildcards for literal searching, and apply shared per-account candidate-search budgets across activities/workers (default 30 per minute and 300 per hour). Availability codes are limited to `MEMBER_INELIGIBLE` and `STUDENT_ALREADY_IN_TEAM`; operational diagnoses remain private. No emails/contact details or another team's roster disclosure. |
| `POST /activities/{id}/teams` | Student becomes leader. Body: `name`, `member_student_ids` including the caller exactly once. Return 201 with confirmed/waitlisted team; no asynchronous pending receipt. Validate all members atomically. |
| `GET /activities/{id}/teams/me` | Caller’s current team plus permissions, or `team:null`. Include latest ended membership/team outcome separately when relevant; no misleading “not registered” after expiry. |
| `GET /activities/{id}/teams/{team_id}` | Current member or owning president/admin; historical member may read their ended outcome without seeing later roster replacements. |
| `POST /activities/{id}/teams/{team_id}/members` | Current leader; body: `student_ids`, `expected_version`. Batch is all-or-nothing. |
| `POST /activities/{id}/teams/{team_id}/leave` | Ordinary member self-withdrawal; body: `expected_version`. Leader receives `LEADER_MUST_WITHDRAW_TEAM`. |
| `POST /activities/{id}/teams/{team_id}/members/{student_id}/remove` | Current leader removes an ordinary member; body: `expected_version`. |
| `POST /activities/{id}/teams/{team_id}/withdraw` | Current leader withdraws whole confirmed/grace/waiting team; body: `expected_version`. |
| `GET /activities/{id}/teams?status=...&cursor=...&limit=...` | Owning president/admin, bounded pagination; include roster, completeness, grace, and queue state. |
| `POST /activities/{id}/teams/{team_id}/admin-actions` | Owning president/admin only; discriminated action body, `expected_version`, mandatory `reason`; actions: remove member, add member, replace leader, cancel team, confirm a complete waiting team before `L`, or explicitly reinstate a terminal team with a supplied complete roster. |
| `GET /activities/{id}/teams/{team_id}/events` | Owning president/admin; bounded team audit history, ordered by integer `event_sequence` cursor. |
| `GET /activities/{id}/team-events` | Owning president/admin; bounded activity-wide audit history including records without a team. |
| `POST /activities/{id}/cancel` | Owning president/admin; required reason, idempotent audited activity cancellation. |
| `POST /activities/{id}/correct-team-schedule` | Owning president/admin; required reason and operation-specific validated create/update/delete body; audited schedule correction without reopening finalized membership. |

Administrators bypass the time restriction through `admin-actions`, not through a client-supplied flag on ordinary routes. Always resolve a due boundary before applying an override. Preserve one active team per student, leader presence, maximum size, and confirmed capacity; there is no silent overbooking. After `L`, removing a member below minimum requires an explicit `retain_confirmed_under_minimum=true` waiver with the reason/event reference, or cancellation of the team in that same action. Persist the waiver audit reference on the team; no grace timer starts after locking. Before `L`, normal grace applies unless the administrator sets `cancel_if_under_minimum=true`, which cancels an undersized team immediately. `retain_confirmed_under_minimum=true` is rejected before `L`; cancellation and retention flags are mutually exclusive.

Leader replacement requires an active member or an eligible simultaneously added member, and is atomic with any old-leader removal. An after-lock administrative cancellation does not automatically promote from the expired queue. Reinstatement is an explicit administrative override for a published/active activity: require `member_student_ids` and `leader_student_id`, a complete eligible roster, free confirmed capacity, and no conflicting active memberships. Create fresh membership episodes, reuse terminal team-linked projections where appropriate, clear terminal/grace/waiver fields, and record the original and restored rosters in audit. Leave the existing boundary marker unchanged; after `L`, no grace period or queue promotion is reopened. Before `L`, the reinstated team follows normal grace rules on subsequent departures. A failed/no-op command must not pretend it succeeded.

Successful team responses include `team_id`, `activity_id`, name, status, version, leader, active members, `member_count`, min/max size, queue position, `promotion_eligible`, grace start/expiry, `withdrawal_deadline`, `membership_locked`, `server_time`, any administrative minimum-size waiver, and per-caller actions (`can_add_members`, `can_leave`, `can_remove_members`, `can_withdraw_team`, `can_administer`). Action flags and mutations use identical service policy. Redact audit reasons from ordinary/public views when they contain private administrative information.

Audit pagination uses monotonic `event_sequence` values, preserving insertion order even when recorded timestamps match. Activity-wide audit reads also include boundary finalization, cancellation and schedule corrections.

Use the existing `{error, message, details}` error envelope with stable `details.code`. Use 400 for business validation, 403 for authority, 404 for inaccessible/missing activity/team, 409 for membership/version/capacity/idempotency conflicts, normal FastAPI 422 for malformed bodies, and 429 with `Retry-After` for candidate-search limits. Codes include `TEAM_MODE_REQUIRED`, `TEAM_REGISTRATION_REQUIRED`, `MEMBERSHIP_LOCKED`, `STUDENT_ALREADY_IN_TEAM`, `TEAM_SIZE_INVALID`, `MEMBER_INELIGIBLE`, `TEAM_CAPACITY_FULL`, `TEAM_WAITLIST_FULL`, `TEAM_VERSION_CONFLICT`, `TEAM_NOT_ACTIVE`, and `IDEMPOTENCY_KEY_REUSED`. Never expose raw constraint/SQL errors. Validate every success/error branch against its declared response schema.

## 9. Integrating existing backend and H5 reads

### Backend compatibility boundaries

- All existing individual admission routes and service entry points (`register_atomic`, legacy `register_for_activity`, application/questionnaire/review paths) reject team activities with `TEAM_REGISTRATION_REQUIRED`. Add mode to the individual config cache, reject before Lua allocation, and defensively check mode in worker persistence before inserting. Existing cached individual configs missing the field mean `INDIVIDUAL`; new team activities must always publish mode-aware config before exposure. Mode is immutable after publish.
- Existing individual withdrawal, waitlist-leave, and per-student administrative cancellation routes reject team activities with a link/code directing callers to the corresponding team command. They must never call individual Redis counters or individual promotion for a team activity. For team members, UI controls use the new team commands.
- Warm/detail-cache paths may still cache activity metadata. They must not build authoritative team capacity from individual Redis `count`/`participants`/`ticket_seq` keys. Team status, queue, and capacity come from PostgreSQL. Invalidate metadata after commit; expose team occupancy dynamically rather than caching it indefinitely.
- Add an early team-mode branch to `ActivityService.get_student_registration_status` and the student-detail/status receipt wrapper. For team mode consult current membership/team before historical individual projections, bypass Redis receipt precedence, and disable all legacy individual mutation flags. Keep the existing individual branch unchanged. Return team context additively through `team_registration` and preserve `REGISTERED` for confirmed/grace members and `WAITLISTED` for waiting members where the existing schema supports those states.
- Add explicit `confirmed_team_count`, `waitlisted_team_count`, `registered_member_count`, `max_teams`, `max_waitlisted_teams`, and `capacity_unit=TEAM` to team summaries/detail. Existing `current_participants` and per-student lists continue to mean people; never compare them to `max_teams` or relabel people as teams.
- Extend `/me/registrations` with a separate additive `team_registrations` collection, including waiting teams, because waiting team members have no individual waitlist rows. Define frontend merging/deduplication by `(activity_id, student_id)`; confirmed member projections remain in existing per-person history. Preserve individual output shape/defaults.
- President registration views add a team grouping/management path. Attendance, volunteer registered-student search, student progress, participation history, blocks sourced from registered participants, and participant exports continue using projections; audit their due-reconciliation hooks and counts. Public participant lists remain per-person with existing privacy rules; expose team totals/context separately without raw university IDs or private roster/audit data.
- Stamps, attendance, and competition results remain per student. This feature does not create team certificates, shared attendance, role composition, or team-scored leaderboards.

### H5 integration map

The checked-out frontend is `/home/chandra/Projects/cams-h5`. Relevant existing files:

| File relative to H5 root | Required work |
| --- | --- |
| `src/app/data/models/activity.models.ts` | Parse/default `registration_mode=INDIVIDUAL`; add team config, capacities, status, and action models without changing individual mappers. |
| `src/app/core/constants/api.constants.ts` | Add team route builders. |
| `src/app/data/api/activities.api.ts` and a new `teams.api.ts` | Keep current individual calls; implement typed synchronous team calls, idempotency keys, and conflict handling. |
| `src/app/data/repositories/student-activities.repository.ts` | Merge team waiting/current status and deduplicate confirmed projections. |
| `src/modules/student/pages/activity-detail.vue` | Branch by mode before rendering current individual CTAs; show team create/member selection, current roster, leader/member actions, queue status, grace countdown, and lock deadline. |
| `src/modules/student/pages/activity-participants.vue` | Preserve public per-person visibility; show accurate team capacity separately. |
| `src/modules/shared/pages/activity-registrations.vue`, `src/modules/president/pages/president-registrations.vue` | Team grouping, incomplete-team state, administrative reason entry, and audited intervention results. |
| President activity create/edit forms and summaries | Configure mode/size/team caps while draft; show explicit teams versus members units and published-setting restrictions. |

Search is debounced and selected students are keyed by internal `student_id`; display name plus `university_id` for disambiguation. Selection is immediate on submit, without invitation/acceptance copy. Warn clearly that the selected students are being registered as members. Search availability is advisory; the server can reject stale selection atomically. Refresh roster/status after a version or membership conflict.

Show an incomplete confirmed team as “Confirmed spot held until [effective grace deadline]”; show at-lock cancellation accurately, never promise grace beyond `L`. Countdown uses `server_time` for display correction; server action flags remain authoritative. On app resume or deadline crossing, fetch current status. Generate one idempotency key per deliberate action and reuse it for retries; a different action/new edit receives a new key. Client clocks never authorize a mutation.

Frontend changes belong to the separate H5 repository and should be delivered as a coordinated change; this specification and its documentation links live in the backend repository.

## 10. Acceptance tests

Use the existing PostgreSQL/FakeRedis/HTTP fixtures in [`tests/conftest.py`](../../tests/conftest.py), adding a dedicated team test directory. Use a controllable clock for deterministic boundary tests. Real concurrency tests require committed seed data in a disposable database and distinct transactions/connections; SQLite and a shared outer transaction do not validate row locks or partial indexes.

| Area | Required evidence |
| --- | --- |
| Creation | Leader counted once; exact min/max accepted; duplicate/unknown student IDs rejected; invalid roster writes nothing; no invitations or acceptance records. |
| Eligibility/search | Name and university ID work; only internal IDs accepted in mutations; every member checked for activity/org/platform eligibility; selected unavailable students fail atomically; responses omit private data. |
| Concurrency | Two leaders select the same student: exactly one commits. Two teams claim the last slot: one confirms, other waits/rejects. Queue limit, add/remove, simultaneous promotion, and duplicate requests remain consistent under separate PostgreSQL transactions. |
| FIFO/capacity | Team size does not affect slot usage; grace keeps one slot; eligible FIFO with equal timestamps remains deterministic; incomplete waiting team skipped as specified; repaired team regains eligibility without displacing confirmations; all free slots filled. |
| Grace | Below minimum starts one capped episode; further removals do not reset it; repair clears it; duplicate/stale timer is harmless; exact expiry cannot be repaired by a late request; cancellation updates every remaining projection. |
| Lock boundary | `L-1µs` permits valid action; `L` and `L+1µs` forbid ordinary action; a request waiting on a lock past `L` is rejected. Boundary cancels incomplete teams, retains complete teams, performs final FIFO fill, expires remaining queue, and writes marker/events/projections atomically. |
| No later revocation | The 16:50/17:00/17:20 example retains a repaired team's place; old timers after boundary cannot cancel it. Test duplicate boundary jobs and timer/boundary races. |
| Recovery | Restart after missed grace and after missed boundary; multi-worker duplicate jobs; scheduler down while student/attendance/public-list reads arrive; failed transaction before marker commit; sweep catches all overdue work. Effective versus recorded timestamps remain correct. |
| Date edits | Earlier/later earliest session; deletion of earliest/last session; old timers after postponement; no grace extension; deadline moved into past only through audited correction; no automatic reopening after resolution. |
| Administration | Owning president/admin can intervene after lock with reason; reviewer, volunteer, other-organization president, and forged actor cannot. Below-minimum after-lock retention requires explicit audited waiver; no overcapacity, leaderless team, automatic after-lock promotion, or missing audit. |
| Projections/history | Every current confirmed/grace member has one registered projection; waiting/ended members cannot attend; departure, promotion, reuse/rejoin, blocks-source queries, progress, and exports agree; history is retained. |
| HTTP/retries | Every response branch validates before commit; same key replays; key/body mismatch conflicts; stale version returns current version/refetch guidance; failed attempts leave no partial receipt; notifications never precede commit. |
| Individual regression | Existing register/receipt/worker, approval/questionnaire, priority finalization, member-invite, withdrawal/no-re-registration, waitlist-leave, cancellation, promotion SMS, attendance, and capacity/status tests retain their current behavior for default/explicit individual mode. Team activity cannot be entered through any individual path, including direct service or delayed worker calls. |
| H5 | Leader/member/president views; zero/full/unlimited team capacities; incomplete waiting versus confirmed grace; midnight/timezone countdown; stale search, network retry, lock crossing, old cached activity payload defaults, and individual flows. |

## 11. Delivery sequence and release conditions

1. Land additive settings/models/migrations and the shared deadline helper. Verify migration against the current Alembic head and representative existing individual rows. No individual status enum migration or registration-history rewrite is needed.
2. Implement team transactions, projections, authorization, audit, idempotency, and deterministic reconciliation. Add PostgreSQL concurrency/boundary tests before exposing team admission.
3. Add scheduler recovery/sweep, session-date/cancellation hooks, consuming-read reconciliation, mode guards for all individual paths/worker, typed APIs, and additive status/count/read models.
4. Implement H5 mode-specific UX and administrative actions, then run the targeted backend suite, individual regression suite, frontend type/build checks, and manual acceptance scenarios.
5. Deploy the additive schema and mode-aware backend/worker to every instance before enabling creation/publication of team activities. Keep a server-side feature flag off until frontend support, grace duration configuration, read hooks, and recovery tests are present. Old clients may read activities but their individual mutation calls must fail cleanly for team mode.
6. Enable on a small set of activities; monitor active-membership/projection mismatches, capacity violations, due-grace/boundary lag, job retries, integrity conflicts, lock wait times, audit failures, and notification failures. Every finalization event records affected team/member counts.

Rollback disables new team creation/publication while preserving team membership, withdrawals before deadline, administration, and reconciliation for activities already using teams. Do not roll back to binaries that treat team activities as individual or drop team tables while history references them. Notification retry guarantees are unchanged from the existing background notifier; registration correctness does not depend on delivery.

Release requires all invariants above, an explicit grace-duration value, verification of the proposed boundary/waitlist/rejoin implementation choices in section 1, and a passing individual regression suite. This specification does not authorize production data changes or implement the feature itself.
