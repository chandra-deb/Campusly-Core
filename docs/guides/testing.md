# Testing CAMS

## Run the suite

Requirements: Python 3.12 or newer, uv, and a running Docker daemon. The first
database test pulls `postgres:15-alpine` if it is not already cached.

```bash
uv sync --locked
uv run --locked python -m pytest

# One file or one test
uv run --locked python -m pytest tests/test_smoke.py
uv run --locked python -m pytest -k priority_registration
```

`pytest.ini` limits discovery to `tests/`. Scripts under `scripts/` are manual
tools, some of which call deployed services or mutate data; they are not part of
the automated suite. Collection and tests that do not request database fixtures
do not start PostgreSQL.

## Why PostgreSQL instead of SQLite?

The application uses PostgreSQL JSONB, arrays, partial indexes, foreign keys, and
row locks. SQLite cannot faithfully create or exercise that schema. All automated
database tests now share one PostgreSQL setup, including profile endpoint tests
that previously created a reduced SQLite schema.

The test database lifecycle is:

1. Start a PostgreSQL 15 container on a random loopback-only port, with its data
   directory in tmpfs and no persistent volume.
2. Create a uniquely named `cams_test_<uuid>` database and run the real Alembic
   migration chain to head once per pytest process.
3. Give most tests an outer transaction. Sessions use `create_savepoint`, so
   application `commit()` and `rollback()` cannot escape test isolation.
4. Team recovery tests use independent committed connections and truncate only
   the disposable database tables between cases. Other tests roll back their outer
   transactions. At session teardown, drop the unique
   database and remove the container, even after a failing test or setup error.

Tests ignore the application `.env` and replace settings with known test
defaults. The real `DATABASE_URL` is never a fallback. The application session
maker is reconfigured in place for each test, so internal sessions used by cold
cache lookups and priority checks also use test data. `NullPool` keeps asyncpg
connections from crossing pytest event loops. FastAPI overrides are restored in
`finally` blocks.

Redis uses a fresh `fakeredis[lua]` instance per test, including real Lua execution.
Email credentials are empty and SMS is disabled. Background promotion
notifications are queued by the fixture and awaited sequentially before the
transaction closes, preventing races on its shared connection.

The team concurrency tests use committed seeds and independent PostgreSQL
connections in isolated migrated schemas. Release checks test fresh installation
and previous-head upgrades with existing data, and compare the team model/catalog
contract, including constraints, indexes, triggers, functions and sequences. Model
metadata creates only an independent reference schema for that comparison. The
suite does not measure sustained load or real Redis/network performance. Abrupt process termination (`kill -9` or host shutdown) cannot run Python
cleanup; any leftover container is identifiable by its `cams-pytest-` prefix.

## Use a dedicated PostgreSQL server

CI provides PostgreSQL as a service. Locally, this option also avoids requiring
Docker when PostgreSQL is already available:

```bash
TEST_POSTGRES_ADMIN_URL='postgresql://test_user:test_password@127.0.0.1:5432/postgres' \
  uv run --locked python -m pytest
```

Use a dedicated test server and a role with `CREATEDB` permission. The full suite
also needs `CREATEROLE` to exercise the audit-permission template with a temporary
non-owner role; that role and its schema are removed afterward. The supplied
URL is an admin connection: tests always create a new database and drop only
that database. Existing databases and tables are not reset. PostgreSQL 15 is the
version used by the local container and CI.

## Measure results

```bash
uv run --locked python -m pytest \
  --junitxml=test-results/junit.xml \
  --cov=app --cov-branch \
  --cov-report=term \
  --cov-report=xml:test-results/coverage.xml \
  --cov-report=json:test-results/coverage.json \
  --cov-report=html:test-results/htmlcov
```

JUnit records counts, failures, errors, and timing. The coverage report measures
application statements and branches, including modules with no tests. A passing
suite does not imply complete feature coverage. Reports are ignored by Git.

The CI workflow installs `uv.lock` with Python 3.12, runs against a healthy
PostgreSQL 15 service, and uploads JUnit and coverage XML as the
`backend-test-results` artifact even when tests fail. No deployment secrets or
live Redis server are required.

## Troubleshooting

- **Cannot connect to Docker:** start the Docker daemon and check `docker info`.
  Alternatively set `TEST_POSTGRES_ADMIN_URL` explicitly.
- **PostgreSQL does not become ready:** check Docker resources or the dedicated
  server URL. The fixture waits up to 30 seconds for the server to accept connections.
- **Permission denied creating a database:** grant `CREATEDB` to the test role on
  the dedicated server, or use the automatic container.
- **Feature-dependent assertion fails:** set the feature explicitly with
  `monkeypatch` in that test. Do not depend on developer `.env` values.
- **Foreign key violation:** create a real related record through a factory.
  PostgreSQL enforces references that the old SQLite setup did not enforce.
