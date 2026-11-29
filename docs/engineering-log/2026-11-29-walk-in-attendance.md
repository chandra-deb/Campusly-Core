# L2 walk-in attendance backend

**Scope** — User-authorized CAMS backend implementation on staging baseline
`ebf9957`. The messaging and AI research milestone schedule is independent.

**Implementation** — Walk-in entry mode, source-tagged registrations,
verified attendance, mode-aware reports, and reminder exclusion.
[ADR-0027](../decisions/0027-walk-in-attendance.md) records the design and API.

**Failure and recovery** — The first end-to-end replay reached the organizer
report and found that the calculation compared a null walk-in denominator
with zero. The report now calculates a percentage only for registrations
and emits null for walk-ins. The independent-connection rollback test also
exposed that asyncpg wraps its string-length failure in SQLAlchemy's
`DBAPIError`. The test matches the actual error and checks all three tables
through a fresh connection.

**Verification** — Python 3.14.3 and pytest 9.0.1 in the repository virtual
environment, with disposable PostgreSQL 15 and fake Redis.

- `.venv/bin/python -m pytest -q --show-capture=no tests/test_walk_in_attendance.py tests/test_teams/test_migration.py`
  passed 7 tests. The concurrent QR and manual requests produced one
  registration, one mark, and one log. The forced failure left all three
  tables empty, and the following retry succeeded.
- Generated OpenAPI includes the activity mode, walk-in session counts, and
  the three rotating-QR eligibility parameters.
- The final focused run added `tests/test_registration/test_registration_status.py`
  and `tests/test_competition/test_import_results.py` and passed 15 tests.
  The walk-in scenario also checks student and organizer history, eligibility
  during and after the session, and permission to access uploaded eligibility reports.
- The full backend run started before the history and eligibility follow-up.
  `.venv/bin/python -m pytest -q --show-capture=no` passed 649 tests and skipped
  the opt-in live H5 Chromium walkthrough in 429.91 seconds. After the
  follow-up and a readability edit, all 3 walk-in feature tests passed again.

**Acceptance** — Owner review and frontend integration pending. Production
deploy, device testing, and load measurements were outside this run.
