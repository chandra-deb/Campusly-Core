# Campus Writing v1 — Q1 acceptance evidence

> **Current scope:** student-only H5, per the user's amendment recorded at the
> top of the specification. Administrator UI was removed; protected moderation
> and audited-reveal backend behavior is retained and tested. Historical
> administrator component results below do not describe shipping UI.

## Baseline (2026-11-15)

- Package: Q1; specification: `campus-writing-v1.md`, ADR-0023 and agent plan dated 2026-11-15.
- Backend branch: `features/social`; initial HEAD: `af64fb69710bb2aea4b7e7a29b7fd1cc725842c4`.
- Initial user changes preserved: decision/feature indexes, `.zed/`, ADR-0023, and specification directory. Shared checkout; no unrelated files staged or changed.
- At inventory, no writing implementation or writing tests existed. C1/F0 are building foundation/client contracts. No production DB, deployment, or migration against a deployed DB is authorized.
- Docker daemon responds: version **29.2.1**. Database tests use `tests/database.py:temporary_postgres`, never application `DATABASE_URL`.

## Checks actually executed

| Check | Result | What it establishes |
|---|---|---|
| `docker info --format '{{.ServerVersion}}'` | Passed: 29.2.1 | Docker daemon reachable, not yet disposable DB success. |
| `uv run pytest tests/test_migration_history.py tests/test_deployment_migrations.py -q` | **14 passed** (3.17s) | Existing migration-history/deployment-script baseline only; not writing migration/T22 verification. |
| `uv run pytest tests/test_writing/test_concurrency.py -q` | **1 passed** (4.85s, final run, no warnings) | Actual disposable PostgreSQL creation/schema/committed seeds/independent backend PIDs and teardown; harness only, not a writing race. |

No T01–T24 result is inferred from infrastructure or static review. The initial
checks above are retained as history; current integrated results follow.

## Integrated verification checkpoint

- `uv run pytest tests/test_writing -q`: **231 passed**, 237.67s, no warnings
  (before the final historical-admin viewer regression and optional browser test).
- `uv run pytest tests/test_writing/test_collections.py tests/test_writing/test_feed.py -q`:
  **22 passed**, 25.45s, including tied collection timestamps and the additional
  administrator-with-historical-student-row privacy/permission regression.
- `uv run pytest tests/test_auth tests/test_attendance tests/test_migration_history.py tests/test_deployment_migrations.py -q`:
  **29 passed**. The attendance directory currently contributes no collected
  tests; writing's attendance adapter has its own 17 tests.
- Integrated H5 after all 13 route registrations and activity/Me integration:
  **196 tests passed**, type-check passed, H5 build passed. Three additional
  actual login-page tests pass for administrator email login, the preserved
  student-ID shortcut, and awaited server role hydration before deep-link return.
- G1 migration evidence includes an actual Alembic upgrade/downgrade and exact
  metadata parity, plus unhinted plans on 20,000 disposable posts/200 students.
- Scope transition: interrupted Q1/F1/F2 sessions left working implementations,
  handoffs and tests. I1 took over final review/verification after their sessions
  stopped; no competing writers remain in those paths.
- `WRITING_BROWSER_TEST=1 uv run pytest tests/test_writing/test_browser.py -q`
  is the opt-in live Chrome + H5 + disposable backend walkthrough. Initial run
  failed before publication while diagnosing normal login; it is **not a pass**.
  Browser status is recorded separately below when completed.

### Final amended-scope evidence

- Combined backend writing/auth/migration regression suite: **261 passed,
  1 skipped** (174.33s). The skipped browser test was run opt-in separately:
  **1 passed** (71.81s).
- Student-only H5: **184 tests passed**, type-check passed, final normal-config
  H5 build passed. Administrator pages, shortcuts, guard and their UI-only tests
  are removed; six reflection tests were retained under the writing module.
- The real browser walkthrough uses normal login (including student-ID/email
  handling and awaited DB role hydration), built registered pages, actual HTTP
  APIs and disposable PostgreSQL. It does not mock network responses. Durable
  DB assertions verify one published activity link, one peer like/read, two
  comment rows with one author-hidden root and one visible reply, an OPEN report,
  unchanged attendance and no registration, certificate or stamp writes.
- Initial browser attempts failed due to driver selectors/navigation timing and
  CORS preflight response selection; the final walkthrough passed after those
  harness corrections. These failed attempts are not counted as passes.
- Screenshots and bounded visual review are recorded in `writing-integration.md`.

## Independent-session fixture strategy

`tests/test_writing/test_concurrency.py` owns local fixtures; global fixtures are unchanged.

1. Call `temporary_postgres()` for a separate unique database (default: ephemeral loopback PostgreSQL 15 Docker container, tmpfs, no persistent volume). The harness also supports an explicitly configured dedicated `TEST_POSTGRES_ADMIN_URL`; never point it at production.
2. Create registered metadata only for harness initialization. This is **not** migration verification; C1's upgrade/constraint parity test is separately required.
3. Commit UUID-unique author, peer and admin identities before racing sessions. Return scalar actor records; no lazy relationship traversal.
4. Use `NullPool` and a fresh `AsyncSession` per contender/request. Never request global `db_session`, `student_user` or `client` alongside these fixtures: those bind requests to one connection and hide uncommitted seeds from competitors.
5. Race assertions must check both responses and durable facts/counters from a new verification session. Coordinate starts with barriers/events and bound tasks with `asyncio.timeout`; database lock and statement timeouts also prevent indefinite waits.
6. Close sessions, dispose the engine, then let `temporary_postgres` drop the unique database and remove its owned container. Committed seeds are intentionally retained until disposal; they cannot leak to the global test database.
7. HTTP race fixture, once routes exist: override only `get_session` to yield a **new session per request**, preserve/restore dependency overrides, and keep real bearer auth/role checks. Do not fake ownership or bypass the writing route boundary.

