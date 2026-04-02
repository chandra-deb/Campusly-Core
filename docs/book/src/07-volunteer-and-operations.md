# Volunteer Operations And Background Reliability

## Why this chapter matters

Operations quality determines whether real-world sessions run smoothly under
pressure. This chapter explains how CAMS keeps volunteer-led attendance and
time-based registration transitions reliable when real rooms are crowded and
timing is tight.

## User goals and UX pain points

- Students need attendance verification that is fast in crowded sessions and
  hard to fake.
- Volunteers need clear shift boundaries so they can verify reliably without
  leaking credentials or creating replay risk.
- Presidents need operational delegation that still produces auditable,
  trustworthy attendance data.

Most user-visible reliability failures appear first as student edge states, so
operations safeguards must be explicitly mapped to those states.

## User journey and key states

1. President prepares the operation: assigns volunteers to specific sessions,
   checks assignment coverage, and confirms that windows intended for in-room
   verification use volunteer mode.
2. Volunteer starts a shift: the system verifies assignment, issues fresh
   shift secret material, and returns active windows plus server time.
3. Student scans during a live window: CAMS validates registration, window
   state, duplicate constraints, and volunteer token scope before marking
   attendance.
4. Ongoing operations under load: volunteers monitor live scan deltas, end
   shifts safely, and organizers review stats for staffing and anomaly signals.
5. Time-bound registration maintenance: background jobs close and finalize
   waitlist-sensitive states so student outcomes remain deterministic after
   cutoffs.

Common user-visible edge states in this journey:

- Registration window closed or capacity consumed.
- Waitlist movement after withdrawal or scheduled processing.
- Temporary pending state after fast registration response.
- Attendance window not open, expired, or manually closed.
- Duplicate scan attempts in the same window.

## How CAMS solves it (feature and API behavior)

- Session-scoped volunteer assignment limits verification authority to the
  session where the volunteer was explicitly assigned.
- Shift lifecycle controls issue and revoke secrets cleanly at shift start/end,
  reducing token replay exposure outside active operations.
- Volunteer token validation binds identity and context (`student_id`,
  `window_id`, interval) and accepts only current plus short backward grace.
- Attendance marking remains race-safe with duplicate protection at
  (`window_id`, `student_id`) and clear user-facing validation ordering.
- Background scheduling and worker reconciliation keep registration, waitlist,
  and pending overlays converging toward durable database truth.

### Student edge states and operational safeguards (cross-links)

This section links student-facing edge states from
[Student Journey](01-student-journey.md#user-journey-and-key-states) to the
operational controls that protect correctness.

| Student edge state | Operational safeguard | UX impact | Source links |
|---|---|---|---|
| Registration window closed or capacity fully consumed | Atomic intake and policy guards enforce hard capacity and registration-window boundaries; scheduler jobs finalize pending transitions consistently. | Students receive deterministic outcomes instead of late manual overrides. | [Registration feature](../../features/registration.md), [Activity registration architecture](../../architecture/activity-registration.md), [Background jobs feature](../../features/background-jobs.md) |
| Waitlist position changes after withdrawals or processing jobs | FIFO/track-aware promotion and close-time finalization jobs prevent ad hoc seat assignment and preserve queue integrity. | Waitlist movement is explainable and less disputable. | [Activity registration feature](../../features/activity-registration.md), [Priority finalization feature](../../features/priority-registration-finalization.md), [ADR-0011](../../decisions/0011-hybrid-activity-registration-architecture.md) |
| Temporary `is_pending` after successful registration response | Redis-first receipt overlay marks pending sync explicitly while worker and reconciliation paths converge toward durable DB state. | Students see immediate status with transparent pending semantics. | [Student Journey state model](01-student-journey.md#how-cams-solves-it-feature-and-api-behavior), [ADR-0019](../../decisions/0019-redis-first-read-model-and-pending-state-overlay-for-student-activity-detail.md), [Background jobs architecture](../../architecture/background-jobs.md) |
| Attendance window not yet open, expired, or manually closed | Window validation checks timing and active-state gates before mark; volunteer-mode windows are enforced at session scope. | Students get predictable error states instead of silent failures. | [Attendance feature](../../features/attendance.md), [Volunteer operations feature](../../features/volunteer-operations.md), [Attendance architecture](../../architecture/attendance.md) |
| Already scanned this window | Duplicate protection (`window_id`, `student_id`) plus volunteer scan logging provides anti-double-scan enforcement and audit evidence. | Students cannot accidentally or intentionally create duplicate attendance records. | [Attendance feature](../../features/attendance.md), [Volunteer operations feature](../../features/volunteer-operations.md), [Volunteer system architecture](../../architecture/volunteer-system.md) |

## Design trade-offs and key decisions

Volunteer operations are intentionally strict in exchange for stronger
operational trust:

- Volunteer token rotation improves anti-replay posture but requires stricter
  clock discipline and clearer failure messaging to avoid confusing volunteers
  and students.
- Background consistency jobs reduce manual correction but introduce eventual
  transition windows that must be communicated in student UI.
- Delegated operations scale attendance handling, but auditability must remain
  strong to preserve trust in scholarship-facing evidence.

Key decision context:

- ADR-0018 (Accepted) chooses shift-scoped TOTP-style verification with per-
  shift key lifecycle so revocation is immediate when a shift ends.
- ADR-0011 (Accepted) keeps hybrid registration paths so burst traffic can stay
  responsive while policy-critical transitions remain transactionally safe.
- ADR-0002 (Superseded by ADR-0006) established APScheduler selection, while
  ADR-0006 moved runtime scheduling to AsyncIOScheduler for async DB safety.

## What can evolve next

- Add direct in-app "why this failed" mappings from scan errors to operational
  safeguards and support actions.
- Expose a student-friendly waitlist timeline so queue movement events are
  visible, not inferred.
- Add reliability SLO callouts for volunteer operations (token acceptance,
  duplicate rejection rate, shift health).
- Add explicit shift handover UX so device changes are controlled and visible
  without forcing ad hoc workaround behavior.

## Read deeper

- [Volunteer operations feature](../../features/volunteer-operations.md)
- [Volunteer TOTP update guide](../../features/VOLUNTEER_TOTP_UPDATE.md)
- [Background jobs feature](../../features/background-jobs.md)
- [Async registration reference](../../features/async-registration.md)
- [Volunteer system architecture](../../architecture/volunteer-system.md)
- [Background jobs architecture](../../architecture/background-jobs.md)
- [Volunteer TOTP attendance architecture](../../architecture/volunteer-totp-attendance.md)
- [APScheduler decision (ADR-0002)](../../decisions/0002-apscheduler-for-background-jobs.md)
- [Async scheduler runtime decision (ADR-0006)](../../decisions/0006-async-scheduler-for-database-ops.md)
- [Volunteer TOTP decision](../../decisions/0018-volunteer-totp-verification-and-shift-key-lifecycle.md)


## Chapter Navigation

- Previous: [Activity, Registration, And Attendance Journey](06-activity-registration-attendance.md)
- Next: [Decisions And Trade-Offs](08-decisions-and-tradeoffs.md)
