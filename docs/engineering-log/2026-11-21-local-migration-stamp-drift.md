# Local dev migration stamp drift — 2026-11-21

Date / milestone / ticket: 2026-11-21 / M1 (persistent chat DB migrations) / local dev environment only.

Goal and hypothesis: explain why `docker compose up` fails locally with a worker "Migration safety check failed" loop and a backend `DuplicateColumnError`, while staging is healthy. Hypothesis: local `alembic_version` stamp and physical schema are out of sync.

State before change (commit / environment): local Compose stack (`cams-dev`), `cams-dev_postgres_data` volume. `alembic_version = c9d4e7a1b2f3`. Schema already contained all `e81f0ac2d903` and `f271a6c84e90` objects. Repo head is `b5e9f2a4c7d1`.

What I changed: no repository code or migration files. Advanced only the local dev database stamp with `alembic stamp f271a6c84e90`, then ran `python -m app.migrations upgrade` (applied `b5e9f2a4c7d1`) via the backend service, then restarted worker and ran `python -m app.migrations verify`.

Observed behavior (logs or evidence, redacted):
- worker: `Database is at ('c9d4e7a1b2f3',), expected b5e9f2a4c7d1` from `check_database(require_head=True)` in `app/migrations.py`.
- backend: `ALTER TABLE activities ADD COLUMN registration_mode ...` → `asyncpg.exceptions.DuplicateColumnError` in `e81f0ac2d903`.
- After fix: `Database revision: b5e9f2a4c7d1; image head: b5e9f2a4c7d1`; backend, db, redis and worker all `Up`; 4 team rows and 22 audit events preserved; split activity triggers and hardened `btrim(reason, E' \t\n\r')` constraint present.

Failures / root cause / alternative explanations:
- Root cause: the `alembic_version` marker was rewound/overwritten to `c9d4e7a1b2f3` while the schema stayed at `f271a6c84e90`. Likely a manual `alembic stamp`, an edit to the version table, or a volume restored/seeded with a stale marker. A real `alembic downgrade` cannot produce this state because both `e81f0ac2d903` and `f271a6c84e90` have downgrade guards and team history exists (4 teams, 22 events).
- Staging is unaffected because its stamp and schema are both at head `b5e9f2a4c7d1`.
- Note / doc inconsistency (not a functional bug): `b5e9f2a4c7d1`'s docstring says released Alembic files are immutable, but the current `e81f0ac2d903` file already contains the hardened SQL that `b5e9f2a4c7d1` says it is adding. Both fresh installs and old deployed DBs still converge correctly, so no migration file was changed.

How I verified the fix: `python -m app.migrations verify` passed; direct SQL confirmed version `b5e9f2a4c7d1`, hardened triggers/functions/constraint, and unchanged row counts; `docker compose ps` shows all four services running. Repo's chain test `tests/test_teams/test_migration.py` was identified as the catalog-equivalence check for future regressions but was not run in this session.

Before/after measurements (if any): none. This is a local environment repair, not a benchmark.

Diagram updated (path): none; no architecture change.

What remains unknown: the exact command/human action that rewound the local stamp. No evidence it affected staging or any other environment.

Next smallest test: run `pytest tests/test_teams/test_migration.py` against a disposable Postgres URL to reconfirm fresh-head and previous-head-with-history paths still converge at `b5e9f2a4c7d1`.
