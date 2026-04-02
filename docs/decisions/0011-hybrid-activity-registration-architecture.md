# ADR-0011: Hybrid Activity Registration Architecture

## Status
Accepted

## Date
2026-04-02

## Context
The registration domain has two conflicting workloads:

- Burst first-come-first-served traffic that needs very low latency and high concurrency.
- Policy-heavy flows that need strong transactional correctness (tracks, approval, questionnaire validation, team workflows).

A single persistence strategy created trade-offs that were too expensive in one workload or the other.

## Decision
CAMS adopts a hybrid registration architecture:

- Keep a single student entry endpoint: `POST /api/activities/{activity_id}/register`.
- Route by request shape:
  - no body -> Redis atomic path for activity-level intake
  - body with `track_id` -> PostgreSQL transactional path for track-aware policy logic
- Keep team registration on dedicated PostgreSQL-based team endpoints.
- Use Redis Stream worker persistence for atomic path durability.
- Allow `GET /api/activities/{id}/for-student` to overlay DB status with fresher Redis receipt during sync lag.

This decision complements ADR-0007 by defining when atomic registration is used and when transactional registration remains required.

## Consequences

### Positive
- Preserves low latency under burst load for simple registration.
- Preserves correctness for track/team/approval workflows.
- Keeps API contract stable with one primary registration endpoint.

### Negative
- System behavior is mode-dependent and more complex to reason about.
- Atomic mode is eventually consistent, requiring worker reliability safeguards.
- Consistency drift can occur between Redis and PostgreSQL if reconciliation is missing.

## Alternatives Considered

- All registration in PostgreSQL locks only: rejected due to burst throughput limits.
- All registration in Redis path only: rejected because approval/team/track policies need richer transactional guarantees.
- Separate endpoints per registration mode: rejected to avoid API surface fragmentation for students.

## Related

- ADR-0007: `0007-atomic-registration-vending-machine.md`
- Architecture: `../architecture/activity-registration.md`
- Feature deep dive: `../features/activity-registration.md`
