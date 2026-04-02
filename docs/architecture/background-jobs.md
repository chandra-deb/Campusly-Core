# Background Jobs and Waitlist Engine Architecture

## Summary

This document describes how CAMS executes asynchronous and time-based workflows for registration and waitlist management.

The architecture combines three mechanisms:

- APScheduler jobs for time-based transitions.
- Redis Stream worker processing for burst registration persistence.
- Fire-and-forget async tasks for transactional email delivery.

Together, these components keep API responses fast while preserving relational consistency in PostgreSQL.

## Why This Architecture Exists

Registration workflows in CAMS have mixed latency and consistency requirements:

- Some decisions must be instant for user experience under burst traffic.
- Some transitions must occur at exact clock times with no user action.
- Some side effects (email delivery) must not block API responses.
- Waitlist promotion must be race-safe and FIFO.

No single mechanism handles all of these constraints efficiently. The current design separates them by execution model.

## Execution Surfaces

| Surface | Primary Use | Main Module |
|--------|-------------|-------------|
| Time-based scheduler | Expire waitlists before lock window and finalize priority ordering | `app/core/scheduler.py`, `app/services/scheduler_service.py` |
| Event-driven worker | Persist atomic Redis registration outcomes to PostgreSQL | `app/workers/registration_worker.py`, `app/services/registration_service.py` |
| Fire-and-forget async tasks | Send verification/reset emails without request blocking | `app/services/email_service.py`, `app/services/auth_service.py` |

## High-Level Runtime

```mermaid
flowchart TD
    A[Activity publish] --> B[Schedule waitlist expiration job]
    A --> C[Schedule priority finalization job]

    D[Student registers burst path] --> E[Redis Lua decision]
    E --> F[Immediate API response]
    E --> G[Redis Stream event]
    G --> H[Registration worker]
    H --> I[save_atomic_registration]
    I --> J[(PostgreSQL)]

    K[Withdraw or cancel] --> L[_promote_from_waitlist]
    L --> J
    L --> M[Redis participant status sync]

    N[Auth request needing email] --> O[send_email_background]
    O --> P[Provider call in background task]
```

## Waitlist Data Contract

Core table: `registration_waitlist` in `app/models/registration_waitlist.py`.

Key characteristics:

- Composite foreign key to `(registration_tracks.activity_id, registration_tracks.id)` enforces track/activity consistency.
- Unique index on `(activity_id, student_id)` allows at most one waitlist row per student per activity.
- FIFO ordering depends on `joined_at` with supporting indexes:
  - `idx_waitlist_activity_joined`
  - `idx_waitlist_activity_track_joined`
- Status enum: `WAITING`, `PROMOTED`, `EXPIRED`, `CANCELLED`.

## Waitlist Lifecycle

```mermaid
stateDiagram-v2
    [*] --> WAITING: Activity/track full and waitlist enabled
    WAITING --> PROMOTED: Spot opens and promotion succeeds
    WAITING --> CANCELLED: Student leaves waitlist
    WAITING --> EXPIRED: Lockdown scheduler job runs
```

### Lifecycle Triggers

- `WAITING` creation:
  - Direct DB registration flow (`register_with_track`, `register_for_activity`).
  - Atomic worker persistence (`save_atomic_registration` when payload status is `WAITLIST`).
- `PROMOTED`:
  - `_promote_from_waitlist` called after withdrawal/cancellation.
- `CANCELLED`:
  - `leave_waitlist` standard path or fast-path persistence via worker.
- `EXPIRED`:
  - `expire_waitlist_for_activity` scheduler job.

## APScheduler Design

Scheduler instance: `AsyncIOScheduler` configured in `app/core/scheduler.py`.

Defaults:

- `coalesce=True`
- `max_instances=1`
- `misfire_grace_time=300`
- UTC timezone

The scheduler is started in FastAPI lifespan startup and stopped on shutdown in `app/main.py`.

### Job Type 1: Waitlist Expiration

- Job ID format: `waitlist_expire_{activity_id}`.
- Scheduled when an activity is published (`ActivityService.publish_activity`).
- Run time: `activity.start_date - WITHDRAWAL_LOCKDOWN_HOURS`.
- Current lock window constant: `WITHDRAWAL_LOCKDOWN_HOURS = 4`.
- Execution behavior (`expire_waitlist_for_activity`):
  - Bulk update `registration_waitlist` rows from `WAITING` to `EXPIRED` for one activity.
  - Idempotent (safe to run multiple times).

### Job Type 2: Priority Finalization

- Job ID format: `priority_finalize_{activity_id}`.
- Scheduled for published activities that define `priority_departments` and `registration_close`.
- Runs exactly at `registration_close`.
- Execution behavior (`finalize_priority_registrations`):
  - Builds a unified candidate pool from current `REGISTERED` rows and `WAITING` waitlist rows.
  - Sorts by `used_member_invite`, then department priority, then original timestamp.
  - Recomputes final `REGISTERED`, `WAITLIST`, and overflow outcomes.
  - Applies promotions, demotions, and cancellations using transactional updates.

