# ADR-0016: Postgres Advisory Lock for Multi-Worker Startup Init Critical Section

## Status
Accepted

## Date
2026-04-03

## Context
CAMS runs Alembic migrations before process startup in Docker-based runs.

Examples from runtime entrypoints:
- Docker image command runs: `alembic upgrade head && gunicorn app.main:app ...`
- Local override runs: `alembic upgrade head && uvicorn app.main:app ...`

At the same time, application and worker startup paths still call `init_db()`:
- FastAPI app lifespan calls `init_db()` on startup (`app/main.py`)
- Registration worker also calls `init_db()` (`app/workers/registration_worker.py`)

Important nuance: current `init_db()` does **not** execute schema DDL (`create_all`) anymore. It now wraps a small startup critical section and uses a PostgreSQL advisory lock around it.

In multi-worker deployments, each worker can enter this startup section concurrently unless coordinated.

Current implementation evidence:
- `app/core/database.py` - `init_db()`
- `app/core/database.py` - `pg_advisory_lock` / `pg_advisory_unlock`

## Decision
Keep a PostgreSQL advisory lock to serialize the startup `init_db()` critical section across workers.

Schema changes remain Alembic-owned. This lock is **not** the schema migration mechanism.

Implementation details:
1. Detect PostgreSQL with `settings.DATABASE_URL.startswith("postgresql")`.
2. Use a stable application lock key (`72418342`).
3. Acquire lock before the startup init critical section:
   - `SELECT pg_advisory_lock(:key)`
4. Execute initialization logic inside `try`.
5. Release lock in `finally`:
   - `SELECT pg_advisory_unlock(:key)`
6. Skip lock for non-PostgreSQL environments (for example SQLite in local development).

## Consequences
### Positive
- Prevents concurrent execution of the startup `init_db()` critical section across workers in PostgreSQL environments.
- Keeps coordination close to the database where contention occurs.
- Requires no additional infrastructure (no Redis lock dependency, no external coordinator).
- Uses explicit `finally` unlock for deterministic release behavior.
- Stays compatible with Alembic-first migration workflow.

### Negative
- Startup is serialized, so later workers may wait for earlier workers.
- Adds PostgreSQL-specific branching in startup path.
- Current practical impact is limited because `init_db()` no longer performs DDL.
- Can become misleading if interpreted as schema migration logic.

## Alternatives Considered
1. No lock
- Rejected as a defensive default for concurrent startup sections.

2. Redis distributed lock
- Rejected for this use case because it adds extra operational dependency for a problem local to PostgreSQL startup.

3. External one-time init job before app startup
- Useful in some platforms, but rejected as the primary mechanism because CAMS still needs safe in-app startup behavior when multiple workers boot together.

## Related
- `app/core/database.py`
- `app/main.py`
- `app/workers/registration_worker.py`
- `docs/decisions/0006-async-scheduler-for-database-ops.md`
