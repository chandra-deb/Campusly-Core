# ADR-0006: AsyncIOScheduler for Database Operations

## Status
Accepted

## Context
Our application uses `asyncpg` as the database driver for PostgreSQL, which is strictly tied to the `asyncio` event loop where the connection was created. 

We initially used `BackgroundScheduler` from APScheduler, which runs jobs in a separate thread. To execute async database operations from these threaded jobs, we were creating a new event loop (`asyncio.new_event_loop()`) inside the job wrapper.

This caused a `RuntimeError` because the global `async_engine` (created on the main thread's loop) was being accessed from the new loop created in the background thread. `asyncpg` does not allow sharing connections across different event loops.

## Decision
We switched from `BackgroundScheduler` to `AsyncIOScheduler`.

`AsyncIOScheduler` is designed to run jobs directly on the main application event loop. This allows scheduled jobs to share the same execution context as the FastAPI application and, crucially, share the same database connection pool without loop affinity conflicts.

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
