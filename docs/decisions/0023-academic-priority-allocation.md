# ADR 0023: Academic priority applications and final allocation

Date: 2026-11-10. Status: Accepted. Scope: backend and frontend integration contract.

Academic priority must not repeat the provisional “Registered” experience of
major priority. Existing major allocation, its Redis admission logic, member
invite tiers, scheduler job names and finalizer are preserved.

We accept applications into a separate PostgreSQL table. No seat or waitlist
position is promised until registration closes. The new academic allocator
sorts the snapshotted priority flag descending, submission time ascending, then
application ID ascending. Selected levels are a single equal-priority group;
unknown and other levels form the second group. All levels can apply.

The allocator creates confirmed registrations and bounded waitlist entries in
one transaction and records a durable completion timestamp. Confirmed seats
are never demoted by allocation or its retries. Priority configuration and the
registration deadline are fixed at publication. Normal withdrawals and explicit
president cancellations remain possible.

We evaluated:

| Approach | Decision and reason |
| --- | --- |
| Reuse major finalizer | Rejected: its provisional registration contract and tiers must remain unchanged. |
| Immediate FCFS confirmation | Rejected: later priority applicants cannot receive preference without displacing confirmed students. |
| Reserve seats for each level | Rejected: requires quota/release policy and can strand capacity. |
| Redis sorted sets with dynamic reassignment | Rejected: provisional status is still necessary; adds dual authority and recovery complexity. |
| Separate applications plus scheduled DB allocation | Selected: clear status, one transactional authority, deterministic ordering, reuse of APScheduler and existing confirmed/waitlist models. |

Every academic mutation locks the activity row. The lock serializes submission,
allocation, withdrawal, cancellation, promotion and expiry across processes.
Duplicate requests return the original application; a unique constraint is a
second defense. The registration close is checked after locking. FIFO means
database acceptance order, with an ID tie breaker, rather than network arrival
order. No first-come application cap is imposed: that would let early
nonpriority students exclude later priority students before allocation.

Date jobs give prompt results. A per-minute recovery sweep runs from startup,
retries failures, catches missed closes and expires overdue queues. Multiple
workers may invoke it safely; the DB completion marker and row lock provide
idempotency. Reads do not perform allocation. During a delay students remain
Pending and see the target close time, not a false confirmation.

Consequences: a hot activity serializes short DB transactions and pending input
storage is not bounded by seat capacity. Rate limiting/queue throughput should
be monitored before exceptionally large launches. Manual approval and member
invite boosting are explicitly incompatible with this new mode in v1, so they
cannot bypass the two equal academic tiers. None/Major retain their contracts.
Combined major/academic rules are deferred; an independent applicant snapshot
and allocator provide a place for future versioned ranking policies.
