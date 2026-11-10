# Academic priority verification

Environment: Python 3.12, PostgreSQL 15 in disposable Docker containers,
FakeRedis with Lua support, pytest/pytest-asyncio. No production or staging
database is used. `tests/database.py` creates/drops unique test databases.

## Coverage

- Verified-format inference: bachelor's/master's/doctoral IDs, international and
  ordinary education categories, unsupported lengths, Unicode digits, reserved
  categories, unsupported years/levels, null and unknown IDs.
- All seven nonempty level subsets; mode mismatch/mixed/invalid settings;
  legacy department-only requests infer Major.
- API create/publish, academic job dispatch, warmed-cache mode routing,
  duplicate application receipts, accurate Pending status despite stale Redis
  confirmation receipts, final status, my/president lists, draft editing and
  ownership authorization, fixed published deadlines.
- Preference over earlier nonpriority applicants, equal-tier FIFO and ID tie
  breaker, snapshot immutability, capacity, bounded/unlimited/disabled
  waitlists, overflow outcomes, preservation of preexisting confirmed seats,
  withdrawals, cancellations, queue positions and promotion order.
- Expiry reads/retries/listing and housekeeping; organization block and
  competition-profile gates; refusal of member invites and legacy stream/DB
  bypasses for academic activities.
- A failure injected **after SQL flush but before commit** rolls back outcomes
  and completion; retry succeeds. Recovery retries one failed activity while
  completing others. Early jobs and repeated finalizers are harmless.
- Real concurrency uses independent connections and commits in a separate
  disposable DB: eight simultaneous duplicate requests yield one application;
  twelve distinct applicants compete for three seats; five concurrent
  finalizers complete once; three simultaneous withdrawals promote exactly
  three queue members. A stale contender rechecks closing time after waiting
  on the activity lock.
- Actual Alembic chain to previous head, upgrade with existing Major activity
  and confirmed registration, unchanged legacy values, DB mixed-mode
  constraint, empty-table downgrade/reupgrade and refusal of destructive
  downgrade with applications present.
- Existing major finalization promotes the priority department and demotes the
  earlier nonpriority registration exactly as before. The complete preexisting
  backend suite covers None/Major registration, capacity, waitlists,
  withdrawals, cancellations, status display, notifications and auth.

## Commands

```bash
python -m pytest -q --disable-warnings --junitxml=/tmp/cams-academic-final.xml
python -m compileall -q app alembic tests/test_academic_priority_migration.py tests/test_registration/test_academic_priority.py
git diff --check
```

The test interpreter used locally was `/tmp/cams-tests-py312/bin/python`.
Docker socket access required execution outside the filesystem sandbox;
the tests still owned only disposable databases and containers.

## Results

Final run on 2026-11-10: **147 passed, 1 warning in 86.77 seconds**. This
includes 53 new academic/migration test cases and all 94 preexisting tests.
The warning is an existing SQLModel `session.execute()` deprecation in the
organization-block service. Bytecode compilation and `git diff --check` pass;
all relative links in the new documentation resolve.

The HTTP pending-application test was also rerun against the configured
`REDIS_REGISTRATION_STREAM` key: **1 passed**, confirming academic submissions
do not enqueue a legacy registration event.

An AST comparison against the base commit confirms these five legacy functions
are unchanged: `_is_department_priority`, `finalize_priority_registrations`,
`get_priority_finalization_job_id`, `schedule_priority_finalization`, and
`cancel_priority_finalization`.

## Deployment validation still required

These are local integration/concurrency checks, not a production load benchmark.
No live migrations, deployment, frontend rendering, or real notification sends
were performed. Follow the rollout instructions in the architecture document,
deploy the frontend integration before enabling the mode, and monitor allocation
lag, queue depth and PostgreSQL lock latency under actual traffic.