## Acceptance strategy and matrix

Statuses: **Untested** = no complete behavioral evidence yet; **Blocked** = a named missing dependency prevents execution; **Passed** requires response plus relevant durable DB assertions; **Failed** requires a reproduced deviation. Partial component checks do not pass a whole acceptance row.

| ID | Status | Planned independent evidence / dependency |
|---|---|---|
| T01 | Passed (automated) | C1 normalization/bounds; B1 `test_posts` response + rejected-write assertions; F2 server-bound draft/publish tests. |
| T02 | Passed (automated) | Exact shared JSON cases/boundaries run in Python `test_policy` and JS `writing.test.mjs`, including literal HTML. |
| T03 | Passed (automated) | B1/Q1 independent-connection HTTP publication races: one 200, one 409 and one durable publication. |
| T04 | Passed (automated) | Same-row races/idempotent retry, stale versions, optimistic edit contention; F2 same-ID uncertainty recovery. |
| T05 | Passed (automated) | Named/anonymous races, hide/delete retain slot; real DB timezone/UTC rollover and after-lock clock tests. |
| T06 | Passed (automated) | B1 immutable metadata/edit marker/order/no-op/stale persistence; F2 exact published PATCH payload. |
| T07 | Passed (automated) | Q1 auth/IDOR/role cases, every registered route dependency; admin historical Student-row defense. |
| T08 | Passed (automated) | Q1 cross-surface anonymous post/reply responses, errors/logs; C1/F0 allowlists; F1 compiled privacy rendering. |
| T09 | Passed (automated) | B1 public profile named-only counts and Q1 private/public separation; B3 collection visibility/count assertions. |
| T10 | Passed (automated) | `test_attendance_links`: valid check in incomplete closed session; no registration/volunteer/president shortcut. |
| T11 | Passed (automated) | Atomic link-set failures/rechecks and real evidence/activity shared-lock invalidation contention. |
| T12 | Passed (automated) | API keyset tie/terminal/filter/malformed tests, NULL membership groups, empty cursor rejection, client dedup/stale gates. |
| T13 | Passed (automated) | Q1/B2 independent like/read fact races, exact SQL counters, rollback, self/admin exclusion. |
| T14 | Passed (automated harness) | GET fact invariance; actual F1 timer with deterministic monotonic clock/visibility/navigation/reset/retry harness. Browser walkthrough remains separate. |
| T15 | Passed (automated) | B2/Q1 parent scope/depth, unavailable-parent rejection, root tombstone identity/body masking with readable children. |
| T16 | Passed (automated) | Q1/B2/B4 flag permutations/counters and parent visibility races; F1/F3 correct independent restore API behavior. |
| T17 | Passed (automated) | B3 ownership/casefold/eligibility/tied and NULL positions/deletion/hidden filtering; F2 membership and duplicate-name tests. |
| T18 | Passed (automated) | Q1/B4 lifetime dedup receipts/facts, status queues, resolution separate from visibility. |
| T19 | Passed (automated) | Q1/B4 audit insert/commit failure and commit-before-identity query/DTO; no H5 reveal view ships. |
| T20 | Passed (automated) | Q1/B4 fault rollback/no undelete, hidden queue and restoration APIs. No administrator console under the amended scope. |
| T21 | Passed (automated) | Q1 joined/direct/public-child disappearance, B1 activity unreadability; F1 404 clears stale body and timers. |
| T22 | Passed (automated) | C1 disposable Alembic upgrade, prior-table preservation, exact metadata/constraint/index parity and single head. |
| T23 | Passed (automated) | Q1 all-route disabled/auth/no-store, DEBUG dependency DB/validation redaction; F0/reflection disabled navigation behavior. |
| T24 | Passed (amended student-only scope) | Real Chrome/H5/backend reflection → save/reload/publish → peer read/like/comment → author reply/hide → report, with committed DB assertions. Moderator transitions remain covered separately by backend acceptance. |

## Review notes for parent / owners

- **C1/I1:** existing global `client` and `db_session` fixtures are intentionally unsuitable for real contention. Q1 supplies a local committed-seed factory; no global harness replacement is needed.
- **C1:** fixture metadata discovery depends on importing/registering writing models. The Q1 harness does not invent model/service names while that contract is unfinished.
- **C1:** `app/api/exception_handlers.py:108–145` logs raw DB exceptions and includes details with DEBUG enabled. Scoped writing handling must catch failures originating in `get_current_user`/`get_student_profile` and session teardown as well as service code; test response, captured logs and stdout. Do not use the existing global handler as a safe fallback.
- **B1:** publication must call database `clock_timestamp()` after the lock; transaction-start `now()` cannot prove UTC rollover correctness. Daily unique-constraint classification must not mislabel unrelated integrity failures.
- **B2/B4:** counter reconciliation excludes deleted/author-hidden/admin-hidden comments but does not exclude comments solely because the parent post is hidden/deleted; flags remain independent across post restoration.
- **I1:** `students.user_id` currently cascades from users. The physical unverified-account re-registration path was assessed in `writing-integration.md`; writing RESTRICT FKs intentionally retain facts. Ops must handle conflicting historical accounts deliberately rather than cascading away writing.
- **Release gate:** privacy/contention/audit-failure/migration checks and the amended student browser walkthrough pass. Operational enablement, account-retention handling and deployment remain separate decisions; no mini-program or exhaustive device/accessibility certification is claimed. This document is not authorization to deploy.