### Startup Recovery

Because APScheduler uses in-memory job storage, jobs are rebuilt on restart by `reschedule_all_pending_expirations`:

- Re-schedules waitlist expiration for `PUBLISHED` activities with start date still beyond the lock threshold.
- Re-schedules priority finalization for `PUBLISHED` activities where:
  - `registration_close > now`
  - `json_array_length(priority_departments) > 0`

This logic is invoked during app startup in `app/main.py`.

## Waitlist Promotion Engine

Primary method: `_promote_from_waitlist` in `app/services/registration_service.py`.

Design details:

- Acquires `SELECT ... FOR UPDATE` lock on the activity row to serialize promotion with concurrent writes.
- Selects earliest `WAITING` row (`joined_at ASC`) for FIFO behavior.
- Optional `track_id` keeps promotions track-aware.
- On promote:
  - Marks waitlist row `PROMOTED` and sets `promoted_at`.
  - Creates an `ActivityRegistration` row with `REGISTERED` status.
  - Updates Redis participant receipt status to `REGISTERED`.
- If no individual waitlist row exists for the track, attempts team waitlist promotion via `TeamRegistrationService.promote_waitlisted_team_if_possible`.

## Event-Driven Atomic Registration Persistence

The atomic registration API path writes immediate state to Redis, then streams payloads to a worker for durable DB persistence.

### Flow

```mermaid
sequenceDiagram
    participant Client
    participant API
    participant RedisLua as Redis Lua Script
    participant Stream as Redis Stream
    participant Worker as Registration Worker
    participant DB as PostgreSQL

    Client->>API: POST /api/activities/{id}/register
    API->>RedisLua: Atomic capacity + receipt write
    RedisLua->>Stream: xadd payload event
    RedisLua-->>API: REGISTERED or WAITLIST
    API-->>Client: Immediate response

    Worker->>Stream: xreadgroup
    Worker->>Worker: Compare latest receipt status (race-safe remap)
    Worker->>DB: save_atomic_registration(payload)
    Worker->>Stream: xack
```

### Worker Responsibilities

In `app/workers/registration_worker.py`:

- Consumes from consumer group `registration_workers`.
- Applies check-and-mutate behavior before persistence:
  - If Redis receipt status changed (for example fast-path withdrawal), worker persists latest state.
- Calls `RegistrationService.save_atomic_registration`.
- Acknowledges stream messages and applies Redis drift correction when persistence fails.

### Persistence Outcomes

`save_atomic_registration` maps payload statuses into relational records, including:

- `REGISTERED` -> create `activity_registrations` row.
- `WAITLIST` -> create `registration_waitlist` row with `WAITING`.
- `WITHDRAWN` or `CANCELLED` -> persist audit status on registration row.
- `LEFT_WAITLIST` -> persist `registration_waitlist` row with `CANCELLED`.

The method is lock-aware and idempotency-aware (duplicate/unique conflicts treated as already-applied success).

## Non-Blocking Email Side Effects

Email workflows use `send_email_background(coro)` in `app/services/email_service.py`:

- Schedules a coroutine with `asyncio.create_task`.
- Keeps strong task references in `_background_tasks` so tasks are not garbage-collected before completion.
- Adds done-callback to log failures without breaking request flow.

Auth service uses this pattern for:

- Verification emails (`register_student`, `resend_verification_email`).
- Password reset emails (`request_password_reset`).

This keeps authentication endpoints responsive while preserving best-effort delivery and operational logs.

## Consistency and Concurrency Model

The engine intentionally mixes consistency models:

- Atomic intake: low-latency Redis-first response with eventual PostgreSQL durability.
- Track-aware registration: transactional PostgreSQL-first write in-request.
- Scheduler jobs: deterministic time-based state transitions with idempotent updates.

Concurrency safeguards:

- Row-level locking (`FOR UPDATE`) around promotion-critical sections.
- FIFO order from `joined_at` plus indexes.
- Worker-side status remapping to resolve receipt-versus-stream races.

## Known Operational Trade-Offs

- APScheduler jobs are memory-backed and require startup rehydration.
- Worker currently acknowledges every consumed stream message, while failed saves trigger local Redis compensation logic.
- Waitlist expiration currently updates status only; user notifications are planned but not yet implemented.

## Related References

- `docs/architecture/activity-registration.md`
- `docs/architecture/bootstrap-and-router-composition.md`
- `docs/features/background-jobs.md`
- `docs/decisions/0002-apscheduler-for-background-jobs.md`
- `app/services/scheduler_service.py`
- `app/services/registration_service.py`
- `app/workers/registration_worker.py`
