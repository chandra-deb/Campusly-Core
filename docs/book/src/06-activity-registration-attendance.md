# Activity, Registration, And Attendance Journey

## Why this chapter matters

This journey is where fairness, speed, and trust are tested at the same time.
If seat allocation feels random, status transitions feel confusing, or
attendance fails in live sessions, users stop trusting participation records.

## User goals and UX pain points

Student goals:

- Find eligible activities and understand constraints before registering.
- Get immediate, reliable registration outcomes during high-traffic openings.
- Understand whether status is final or still pending reconciliation.
- Mark attendance quickly with minimal friction and clear failure reasons.
- Leave with defensible participation evidence.

President goals:

- Publish activities with clear capacity, waitlist, and track rules.
- Run attendance windows that reduce cheating without blocking legitimate
  students.
- Resolve edge states (withdrawals, waitlist movement, closed windows)
  predictably.

Common UX pain points:

- "I clicked register, but why is my status pending?"
- "I am waitlisted; when can I be promoted?"
- "I scanned in the room, but the QR says closed/expired."
- "I scanned once; why is my session still incomplete?"

## User journey and key states

1. Activity readiness and policy setup: activity moves from draft to published
   with registration window, capacity, track policy, and session design.
2. Registration intake: student submits registration and gets immediate state
   (`REGISTERED`, `WAITING`, `PENDING_APPROVAL`, or `PENDING_PRIORITY` for
   priority-finalized activities).
3. Pending and queue transitions: temporary `is_pending` can appear while
   Redis-first outcomes synchronize to PostgreSQL; waitlist movement happens
   through withdrawals or scheduled jobs.
4. Registration close and finalization: at close time, scheduler-driven policy
   finalization settles final positions for priority-enabled activities.
5. Attendance execution: student scans time-bound windows; system validates
   token, registration, timing, and duplicates.
6. Completion evidence: per-window scans roll up into session completion and
   feed downstream stamp/certificate decisions.

User-visible edge states:

- registration full at intake,
- pending overlay after successful hot-path registration,
- waitlist promotion or expiration after close,
- QR not yet active, expired, manually closed, or already scanned.

## How CAMS solves it (feature and API behavior)

### 1) Publish-time readiness makes outcomes predictable

Before students enter the flow, presidents define:

- registration window and capacity boundaries,
- waitlist behavior,
- track-level policy (approval, questionnaire, team requirements),
- session structure for attendance windows.

This reduces "surprise rules" after students commit to registration.

### 2) Intake is fast, then reconciled safely

Student registration starts at:

- `POST /api/activities/{id}/register`

CAMS uses one endpoint with mode-based behavior:

- atomic Redis path for burst FCFS intake,
- transactional DB path for track/policy-heavy flows.

UX impact:

- students get immediate feedback under load,
- system can still support complex policy states (`PENDING_APPROVAL`,
  track/team constraints),
- reconciliation windows are explicit via `is_pending` instead of hidden
  inconsistencies.

### 3) Status reads prioritize clarity over false certainty

Student detail endpoint:

- `GET /api/activities/{id}/for-student`

Read model behavior:

- computes durable state from PostgreSQL,
- overlays fresher Redis receipt when sync lag exists,
- exposes `is_pending` so clients can communicate temporary state and action
  limits.

This prevents the "I just registered but now I look unregistered" confusion.

### 4) Priority and invite policies finalize at close time

For priority-enabled activities, intake can show `PENDING_PRIORITY` and final
seat assignment is resolved at `registration_close` by scheduled finalization.

Policy inputs include:

- member invite usage,
- department priority lists,
- FCFS ordering within each policy tier.

UX impact:

- intake remains responsive,
- final ranking is deterministic and explainable after window close.

### 5) Attendance favors anti-cheat correctness with explicit failure states

Attendance flow uses short-lived windows and strict validation:

- president creates windows per session,
- student scans tokenized QR,
- backend checks token validity, active window, timing, registration, and
  duplicates.

Key UX constraint:
session completion requires all required windows for that session, not just one
scan. This raises trust in participation evidence but can feel strict for late
arrivals.

## Design trade-offs and key decisions

- ADR-0007 (Accepted):
  Redis-first atomic allocation gives sub-second fairness under
  thundering-herd traffic, but introduces eventual consistency windows that the
  UI must explain.
- ADR-0011 (Accepted):
  hybrid architecture keeps one student-facing endpoint while routing by policy
  complexity, reducing API sprawl at the cost of higher internal mode
  complexity.
- ADR-0019 (Accepted):
  pending-state overlay prioritizes immediate user-facing correctness after
  intake and makes synchronization explicit through `is_pending`.
- ADR-0012 (Proposed):
  hardening roadmap focuses on worker ACK reliability, reconciliation, and
  retry/DLQ behavior before new features, trading short-term feature velocity
  for long-term integrity.

## What can evolve next

- Add student timeline events for transitions: registered pending sync,
  promoted from waitlist, finalization complete.
- Add proactive notifications at registration close and waitlist
  promotion/expiration.
- Expose clearer attendance recovery guidance for strict window misses.
- Add operational dashboards for finalization jobs and reconciliation health.

## Read deeper

- [Activities feature](../../features/activities.md)
- [Registration feature](../../features/registration.md)
- [Activity registration feature](../../features/activity-registration.md)
- [Member invite link feature](../../features/member-invite-link.md)
- [Priority registration finalization feature](../../features/priority-registration-finalization.md)
- [Attendance feature](../../features/attendance.md)
- [Background jobs feature](../../features/background-jobs.md)
- [Activity registration architecture](../../architecture/activity-registration.md)
- [Attendance architecture](../../architecture/attendance.md)
- [Atomic vending machine decision (ADR-0007)](../../decisions/0007-atomic-registration-vending-machine.md)
- [Hybrid registration architecture decision (ADR-0011)](../../decisions/0011-hybrid-activity-registration-architecture.md)
- [Registration hardening roadmap decision (ADR-0012)](../../decisions/0012-registration-consistency-hardening-roadmap.md)
- [Pending-state overlay decision (ADR-0019)](../../decisions/0019-redis-first-read-model-and-pending-state-overlay-for-student-activity-detail.md)


## Chapter Navigation

- Previous: [Auth And Identity Experience](05-auth-and-identity-experience.md)
- Next: [Volunteer Operations And Background Reliability](07-volunteer-and-operations.md)
