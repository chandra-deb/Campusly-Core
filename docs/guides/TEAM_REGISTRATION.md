# Team registration

Team admission commits synchronously in PostgreSQL. The leader selects existing
students by internal student ID and submits a complete initial roster. Selection
creates memberships immediately on submission; there are no invitations or
acceptance records. Attendance, stamps, exports, and competition results stay per
student through `ActivityRegistration` projections.

## Deployment and rollback

1. Apply the additive team migrations in order:
   `d41c82f790ab → e93f1a6b2c04 → f24a7b9c103e → b8c4f2d9a6e1 → e81f0ac2d903 → f271a6c84e90 → b5e9f2a4c7d1`.
   The first team migration defaults all existing activities to `INDIVIDUAL`,
   preserving registration statuses/history. `b5e9f2a4c7d1` re-creates the hardened
   invariant function and restricts the `activities` trigger to team-mode rows on
   databases that already installed the earlier definition.
2. Deploy this backend **and worker** everywhere before exposing team activities.
   Older binaries cannot safely serve team-mode activities.
3. Deploy the coordinated H5 changes from the separate `cams-h5` repository.
4. As the table owner, apply
   [`ops/team-audit-permissions.sql`](../../ops/team-audit-permissions.sql) with
   `psql -v runtime_role=your_api_role`. Then connect **as the actual runtime
   API/worker role** and verify sequence `USAGE` and the audit table grants before
   enabling the feature flag: without `USAGE` on `team_waitlist_sequence` and
   `team_registration_event_sequence`, every team write fails. See
   [Database-role release gate](#database-role-release-gate) for the full check.

   ```sql
   SELECT has_sequence_privilege(current_user, 'team_registration_event_sequence', 'USAGE') AS event_seq,
          has_sequence_privilege(current_user, 'team_waitlist_sequence', 'USAGE') AS waitlist_seq;
   ```

   Expected: both `true`.
5. Set `TEAM_MEMBERSHIP_GRACE_MINUTES` to an explicitly chosen positive integer,
   then set `TEAM_REGISTRATION_ENABLED=True`. The default flag is false and there
   is deliberately no default grace duration. Each activity snapshots the duration
   when configured for teams; later deployment changes do not alter that snapshot.
6. Start with a small set of activities and inspect reconciliation/projection
   errors, due-work lag, lock timeouts, capacity, and notification failures.

Disabling the flag prevents new team creation and publication. It preserves
existing membership changes before the deadline, administration, and recovery.
Do not roll back to an individual-only binary or drop the team tables. Downgrade
refuses to discard team activities/history. Receipts are retained; there is no
automatic expiry or cleanup that could shorten the supported retry window.

## Configuration and policy

Use activity create or `PATCH /api/activities/{id}/registration-settings` while
DRAFT. Configure `registration_mode=TEAM`, `team_size_min`, `team_size_max`,
`max_teams`, `has_waitlist`, and `max_waitlisted_teams`. Null team limits mean
unlimited; all explicit limits are positive. The leader counts toward size.
Individual `max_participants` and `waitlist_max` must be null. Approval,
questionnaires, allocation preferences and member-invite priority are rejected
in combination with teams. The draft settings endpoint accepts explicit clearing
of approval/questionnaire/preference fields when switching modes.

Settings freeze at publication. Team publication requires a first session and
`registration_open < registration_close <= start_date - 1 hour`. Creation is
allowed only during the registration window. Existing leaders can repair their
rosters after registration closes, until the shared membership deadline.

Confirmed incomplete teams hold one place during their capped grace episode;
further removals do not reset it. Incomplete waiting teams hold memberships and
queue order, but cannot promote until complete. Allocation fills every free slot
among complete teams in sequence order. A departed student may rejoin before
locking. Historical memberships remain intact and terminal team-linked student
registration rows are reused without deleting attendance or result history.

At the one-hour boundary, incomplete confirmations cancel, complete waiting teams
fill free places once, and the remaining queue expires. Complete confirmations
are retained. The boundary marker, events, versions and projections commit
atomically. Effective timestamps describe logical deadlines; recorded timestamps
describe execution. A retained team cannot be revoked by an old grace timer.

## API, retries and access

The team API is rooted at `/api/activities/{activity_id}`:

| Route | Purpose |
|---|---|
| `GET /team-candidates?q=...&limit=20` | Literal name/university-ID search; at least 2 characters, at most 50 results |
| `POST /teams` | `{name, member_student_ids}` including the authenticated leader exactly once |
| `GET /teams/me` | Current team, own latest ended outcome, internal caller student ID, and creation permission |
| `GET /teams/{team_id}` | Current roster for members/owning president/admin; former members receive only their own ended episode |
| `POST /teams/{team_id}/members` | `{expected_version, student_ids}`; all-or-nothing additions |
| `POST /teams/{team_id}/leave` | Ordinary member leaves; leaders must withdraw the whole team |
| `POST /teams/{team_id}/members/{student_id}/remove` | Leader removes an ordinary member |
| `POST /teams/{team_id}/withdraw` | Leader withdraws the whole team |
| `GET /teams?status=...&cursor=...&limit=...` | Owning president/admin team management, with pagination |
| `POST /teams/{team_id}/admin-actions` | Reasoned administrative intervention |
| `GET /teams/{team_id}/events?cursor=...&limit=...` | Owning president/admin team audit history |
| `GET /team-events?cursor=...&limit=...` | Complete activity audit history, including events without a team |

All mutations require `Idempotency-Key`. Existing-team mutations also require
`expected_version`. Use one key per deliberate action, retaining the identical
path/body/key after a network timeout or retriable failure. Same key/different
request returns 409 `IDEMPOTENCY_KEY_REUSED`. A replay returns its original
response; always fetch current status afterward. Failed commands have no receipt.
Version/membership conflicts require a roster refresh before a new deliberate
action. Errors use the existing `{error, message, details}` envelope, with stable
`details.code`; lock-timeout/serialization exhaustion returns `TEAM_RETRY_REQUIRED`
and `retriable=true`. Other database failures use a redacted 503
`TEAM_SERVICE_UNAVAILABLE` or `TEAM_RECONCILIATION_UNAVAILABLE`; SQL details are
never returned by the team router, including in debug mode. Lock acquisition has a five-second timeout and deadlocks/
serialization failures receive at most three transaction attempts.

Admin actions are `remove_member`, `add_member`, `replace_leader`, `cancel_team`,
`confirm_team`, and `reinstate_team`. Every action requires a reason and version.
They preserve uniqueness, leader presence, maximum size and confirmed capacity.
Before locking, `cancel_if_under_minimum=true` explicitly cancels an undersized
team; `retain_confirmed_under_minimum=true` is rejected. The two flags cannot both
be true. After locking, below-minimum removal requires either
`retain_confirmed_under_minimum=true` or `cancel_if_under_minimum=true`. A retained
exception references its immutable audit event and starts no new grace timer.
Reinstatement supplies `member_student_ids` and `leader_student_id` explicitly,
requires a complete eligible roster/free place, creates fresh membership episodes,
and keeps existing boundary markers. Reviewer/volunteer roles cannot administer.

If allocation fails with `TEAM_PROJECTION_CONFLICT` (for example, a waiting
member's account became inactive), reasoned `cancel_team` and activity cancellation
remain available. Activity cancellation ends all teams without first allocating
any waiting places. For team cancellation, failed reconciliation is rolled back
to a savepoint before cancellation is evaluated; authority, version, audit,
projection consistency and receipt checks still apply. Reconciliation is retried after cancellation so valid
teams can promote and due deadlines can finish in the same transaction. If another
broken waiting roster remains, cancellation still commits and logs the unresolved
allocation for further administrative cancellation. No partial promotion or
notification survives a failed allocation, and ordinary reads and commands keep
failing closed until the incident is repaired. Other domain and database failures
are not bypassed by this recovery path.

Two activity-level workflows also use the same idempotent transaction boundary:

- `POST /cancel`: `{reason}`. Ends all active teams and member
  projections without automatic promotion, retaining audit and attendance history.
- `POST /correct-team-schedule`: `{reason, operation, session_id?, session_date?,
  start_time?, end_time?, location?, registration_open?, registration_close?}`.
  `operation` is `create`, `update`, or `delete`. Create/update require a session
  date and valid start/end times; update/delete require `session_id`. Create rejects
  `session_id`, and delete rejects session date/time/location fields. This is the explicit administrative
  path for a cutoff correction after locking or into the past. A published team
  activity must retain a session and valid registration-window ordering. Existing
  boundary outcomes never reopen. When a retrospective correction moves the
  logical cutoff before a membership began, its ended interval is capped at its
  join time to preserve `left_at >= joined_at`; audit/marker retain the corrected
  logical cutoff. Activity-level audit events have a null team ID.

Ordinary session edits lock the activity, reconcile the old schedule first, reject
last-session removal/retroactive cutoffs/changes to an effective boundary, and cap
existing grace without extending it when postponed. Scheduler cleanup happens
after commit. Any scheduling/notification failure is logged and cannot turn a
committed team command into a failed registration response.

## Recovery and operational checks

APScheduler runs `team_boundary_{activity_id}`, episode-specific
`team_grace_{team_id}`, and a 30-second bounded sweep. Startup reconstructs future
and overdue work, including unfinished boundaries of completed activities. Every
job rechecks the persisted schedule under the activity lock. Per-activity failures
are isolated, logged, retried with bounded 15/30/60-second backoff, and revisited by the sweep.

Consuming reads use `ensure_team_registration_current(caller_session, activity_id)`.
Its reconciliation owner accepts only an activity ID and opens/commits a separate
session; it never flushes, commits, rolls back, or overwrites pending caller edits.
Clean cached activity/team/projection columns are refreshed afterward. Command
transactions call the non-committing `reconcile()` helper under their own lock.

Team/status/detail/candidate reads, activity summaries, public participants,
registered-student lookup, attendance authorization/statistics, student history,
block source rosters and competition participant/result-import reads commit due
reconciliation before consuming projections. Reconciliation failure prevents
known stale projections from authorizing attendance. These hooks belong before
any unrelated command writes; command-internal reconciliation never commits.

`TeamRegistrationService.consistency()` compares all current confirmed/grace
memberships with registered projections, including missing, stale and wrong-team
rows. Consuming reads fail closed on a mismatch and log the affected internal IDs.
Operators can check lag without modifying state:

```sql
SELECT count(*) AS overdue_grace,
       max(clock_timestamp() - grace_expires_at) AS longest_lag
FROM activity_teams WHERE status='GRACE' AND grace_expires_at <= clock_timestamp();

SELECT id, clock_timestamp() - (start_date - interval '1 hour') AS boundary_lag
FROM activities WHERE registration_mode='TEAM'
  AND status NOT IN ('DRAFT','CANCELLED') AND team_boundary_resolved_at IS NULL
  AND start_date - interval '1 hour' <= clock_timestamp();

SELECT a.id, a.max_teams, count(*) AS confirmed_teams
FROM activities a JOIN activity_teams t ON t.activity_id=a.id
WHERE t.status IN ('CONFIRMED','GRACE')
GROUP BY a.id HAVING a.max_teams IS NOT NULL AND count(*) > a.max_teams;
```

Audit events receive a unique monotonic `event_sequence` under the activity lock;
API pages use that integer cursor rather than timestamp/UUID ordering. Activity-wide
history includes boundary finalization, activity cancellation and schedule corrections.
Audit reads require owning-president/admin authority and remain readable during a
projection incident. Existing timestamp ties are backfilled deterministically; the
old data cannot recover a causal order it never stored.

Late pre-boundary grace reconciliation promotes FIFO teams at each logical grace
expiry, using that timestamp for the event, `confirmed_at` and member `registered_at`.
Boundary final allocation remains effective at `L`; `recorded_at` always reflects
execution time.

Candidate search returns only `MEMBER_INELIGIBLE` or `STUDENT_ALREADY_IN_TEAM` as
availability codes. Operational details stay in logs. All authenticated accounts
(including administrators) share fixed-window limits across activities and API
workers: `TEAM_CANDIDATE_SEARCH_PER_MINUTE=30` and
`TEAM_CANDIDATE_SEARCH_PER_HOUR=300`. Exceeding a limit returns a typed 429 with
`Retry-After`; limiter unavailability returns a redacted retriable 503. This adds a
Redis dependency to candidate search, while team mutation correctness stays in
PostgreSQL. Publishing team activities schedules the existing student-block
consumption job, following the same policy as startup recovery.

Audit updates/deletes are blocked by PostgreSQL triggers; actor references may be
nulled on account deletion while identity snapshots remain. Historical membership
and event foreign keys restrict deletion. Deferred constraint triggers validate
final leader/size/terminal/capacity invariants, alongside partial active-membership
uniqueness and composite activity/team foreign keys.

## Verification

Run `./.venv/bin/pytest tests/test_teams -q` and the complete backend suite using
the disposable PostgreSQL harness. Concurrency tests use committed seeds and
independent connections in an isolated schema. All application/HTTP/concurrency test databases are built with the real Alembic
chain. Release tests cover fresh head and previous-head upgrades with existing
individual rows, compare team models and PostgreSQL catalogs (including checks,
indexes, triggers, functions and sequences), and exercise ordered audit backfill. No production database is used by these tests.

In `cams-h5`, run `npm test`, `npm run type-check`, and `npm run build:h5`. Team
panels branch before individual CTAs. Search is debounced and selected students
use internal IDs. Lost-response retries retain their request/key. Status refresh
runs after mutations/conflicts, on app resume, and at displayed grace/lock
boundaries using server-time correction. Team registrations are merged/deduplicated
by `(activity_id, student_id)` and waiting memberships appear in My teams.


### Initial implementation verification — 2026-11-11 (before release review)

- Complete backend suite: **209 passed**, including 49 dedicated team tests and
  the existing individual regression suite. PostgreSQL migration and race tests
  ran in disposable databases/schemas using independent committed transactions.
- H5: `npm test`, `npm run type-check`, and `npm run build:h5` passed.
- Browser acceptance against a disposable local PostgreSQL/FakeRedis API with
  synthetic accounts verified creation, member lookup, grace after removal,
  repair, member departure, ended-history display, whole-team waitlisting,
  president cancellation with a reason, automatic FIFO promotion, audit history,
  corrected team-capacity labels, and retained confirmation with ordinary controls
  absent after the membership boundary.
- Deployment remains opt-in through the two configuration settings above. This
  verification did not exercise a hosted deployment, notification delivery through
  a real SMS gateway, or sustained production load.


## Database-role release gate

The runtime API/worker role must be separate from the table/migration owner and
must not be a superuser or inherit/can-set-role to an owner role. Apply
[`ops/team-audit-permissions.sql`](../../ops/team-audit-permissions.sql) as the owner,
using psql `-v runtime_role=your_api_role`. The template revokes public/direct audit
privileges and grants only SELECT/INSERT plus sequence USAGE/SELECT. It also grants the new team lifecycle/receipt table and sequence permissions
needed by normal operations, with no DELETE/TRUNCATE grants, and read access to
`alembic_version` for startup verification. Existing user/org/activity/projection
tables retain their normal application grants. It does not create environment-specific
roles or change a deployment automatically.

Before enablement, connect **as the actual runtime role** and verify effective
privileges (including inherited grants):

```sql
SELECT current_user,
       has_table_privilege(current_user,'team_registration_events','SELECT') AS can_read,
       has_table_privilege(current_user,'team_registration_events','INSERT') AS can_append,
       has_table_privilege(current_user,'team_registration_events','UPDATE') AS can_update,
       has_table_privilege(current_user,'team_registration_events','DELETE') AS can_delete,
       has_table_privilege(current_user,'team_registration_events','TRUNCATE') AS can_truncate,
       has_sequence_privilege(current_user,'team_registration_event_sequence','USAGE') AS can_sequence;
```

Expected: read/append/sequence true; update/delete/truncate false. Also verify the
role cannot alter/drop tables, disable triggers, or create objects in the application
schema. If inherited privileges still grant mutation/ownership, remove those grants
before enabling teams. A disposable non-owner-role test exercises the actual grant
template and checks that UPDATE/DELETE/TRUNCATE are denied.


### Release-review verification — 2026-11-11

The corrected implementation passed **235 backend tests** on the real migrated
schema. This includes 23 focused review regressions, real previous-head/fresh-head
migration and catalog-parity checks, independent-transaction ownership tests,
logical grace promotion times, ordered activity-wide audit pagination, member-invite
rejection, explicit administrative flag behavior, operation-specific correction
validation, candidate privacy/rate limits, and a temporary non-owner audit-role test.
H5 tests, type checking and the production build also passed after the audit API/UI
changes. Deployment role grants are supplied and tested in isolation; operators must
apply and verify them for their actual runtime role before feature enablement.
