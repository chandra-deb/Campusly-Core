# Team registration: deferred performance and review follow-ups

Status: accepted for now. Found during review of the implementation against
[`TEAM_REGISTRATION_IMPLEMENTATION_SPEC.md`](TEAM_REGISTRATION_IMPLEMENTATION_SPEC.md).
Date: 2026-11-11; section 8 added after the pre-merge review.

## Why this is deferred

The current user base is small (well under 100 teams per activity, and few
simultaneous scans). Sections 1–7 affect latency and lock contention as team
counts and concurrent traffic grow, rather than correctness. Section 8 records
smaller correctness, robustness, deployment, and test-coverage items from the
release review that are intentionally deferred; none blocks the initial
rollout, but they should be picked up before a large event. The numbers below
are estimates from reading the code; none were measured.

## Revisit when any of these is true

- A team activity has more than roughly 50 teams.
- Many students scan a QR for the same team activity within a few seconds.
- Activity list or detail endpoints for team activities get noticeably slow.
- Boundary resolution or the periodic sweep takes more than a few seconds.
- Before enabling `TEAM_REGISTRATION_ENABLED` for a large event.

## 1. Every read reconciles under an exclusive lock

`TeamRegistrationService.current()` (`app/services/team_registration_service.py`)
is the "consuming read" hook. On every call it:

1. takes `SELECT ... FOR UPDATE` on the activity row and on **every** team row;
2. runs `reconcile()`, which calls `_members()` once per team;
3. runs `consistency()`, which calls `_members()` once per team again and loads
   every `REGISTERED` registration of the activity;
4. commits;
5. runs `after_commit()`, which opens a new DB session and re-adds scheduler jobs
   (`schedule_team_activity`).

Callers include: attendance scans (twice per scan: the
`get_activity_for_registered_student` dependency and
`AttendanceService.check_student_registration`), `GET /teams/me`, activity detail
and list (once per team activity in the list), registered-student search, block
previews and participation history.

Effect: reads of one team activity serialize behind one row lock, and each does
O(teams) queries.

Suggested fix: add a cheap unlocked pre-check before locking. Skip reconciliation
when `team_boundary_resolved_at` is set and no team is in `GRACE` with
`grace_expires_at <= now`. Only then take the lock and reconcile. Skip
`consistency()` and `after_commit()` when nothing changed. This still meets the
spec requirement that due work is committed before a read is served.

## 2. `student_teams()` reconciles every historical activity

`TeamRegistrationService.student_teams()` runs `current()` for every activity the
student ever joined, then builds a full response for each. `StudentService`
(`app/services/student_service.py`, two call sites) calls it and discards the
result, only for the reconciliation side effect.

Suggested fix: call a reconcile-only helper, and only for activities where
reconciliation can still be due (boundary not resolved, or an overdue grace
team). Build responses only where the caller uses them
(`RegistrationService.get_student_registrations`).

## 3. Row-level deferred invariant trigger

`check_team_invariants()` (`app/models/team_constraints.py`, mirrored in the
migration) is `FOR EACH ROW` and deferred, and each execution scans all teams of
the activity. A transaction that touches N membership rows therefore does about
N full scans of that activity's teams (for example boundary resolution).

It is also attached to `activities`, so it fires and takes `FOR UPDATE` on every
write to any activity, including individual-mode activities.

Suggested fixes (measure first):

- Add a `WHEN` clause so the `activities` trigger only fires for team-mode rows.
- Reduce repeated work per transaction, for example by checking only the teams
  touched by the changed row.

## 4. N+1 queries in team reads

- `candidates()` calls `_selection()` per result row (about 6 queries each, up to
  50 rows per request).
- `response()` queries each member separately; `listing()` repeats that per team.
- `_members()` is called per team in `reconcile()` and `consistency()`.

Suggested fix: load memberships, students and users for the whole activity in
one or two queries, and validate candidates in bulk.

## 5. Sweep and startup recovery

- `sweep_team_registrations()` orders by `start_date` and takes 100 activities per
  run. A few permanently failing activities can starve later ones. Add a
  failure backoff or rotate the starting point.
- `recover_team_jobs()` iterates every non-draft team activity, including finished
  ones, and awaits a full sweep during startup. Limit it to activities with
  unfinished work, and consider not blocking startup on the sweep.

