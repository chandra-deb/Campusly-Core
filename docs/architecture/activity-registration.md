# Activity Registration Architecture

## Summary

The CAMS registration subsystem uses a hybrid architecture to balance throughput and correctness:

- Redis + Lua for high-concurrency atomic intake.
- PostgreSQL transactional workflows for track-aware, approval-based, and team-based registration.
- Redis Stream worker for eventual persistence from hot path to relational storage.

This document describes the architecture as currently implemented in code.

## Why This Architecture Exists

Registration traffic is not uniform. The system must handle:

- Burst traffic for first-come-first-served signups.
- Policy-heavy workflows with approval, questionnaires, waitlist rules, and teams.

A single persistence strategy was not sufficient for both workloads. The system therefore uses mode-based routing inside one API endpoint.

## Entry Point And Mode Routing

Primary endpoint:

- `POST /api/activities/{activity_id}/register`

Routing behavior:

- No body: atomic Redis path (`register_atomic`).
- Body with `track_id`: transactional DB path (`register_with_track`).

This is one endpoint with two execution modes, not two separate endpoints.

## Core Components

- API endpoints in `app/api/endpoints/activities.py` and `app/api/endpoints/team_registration.py`.
- Registration business logic in `app/services/registration_service.py` and `app/services/team_registration_service.py`.
- Cache warm-up logic in `app/services/activity_service.py`.
- Background persistence in `app/workers/registration_worker.py`.
- Scheduled post-processing in `app/services/scheduler_service.py`.

## Runtime Architecture

```text
Client
  |
  | POST /api/activities/{id}/register
  v
API Router
  |-- Atomic mode (no body) ---------------------------> Redis Lua
  |                                                      |\
  |                                                      | \-> Receipt in participants hash
  |                                                      | \-> Event in Redis Stream
  |                                                      |
  |                                                      v
  |                                                 Immediate API response
  |
  |-- Track mode (body.track_id) -----------------------> PostgreSQL transactional path
                                                         (row locks, policy checks, direct write)

Redis Stream Worker ---> PostgreSQL durable rows (eventual for atomic mode)

Scheduler Jobs ---> waitlist expiration and priority finalization
```

## Registration Mode Matrix

| Mode | Trigger | Capacity Domain | Main Decision Engine | Persistence Timing |
|------|---------|-----------------|----------------------|--------------------|
| Atomic individual | `POST /register` with no body | Activity-level | Redis Lua script | Eventual (worker sync) |
| Track individual | `POST /register` with `track_id` | Track-level | PostgreSQL row locking | Immediate (same request) |
| Team | Team endpoints | Track-level team capacity | PostgreSQL transactions | Immediate (same request) |

## Data Model Contracts

Key relational tables:

- `activity_registrations`: final registration state, unique per `(activity_id, student_id)`.
- `registration_waitlist`: waitlist queue, unique per `(activity_id, student_id)`.
- `registration_tracks`: per-track policies and optional questionnaire schema.
- `teams` and `team_members`: team registration lifecycle and membership.

Key Redis keyspaces:

- `activity:{id}:config`
- `activity:{id}:count`
- `activity:{id}:participants`
- `activity:{id}:ticket_seq`
- stream key from settings (default family: `cams:registration:events`)

## Atomic Path (Redis-First)

1. Read activity config from Redis.
2. On cache miss, warm Redis from database.
3. Execute Lua script atomically:
   - idempotency check
   - count increment
   - capacity decision (`REGISTERED`, `WAITLIST`, or full)
   - receipt write
   - stream event append
4. Return API response immediately.
5. Worker persists event to PostgreSQL.

Benefits:

- Very low latency under burst load.
- Fair capacity assignment at Redis script execution order.

Trade-off:

- Database write is eventually consistent.

## Track And Team Paths (PostgreSQL-First)

Track-based individual registration performs:

- activity window validation
- track ownership and active checks
- questionnaire validation
- optional approval flow (`PENDING_APPROVAL`)
- direct capacity decision under DB lock (`REGISTERED` or `WAITING`)

Team mode adds:

- team creation/join/submission lifecycle
- team-level review and approval workflows
- team waitlist and team promotion behavior

## Waitlist And Promotion Strategy

Promotion trigger points:

- student withdrawal
- admin/president cancellation
- scheduled expiration and finalization jobs

Current behavior:

- individual promotion is FIFO by `joined_at`
- team promotion is attempted when no individual entry is available for the same track and team capacity fits

## Consistency Model

The system intentionally uses mixed consistency:

- Atomic mode: immediate user result from Redis + eventual relational durability.
- DB mode: immediate relational durability.

Read model mitigation:

- `GET /api/activities/{id}/for-student` can overlay DB state with fresher Redis receipt (`is_pending=true`) to reduce UX confusion during worker lag.

## Status Lifecycles

Individual registration:

- `PENDING_APPROVAL -> REGISTERED`
- `PENDING_APPROVAL -> REJECTED`
- `REGISTERED -> WITHDRAWN`
- `REGISTERED -> CANCELLED`

Waitlist:

- `WAITING -> PROMOTED`
- `WAITING -> EXPIRED`
- `WAITING -> CANCELLED`

Team:

- `FORMING -> PENDING_APPROVAL`
- `FORMING -> APPROVED`
- `FORMING -> WAITLISTED`
- `PENDING_APPROVAL -> APPROVED`
- `PENDING_APPROVAL -> REJECTED`
- `WAITLISTED -> APPROVED`

## Known Risks In Current Implementation

- Worker ACK behavior can acknowledge messages even when durable save fails.
- Scheduler-based priority finalization can drift Redis from DB unless reconciled.
- Atomic invite metadata can be lost if duplicate payload ordering is unfavorable.
- Some locking remains activity-wide where track-level locks would reduce contention.
- Team and scheduler paths have weaker automated coverage than individual flows.

## Recommended Stabilization Order

- REG-001: conditional worker ACK outcomes.
- REG-002: stream reclaim/retry/DLQ behavior.
- REG-003: post-finalization Redis reconciliation.
- REG-004: deterministic invite metadata persistence.
- REG-005 onward: track-aware atomic path and lock granularity improvements.

## Related Documents

- Feature deep dive: `docs/features/activity-registration.md`
- ADR-0007: `docs/decisions/0007-atomic-registration-vending-machine.md`
- ADR-0011: `docs/decisions/0011-hybrid-activity-registration-architecture.md`
- ADR-0012: `docs/decisions/0012-registration-consistency-hardening-roadmap.md`
