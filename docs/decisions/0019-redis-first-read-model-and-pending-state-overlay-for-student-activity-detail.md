# ADR-0019: Redis-First Read Model and Pending-State Overlay for Student Activity Detail

## Status

Accepted

## Date

2026-04-03

## Context

The registration domain uses a hybrid write architecture:

- atomic intake can return immediate results from Redis
- durable relational state may be written later by a background worker

This creates a short consistency window where PostgreSQL can lag behind user-visible registration outcomes.

The student detail endpoint (`GET /api/activities/{activity_id}/for-student`) must provide:

- low-latency activity detail reads under high traffic
- correct registration UI state immediately after registration actions
- explicit signaling when state is pending synchronization

Without a dedicated read model strategy, students can see stale states (for example, `NOT_REGISTERED` immediately after a successful atomic registration response).

## Decision

Adopt a two-phase read model for student activity detail with a Redis pending-state overlay.

### 1) Redis-first fast path for cold user-state checks

When activity cache is warmed:

- read `activity:{id}:details` from Redis for pre-serialized activity detail
- read `activity:{id}:participants` for student receipt presence
- if no receipt exists, derive a fast `NOT_REGISTERED` response from Redis keys:
  - `activity:{id}:count`
  - `max_participants`
  - `waitlist_max`
  - registration open/close timestamps

This path avoids unnecessary DB hydration for the most common unactioned viewer state.

### 2) Authority fallback path from PostgreSQL

When cache is cold, missing, or student-specific state needs authoritative computation:

- fetch activity detail from PostgreSQL via service layer
- compute full registration status from relational records

This remains the source of truth for durable state.

### 3) Redis receipt overlay for pending synchronization

After DB status is computed, check Redis receipt (`activity:{id}:participants`):

- map Redis receipt status to student-facing user state
- if Redis user state differs from DB user state, override the response state
- set `is_pending = true` to make eventual consistency explicit to clients
- when waitlisted from Redis, derive temporary waitlist position from `ticket_number`

This preserves immediate UX correctness while acknowledging background persistence lag.

### 4) Keep action safety on overlayed state

Even when Redis state is overlayed, withdrawal/leave actions are still constrained by deadline checks from authoritative activity timing.

### 5) Cache lifecycle

- warm Redis activity cache at publish time
- support read-through warming when cache is missing for published activities
- invalidate/refresh cache on activity mutations (sessions and related detail changes)

## Consequences

### Positive

- lower read latency for student activity detail under burst traffic
- reduced DB load for common non-registered reads
- better UX consistency immediately after atomic registration or waitlist actions
- explicit pending semantics via `is_pending`

### Negative

- additional complexity in endpoint logic (dual-source read composition)
- temporary dependence on Redis receipt quality during sync windows
- risk of divergence if Redis counters/receipts drift from DB and are not reconciled

### Mitigations

- retain PostgreSQL fallback path as authority baseline
- expose pending state explicitly rather than hiding inconsistency
- continue consistency hardening work captured in ADR-0012

## Alternatives Considered

### A) Database-only read path

Rejected.

Pros:
- single source read logic

Cons:
- stale UX during worker lag
- higher DB pressure on hot endpoint

### B) Redis-only read path

Rejected.

Pros:
- fastest reads

Cons:
- weak authority guarantees for complex or edge states
- harder correctness guarantees when cache is partial or expired

### C) Remove eventual consistency from registration writes

Rejected for current stage.

Pros:
- simpler read model

Cons:
- sacrifices burst-intake latency and throughput goals that motivated atomic path

## Implementation Evidence

- `app/api/endpoints/activities.py` (Redis-first path and overlay in `get_activity_for_student`)
- `app/services/activity_service.py` (`warm_activity_cache` and cache data model)

## Related

- ADR-0007: Atomic Registration "Vending Machine" Pattern
- ADR-0011: Hybrid Activity Registration Architecture
- ADR-0012: Registration Consistency Hardening Roadmap
- Architecture: `docs/architecture/activity-registration.md`
