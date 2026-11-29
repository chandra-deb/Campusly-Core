# L2 walk-in attendance backend

**Scope** — User-authorized CAMS backend implementation on staging baseline
`ebf9957`. The messaging and AI research milestone schedule is independent.

**Implementation** — Walk-in entry mode, source-tagged registrations,
registration and attendance on the first QR or manual check-in, and reminder exclusion.
[ADR-0027](../decisions/0027-walk-in-attendance.md) records the design and API.

**Scope revision** — Owner feedback restored the existing live progress,
reports, and eligibility. A follow-up extended the same first-check-in
transaction to manual marking for walk-ins. During an open walk-in window,
assigned volunteers can search by name or student number. Other activities
use the existing registered-student lookup and marking behavior.

**Failure and recovery** — The independent-connection rollback test
exposed that asyncpg wraps its string-length failure in SQLAlchemy's
`DBAPIError`. The test matches the actual error and checks all three tables
through a fresh connection.

**Verification** — Python 3.14.3 and pytest 9.0.1 in the repository virtual
environment, with disposable PostgreSQL 15 and fake Redis.

- The revised backend passed 51 focused tests in 30.89 seconds with
  `.venv/bin/python -m pytest -q --show-capture=no tests/test_walk_in_attendance.py tests/test_teams/test_migration.py tests/test_volunteer_current_assignment.py tests/test_registration/test_registration_status.py`.
  Two concurrent QR requests produced one registration, one mark, and one log.
  A forced write failure left all three tables empty. The two-window match
  test confirmed that the existing completion counters update during the session.
- The first implementation passed 649 tests with one opt-in H5 browser test
  skipped. The focused run above covers the simplified implementation.
- The manual marking follow-up passed 76 tests in 69.01 seconds with
  `.venv/bin/python -m pytest -q --show-capture=no tests/test_walk_in_attendance.py tests/test_special_checks/test_special_checks.py tests/test_volunteer_current_assignment.py tests/test_registration/test_registration_status.py`.
  Tests covered new walk-in lookup, regular registration-only lookup and
  marking, a later window reusing the registration, and the first QR and
  manual marks racing on PostgreSQL. A forced manual write failure rolled
  back the registration, attendance mark, and volunteer log.

**Acceptance** — Owner review is pending. Production deploy, device testing,
and load measurements were outside this run.
