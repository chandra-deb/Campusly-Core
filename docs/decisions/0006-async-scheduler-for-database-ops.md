# ADR-0006: AsyncIOScheduler for Database Operations

## Status
Accepted

## Date
2025-12-26

## Context
Our application uses `asyncpg` as the database driver for PostgreSQL, which is strictly tied to the `asyncio` event loop where the connection was created. 

We initially used `BackgroundScheduler` from APScheduler, which runs jobs in a separate thread. To execute async database operations from these threaded jobs, we were creating a new event loop (`asyncio.new_event_loop()`) inside the job wrapper.

This caused a `RuntimeError` because the global `async_engine` (created on the main thread's loop) was being accessed from the new loop created in the background thread. `asyncpg` does not allow sharing connections across different event loops.

## Decision
We switched from `BackgroundScheduler` to `AsyncIOScheduler`.

`AsyncIOScheduler` is designed to run jobs directly on the main application event loop. This allows scheduled jobs to share the same execution context as the FastAPI application and, crucially, share the same database connection pool without loop affinity conflicts.

## Supersession
This ADR supersedes the scheduler runtime implementation detail in ADR-0002.

- Superseded detail: ADR-0002's use of `BackgroundScheduler`
- Current runtime: `AsyncIOScheduler` in `app/core/scheduler.py`
- Still valid from ADR-0002: using APScheduler as the in-process scheduling library for CAMS

## Consequences

### Positive
- **Fixes Crash:** Resolves the `RuntimeError: Task ... got Future ... attached to a different loop`.
- **Performance:** Jobs are I/O bound (database updates), so running them on the main loop is efficient and avoids thread overhead.
- **Simplicity:** Removed the complex wrapper code that manually managed event loops.
- **Consistency:** Aligns with the project's fully async architecture (`FastAPI` + `SQLModel` + `asyncpg`).

### Negative
- **CPU-Bound Tasks:** If we ever need to run CPU-intensive tasks (e.g., image processing) in the scheduler, they could block the main event loop and impact API latency. We would need to offload those specific tasks to a process pool or external worker (like Celery/RQ).

### Alternatives Considered
- **Scoped Sessions per Thread:** Creating a fresh engine per thread would work but is resource-intensive (new connection pool per thread) and complex to manage.
- **Sync Driver:** Using a synchronous driver (like `psycopg2`) for background jobs would work but breaks the consistent async pattern of the codebase.
