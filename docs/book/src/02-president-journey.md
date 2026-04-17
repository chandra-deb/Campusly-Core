# President Journey

## Why this chapter matters

The president journey is the operational spine of CAMS. Students experience
fairness and trust only when presidents can publish responsibly, run live
attendance safely, and delegate verification work without losing control.

This chapter focuses on the president's highest-impact responsibilities:
publish control, attendance execution, and delegation lifecycle.

## User goals and UX pain points

President goals:

- Launch activities quickly without skipping policy checks.
- Keep registration and attendance evidence trustworthy under live pressure.
- Scale operations through volunteers while preserving auditability.
- Maintain clear boundaries between routine member operations and admin-only authority.

President-facing pain points this flow addresses:

- Publish anxiety when draft completeness is unclear.
- Real-time pressure during attendance windows and student scan failures.
- Operational bottlenecks in large sessions when one person cannot verify all students.
- Risk of scope mistakes when delegation and role boundaries are weak.

## User journey and key states

1. Organization authority ready: president identity and organization scope are verified before any write operation.
2. Draft assembly and policy setup: president creates activity, adds sessions, and configures registration/stamp behavior while status remains `DRAFT`.
3. Publish gate decision: system enforces publish preconditions (for example, at least one session), and publish is one-way to avoid unstable public states.
4. Live registration and attendance operations: president manages attendance windows during active sessions and responds to timing and duplicate-scan edge cases.
5. Delegation lifecycle: president assigns session volunteers, monitors shift state, and can revoke assignment when needed.
6. Post-session operational review: president checks attendance/volunteer stats and prepares for next sessions.

Common edge states presidents feel directly:

- Publish blocked because sessions are missing.
- Attempting draft-only edits after publish.
- Attendance window closed or expired while students are still arriving.
- Duplicate or invalid scan attempts in crowded checkpoints.
- Volunteer off-shift, wrong identity payload, or token drift issues.

## How CAMS solves it (feature and API behavior)

President operations are implemented as scoped capabilities with explicit
lifecycle controls:

- Member operations and delegation boundary:
  president member APIs allow roster management for `MEMBER` and `VICE_PRESIDENT` while reserving `PRESIDENT` assignment to admin flows.
- Draft and publish control:
  activity flow enforces `DRAFT -> PUBLISHED` transition with guardrails such as required sessions and no unpublish path.
- Registration policy governance:
  presidents configure track behavior, waitlist usage, and approval logic that shape student-visible registration outcomes.
- Attendance runtime controls:
  presidents create and close attendance windows, and each student scan is validated against registration, activity window state, timing, and duplicate constraints.
- Delegated verification at scale:
  presidents assign volunteers per session; volunteer mode uses shift-bound, short-lived rotating token checks with auditable scan logs.

UX impact for operations:

- Safer publish behavior reduces accidental public-state regressions.
- Attendance incidents become actionable with clear validation reasons.
- Delegation improves throughput in large sessions without sacrificing traceability.

## Design trade-offs and key decisions

- RBAC split by global and scoped roles (ADR-0009, Accepted):
  preserves strict organization boundaries, but adds dependency and role lookup complexity.
- One-way publish model for activity lifecycle:
  improves state integrity after public release, but reduces flexibility for late structural changes.
- Short-token attendance strategy with compatibility fallback (ADR-0017,
  Accepted):
  improves scan reliability and migration safety, but keeps two validation paths in operation.
- Shift-scoped volunteer TOTP lifecycle (ADR-0018, Accepted):
  enables revocable, fast delegation for live operations, but requires tighter clock and device discipline.
- Hybrid registration architecture impact on president operations (ADR-0011,
  Accepted):
  allows both burst throughput and policy-rich flows, but increases overall operational reasoning complexity.

## What can evolve next

- Add explicit publish readiness checklist APIs for presidents before pressing
  publish.
- Add operational playbooks for attendance incident handling (for example,
  controlled grace and retry guidance).
- Add shift handover flow to support volunteer device changes safely during live
  sessions.
- Add delegation staffing recommendations using prior scan volume and session
  history.

## Read deeper

- [Organizations feature](../../features/organizations.md)
- [President member management feature](../../features/president-member-management.md)
- [Activities feature](../../features/activities.md)
- [Activity registration feature](../../features/activity-registration.md)
- [Attendance feature](../../features/attendance.md)
- [Volunteer operations feature](../../features/volunteer-operations.md)
- [RBAC and identity architecture](../../architecture/rbac-and-identity.md)
- [Volunteer system architecture](../../architecture/volunteer-system.md)
- [Attendance architecture](../../architecture/attendance.md)
- [ADR-0009 Dual-Model RBAC Architecture](../../decisions/0009-dual-model-rbac-architecture.md)
- [ADR-0017 Attendance Token Strategy](../../decisions/0017-attendance-token-strategy-short-db-token-primary-with-jwt-fallback.md)
- [ADR-0018 Volunteer TOTP Verification and Shift-Key Lifecycle](../../decisions/0018-volunteer-totp-verification-and-shift-key-lifecycle.md)
- [ADR-0011 Hybrid Activity Registration Architecture](../../decisions/0011-hybrid-activity-registration-architecture.md)


## Chapter Navigation

- Previous: [Student Journey](01-student-journey.md)
- Next: [Admin Journey](03-admin-journey.md)
