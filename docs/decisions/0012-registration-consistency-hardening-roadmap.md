# ADR-0012: Registration Consistency Hardening Roadmap

## Status
Proposed

## Date
2026-04-02

## Context
The current registration implementation is functionally rich but has reliability gaps at consistency boundaries:

- Worker acknowledgements can happen on failed durable writes.
- Pending stream messages are not reclaimed or dead-lettered.
- Priority finalization may update PostgreSQL without reconciling Redis counters/receipts.
- Member invite metadata may be lost in duplicate payload ordering.

These are operational risks, not feature gaps.

## Decision
Adopt a phased hardening roadmap before adding new registration features:

1. Worker ACK reliability contract with typed save outcomes.
2. Stream reclaim/retry/dead-letter flow for pending and poisoned messages.
3. Redis reconciliation immediately after priority finalization jobs.
4. Deterministic invite metadata persistence for atomic path.
5. Then scale improvements (track-aware atomic mode, lock granularity refactor).
6. Then contract hardening and expanded test coverage.

## Consequences

### Positive
- Reduces risk of silent message loss.
- Improves consistency between Redis and PostgreSQL.
- Gives a clear implementation order for engineering teams.
- Creates a safer foundation for throughput upgrades.

### Negative
- Adds short-term delivery overhead before new user-visible features.
- Requires additional observability and operations runbook work.

## Alternatives Considered

- Continue current architecture without hardening: rejected due to data integrity and operability risk.
- Full redesign of registration engine first: rejected as too disruptive for current MVP continuity.

## Related

- Architecture: `../architecture/activity-registration.md`
- Feature deep dive and ticket definitions: `../features/activity-registration.md`
- ADR-0011: `0011-hybrid-activity-registration-architecture.md`
