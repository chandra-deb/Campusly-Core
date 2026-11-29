# L2 walk-in attendance backend

**Scope** — User-authorized CAMS backend implementation on staging baseline
`ebf9957`. The messaging and AI research milestone schedule is independent.

**Implementation** — Walk-in entry mode, source-tagged registrations,
first-scan registration and attendance, and reminder exclusion.
[ADR-0027](../decisions/0027-walk-in-attendance.md) records the design and API.

**Scope revision** — Owner feedback restored the existing live progress,
reports, eligibility, and manual attendance workflow. The rotating QR
marking endpoint registers a walk-in student on their first successful scan.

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

**Acceptance** — Owner review is pending. Production deploy, device testing,
and load measurements were outside this run.
