# Application Bootstrap and Router Composition Architecture

## Summary

This document describes how CAMS boots the FastAPI application and how endpoint routers are composed into the final API surface.

The two source files that define this behavior are:

- `app/main.py` for application lifecycle, middleware, exception handlers, and root router mounting.
- `app/api/routes.py` for API router aggregation and domain router wiring.

This architecture defines the runtime boundary between framework concerns and domain concerns.

## Why This Architecture Exists

CAMS needs consistent startup behavior for stateful infrastructure (database, Redis, scheduler) and a predictable API namespace for multiple domains.

This architecture provides:

- A single startup and shutdown pipeline through FastAPI lifespan.
- A single API aggregation point where all domain routers are mounted.
- Clear separation between domain route handlers and framework bootstrapping.
- Stable OpenAPI grouping through centralized tag metadata.

## Execution Surfaces

| Surface | Responsibility | Source |
|---------|----------------|--------|
| App lifecycle | Startup and shutdown orchestration | `app/main.py` |
| Framework composition | Exception handlers, CORS, top-level router mount | `app/main.py` |
| API composition | Domain router include order and prefixes | `app/api/routes.py` |
| Scheduler rehydration | Restore pending time-based jobs on restart | `app/services/scheduler_service.py` |

## Bootstrap Lifecycle

### Startup sequence

The startup sequence is executed in the lifespan context manager.

1. Initialize database engine and schema readiness (`init_db`).
2. Create Redis client (`redis.from_url`) for runtime cache and streams.
3. Start APScheduler.
4. Re-schedule pending waitlist expiration jobs from persisted activity state.

Order matters:

- Scheduler starts before rehydration so restored jobs can be registered immediately.
- Rehydration runs after DB initialization because it queries activity state.

### Shutdown sequence

On shutdown, the application executes:

1. `scheduler.shutdown(wait=False)` to stop new scheduled executions.
2. `close_db()` to close SQLAlchemy connections.
3. `r.close()` to close Redis client.

This order prioritizes stopping background execution before tearing down shared infrastructure.

### Lifecycle diagram

```mermaid
sequenceDiagram
    participant ASGI as ASGI Server
    participant APP as FastAPI Lifespan
    participant DB as Database Layer
    participant Redis as Redis
    participant Sched as APScheduler
    participant Jobs as SchedulerService

    ASGI->>APP: startup
    APP->>DB: init_db()
    APP->>Redis: redis.from_url(...)
    APP->>Sched: scheduler.start()
    APP->>Jobs: reschedule_all_pending_expirations(session)
    APP-->>ASGI: app ready

    ASGI->>APP: shutdown
    APP->>Sched: scheduler.shutdown(wait=False)
    APP->>DB: close_db()
    APP->>Redis: r.close()
    APP-->>ASGI: shutdown complete
```

## FastAPI Application Composition

`app/main.py` composes the framework boundary in this order:

1. Construct `FastAPI(...)` with title/version/description, `lifespan`, and centralized `openapi_tags`.
2. Register custom exception handlers for domain exceptions and selected DB/runtime exceptions.
3. Attach `CORSMiddleware` using configuration from settings.
4. Mount aggregated API router under `/api`.
5. Expose root health endpoint at `/`.

### Exception translation boundary

Service-layer exceptions are converted at the API boundary by registered handlers.

| Exception type | Handler registration |
|----------------|----------------------|
| `ValidationError` | `validation_exception_handler` |
| `NotFoundError` | `not_found_exception_handler` |
| `AuthorizationError` | `authorization_exception_handler` |
| `AuthenticationError` | `authentication_exception_handler` |
| `ConflictError` | `conflict_exception_handler` |
| `LookupError` | `sqlalchemy_enum_lookup_handler` |
| `sqlalchemy.exc.DBAPIError` | `database_error_handler` |

This keeps endpoint functions thin and preserves domain error semantics.

## Router Composition Model

`app/api/routes.py` is the single aggregation module for domain routers.

### Mounting pattern

- `main.py` mounts `api_router` once at `/api`.
- `routes.py` includes domain routers with optional per-domain prefixes.
- Some routers define internal prefixes, while others rely on include-time prefixes.

### Router map

| Router source | Router prefix in module | Include prefix | Final path base |
|---------------|-------------------------|----------------|-----------------|
| `auth.router` | `/auth` | none | `/api/auth/*` |
| `admin.router` | none | `/admin` | `/api/admin/*` |
| `president.router` | none | `/president` | `/api/president/*` |
| `activities.router` | none | `/activities` | `/api/activities/*` |
| `team_registration.router` | none | `/activities` | `/api/activities/{activity_id}/teams/*` |
| `attendance.router` | none | `/attendance` | `/api/attendance/*` |
| `volunteer.router` | `/sessions` | none | `/api/sessions/*` |
| `volunteer.student_search_router` | none | none | `/api/students/search` |
| `volunteer.activity_router` | `/activities` | none | `/api/activities/{activity_id}/volunteers/*` |
| `student.router` | `/me` | none | `/api/me/*` |

### Namespace properties

- Domain endpoints remain grouped by top-level prefixes (`/api/auth`, `/api/admin`, `/api/activities`, `/api/attendance`, `/api/me`).
- Team registration is intentionally co-located under `/api/activities/{activity_id}`.
- Volunteer APIs are intentionally split between session-scoped endpoints (`/api/sessions/...`) and activity summary endpoints (`/api/activities/.../volunteers/...`).

## OpenAPI Tag Strategy

OpenAPI grouping is coordinated from two places:

- `openapi_tags` in `main.py` defines tag descriptions and ordering.
- Router decorators and include calls assign tags to operations.

This gives predictable API documentation structure while keeping route ownership in domain modules.

## Extension Guidelines

When adding a new API domain:

1. Create a router module in `app/api/endpoints`.
2. Choose one prefix owner model and keep it consistent:
   - prefix declared in router module, or
   - prefix declared in `include_router(...)`.
3. Register the router once in `app/api/routes.py`.
4. Ensure tag names align with `openapi_tags` in `app/main.py`.
5. Keep domain business logic in services; routers remain transport adapters.

## Operational Notes

- Scheduler jobs are in-memory and must be rehydrated on startup.
- Lifecycle code currently uses a global Redis client in `main.py` for app-scope reuse.
- Router aggregation is explicit and static, which improves clarity but requires manual updates for new domains.

## Related References

- `docs/architecture/background-jobs.md`
- `docs/architecture/api-design.md`
- `docs/architecture/overview.md`
- `app/main.py`
- `app/api/routes.py`
