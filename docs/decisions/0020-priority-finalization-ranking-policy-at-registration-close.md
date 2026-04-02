# ADR-0020: Priority Finalization Ranking Policy at Registration Close

## Status

Accepted

## Date

2026-04-03

## Context

CAMS supports department-priority registration for selected activities. During open registration, the system preserves high-throughput intake behavior. At registration close, it must deterministically finalize who is confirmed, who remains on waitlist, and who is dropped when demand exceeds limits.

The implemented behavior is triggered and executed by scheduler-driven backend logic:

- Scheduling on publish when priority departments exist:
  - `app/services/activity_service.py:748`
- Job scheduling at `registration_close`:
  - `app/services/scheduler_service.py:187`
- Finalization execution and ranking algorithm:
  - `app/services/scheduler_service.py:280`
- Startup recovery (re-schedule pending jobs):
  - `app/services/scheduler_service.py:567`

Without a locked policy, outcomes can become inconsistent across retries, restarts, and high-contention registration periods.

## Decision

Adopt a scheduler-based, deterministic finalization policy that runs exactly at registration close for priority-enabled activities.

### 1. Scheduling Contract

1. When an activity is published and has non-empty `priority_departments` plus `registration_close`, schedule a one-shot finalization job.
2. Job id format is stable and unique per activity: `priority_finalize_{activity_id}`.
3. If the app restarts, pending finalization jobs are restored from database state.

### 2. Ranking Contract

At execution time, the system builds one combined candidate pool from:

1. all current `REGISTERED` rows, and
2. all `WAITING` waitlist entries.

The pool is sorted by this precedence (highest to lowest):

1. `used_member_invite = true`
2. student department is in `priority_departments`
3. earliest registration timestamp (FCFS within same tier)

### 3. Allocation Contract

After sorting:

1. Top `max_participants` become final `REGISTERED` set.
2. Next `waitlist_max` (or unlimited if configured) become final `WAITLIST` set when waitlist is enabled.
3. Remaining candidates are removed from active participation (`CANCELLED` or waitlist `EXPIRED`, depending on current state).

### 4. Transition Contract

The finalizer enforces explicit state transitions:

1. Waitlist -> Registered: create `ActivityRegistration` and mark waitlist row `PROMOTED`.
2. Registered -> Waitlist: remove registration row and create/update waitlist row as `WAITING`.
3. Overflow Registered -> `CANCELLED` with cancellation metadata.
4. Overflow Waitlist -> `EXPIRED`.

Timestamp preservation is required when moving between registration and waitlist so FCFS ordering remains fair inside each priority tier.

## Consequences

### Positive

- Deterministic and reproducible close-time outcomes.
- Preserves fast intake during registration window while enforcing fairness at deadline.
- Explicitly supports layered priority (`member_invite` before department priority before FCFS).
- Survives process restarts through startup re-scheduling.

### Negative

- Additional conceptual complexity: acceptance can change at close time.
- Close-time reordering can demote previously registered users.
- Current finalization updates database state but does not perform immediate Redis reconciliation inside the same flow.

### Mitigations

- Return clear status semantics in student-facing endpoints and docs for priority activities.
- Keep finalizer idempotent and deterministic.
- Track Redis/PostgreSQL consistency hardening under ADR-0012 roadmap.

## Alternatives Considered

1. Real-time priority ordering during each registration request.
   - Rejected due to increased hot-path complexity and reduced throughput.

2. Department seat reservation quotas.
   - Rejected for MVP because quota policy is harder to explain and tune.

3. Manual organizer review at close for all priority activities.
   - Rejected due to operational burden and inconsistent fairness.

## Related

- Feature plan: `docs/features/PRIORITY_REGISTRATION_IMPLEMENTATION_PLAN.md`
- ADR-0011: `0011-hybrid-activity-registration-architecture.md`
- ADR-0012: `0012-registration-consistency-hardening-roadmap.md`