## 6. Reconciliation now uses a second DB connection per read

`TeamRegistrationService.current()` runs in its own session (so it never commits a
caller's pending work), and `ensure_team_registration_current()` then refreshes the
caller's clean identity-map objects. Each team-aware read therefore uses two
connections (the caller's plus the owned session), and issues one `refresh` query
per loaded object that belongs to the activity.

Effects to watch:

- Connection pool pressure: the pool is 20 + 30 overflow per worker
  (`app/core/database.py`). Many concurrent team reads can exhaust it.
- The refresh step adds queries when the caller's session already holds many
  registrations or memberships for the activity.

Safety rule until this is optimized: call `ensure_team_registration_current()`
before taking any row lock in the caller's transaction. If the caller already holds
`FOR UPDATE` on the activity or its teams, the owned session waits for the 5 second
`lock_timeout` and then fails with a 503. `update_registration_close` and
`ActivityService._prepare_team_schedule_edit` already follow this order.

Test-harness caveat: `db_session` in `tests/conftest.py` binds
`async_session_maker` to one shared connection, so most tests cannot reveal a
lock conflict between the caller's session and the owned session. Only tests that
pass their own `session_factory` (for example
`test_current_commits_only_its_owned_session`) exercise real separate connections.

Suggested fix: the fast path from item 1 removes most of these calls. Also consider
refreshing only objects the caller will read, and add a test that holds a lock in
the caller's session and then calls a read hook.

## 7. Small items to fix together with the above

- `retry_after` from the candidate-search limiter is always 60 or 3600, not the
  actual seconds left in the window (`app/services/team_search_rate_limit.py`).
- `POST /activities/{id}/cancel` only works for team activities; individual
  activities get `TEAM_MODE_REQUIRED`. Consider a team-specific path such as
  `/team-cancellation` so a future individual cancel does not conflict.
- The team schedule correction does not check that `session_date` matches the
  date of `start_time` (`app/services/team_activity_commands.py`).

## 8. Deferred from the release review

Items raised during the pre-merge review and deliberately deferred. Items that
overlap sections above are cross-referenced rather than repeated. The review
items that were fixed before merge (projection-mismatch reconciliation commit,
boundary double-normalization, `MEMBERSHIP_LOCKED` status code, and promotion
timestamps) are **not** listed here.

### 8.1 Correctness and robustness

- **Guard priority finalization against team mode** — `app/services/scheduler_service.py:313-334`
  (`finalize_priority_registrations`) inserts waitlist rows and sets `REGISTERED`
  without `require_individual(activity)`. Unreachable today because team settings
  reject priority allocation, but every other individual allocation path has the
  guard. Add it for defence in depth (spec §9).

- **Normalize the idempotency key before hashing/storing** — `app/services/team_registration_service.py:508,538`
  validates `key.strip()` but stores the raw value, so `" abc "` and `"abc"` are
  distinct receipts. Strip once and use the normalized value for hashing,
  lookup, and storage.

- **Check activity status before the lock deadline in `_ordinary_open()`** —
  `app/services/team_registration_service.py:93-97`. `self.locked` needs
  `start_date`, so an unscheduled DRAFT team activity returns
  `TEAM_SCHEDULE_REQUIRED` instead of `TEAM_ACTIVITY_UNAVAILABLE`.

- **Audit reasons: DB whitespace check is ASCII-only** —
  `alembic/versions/e81f0ac2d903_add_team_registration.py:34,41` and
  `app/models/team_constraints.py:31,48`. `length(btrim(reason)) > 0` lets a
  tab/newline-only reason qualify a minimum-size waiver when written directly
  in SQL. The API's `strip_whitespace` already prevents this; harden with
  `btrim(reason, E' \t\n\r')` if direct SQL is ever supported.

- **Admin with no student profile can break `me()` response validation** —
  `app/services/team_registration_service.py:651-667`. `MyTeamResponse.student_id`
  is typed `int` but `self.student_id` is `None` for an ADMIN who owns no
  `Student`; return `null` in the schema or require a student profile.

- **Redundant schema fields** — `app/schemas/team_registration.py:52-53,63-64`
  redeclare `retain_confirmed_under_minimum` / `cancel_if_under_minimum`, already
  inherited from `MinimumSizePolicy`.

- **Duplicate import** — `app/api/routes.py:5` and `:10` import the same router
  list; delete the second line.

- **Misleading migration header** — `alembic/versions/e81f0ac2d903_add_team_registration.py:4`
  says `Revises: d41c82f790ab`; the actual `down_revision` is `f24a7b9c103e`.
  Runtime is correct, but fix the docstring.

- **Downgrade guard misses audit/receipt history** —
  `alembic/versions/e81f0ac2d903_add_team_registration.py:51` checks only
  `activity_teams` and TEAM-mode activities before dropping
  `team_registration_events` / `team_registration_requests`. Extend it to reject
  when either table has rows (activity-wide `team_id = NULL` events can survive
  a partial manual cleanup).

- **Reconciliation side effects hidden in discarded results** —
  `app/services/student_service.py:113,246` call `student_teams()` only to
  trigger reconciliation and discard the response. Call a reconcile-only helper
  instead; this becomes cheap once section 1 is addressed.

### 8.2 Operational and deployment

- **Hot-path reconciliation overhead can return spurious 503s** — see sections 1
  and 6. Attendance scans call the hook twice per scan, activity lists once per
  team activity, and each call takes `FOR UPDATE` with a 5s `lock_timeout`. Under
  concurrency these reads serialize or fail with `TEAM_SERVICE_UNAVAILABLE`.
  The separate owned session is correct; keep the rule that the hook runs before
  any row lock in the caller's transaction.

- **Candidate-search limits are fixed-window and report a coarse `Retry-After`** —
  see section 7, `app/services/team_search_rate_limit.py:9-21`. Up to ~2× the
  nominal budget across a minute boundary; `retry_after` is always 60/3600.
  Use a sliding window and compute seconds remaining if a strict budget matters.

- **Audit grants are a manual deployment dependency** —
  `ops/team-audit-permissions.sql` is not applied by the migration. If the
  runtime role is not the owner it needs `USAGE` on `team_waitlist_sequence` and
  `team_registration_event_sequence`, or every team write fails. Add the grants
  to the deployment runbook and verify before enabling the feature flag.

### 8.3 Test coverage still missing

- Lock-timeout retriable path (`TEAM_RETRY_REQUIRED`, SQLSTATE 55P03/57014) and
  integrity-conflict translation (`TEAM_MEMBERSHIP_CONFLICT`, 409).
- Individual HTTP register, application/questionnaire/review, priority
  finalization, and delayed-worker persistence against a team activity.
- Additive read integrations: `/me/registrations → team_registrations`, president
  registration views, student progress/history, participant exports,
  blocks-source queries, and successful `GET /teams` pagination.
- Stale-timer no-op in `reconcile_team_job` (`team_scheduler.py:17-25`), a
  timer-vs-boundary race, and assertions that `team_boundary_*` / `team_grace_*`
  jobs are actually scheduled and cancelled after commit.
- FIFO determinism when two grace deadlines are equal; after-lock administration
  invariants (no overcapacity, no leaderless team, no automatic promotion);
  notification calls never preceding commit.
- `LEADER_MUST_WITHDRAW_TEAM` on a leader's ordinary `leave`, `TEAM_CAPACITY_FULL`
  with `has_waitlist=False`, `TEAM_NOT_ACTIVE`, `TEAM_ALREADY_ACTIVE`,
  `TEAM_NO_CHANGE`, `IDEMPOTENCY_KEY_REQUIRED`, `TEAM_MODE_REQUIRED`, and
  `TEAM_RECONCILIATION_UNAVAILABLE` error codes.
- `tests/test_teams/test_migration.py:21-27,84-85` filters out non-team objects,
  so metadata drift in existing tables is only caught indirectly now that
  `tests/conftest.py` runs the real Alembic chain for every test.

## How to measure before optimizing

- Seed one activity with 200+ teams in a disposable PostgreSQL (the test harness
  in `tests/database.py` can do this).
- Time `current()`, a scan-path call, and boundary resolution.
- Watch pool usage (checked-out connections) while running concurrent team reads.
- Run N concurrent `current()` calls on separate connections and look at lock
  wait times.
- Re-run `tests/test_teams` and the individual regression suite after each change.
