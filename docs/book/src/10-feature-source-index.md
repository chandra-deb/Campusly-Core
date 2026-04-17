# Feature Source Index

## Why this chapter matters

Story chapters only stay trustworthy when readers can quickly tell which files
define current behavior and which files are context from earlier planning.

This index is the navigation layer between user-facing narrative and canonical
feature contracts.

## User goals and UX pain points

- Students want predictable outcomes when they register, attend, and review
  their participation history.
- Presidents want confidence that operational rules in docs match runtime
  controls.
- Admins need documentation they can trust when decisions affect scholarship or
  governance outcomes.

When source documents are mixed without clear policy, the user-visible result
is drift: inconsistent behavior explanations, stale assumptions, and slower
incident response.

## User journey and key states

When someone asks, "What is the truth for this behavior?" use this sequence:

1. Start from the role journey question (student, president, or admin).
2. Locate the matching canonical feature doc in the canonical matrix below.
3. Confirm architecture constraints for scaling, security, and boundaries.
4. Check ADR rationale for why trade-offs were accepted.
5. Use supporting and historical documents only as context, never as behavior
   authority.

## How CAMS solves it (feature and API behavior)

### Source-of-truth policy

- Canonical feature docs define current expected behavior and API semantics.
- Supporting references provide operational notes and guardrails but are
  non-authoritative for behavior.
- Historical implementation plans preserve context and are non-authoritative for
  current behavior.
- Architecture docs explain internals and runtime design constraints.
- ADRs explain why trade-offs were chosen.

### Canonical feature documents (authoritative)

| File | Primary user journey coverage | Policy tier | Current status |
|---|---|---|---|
| [authentication.md](../../features/authentication.md) | Login, token lifecycle, role resolution | Canonical | Active |
| [authentication-email-flows.md](../../features/authentication-email-flows.md) | Verification and recovery UX | Canonical | Active |
| [users-students.md](../../features/users-students.md) | Student identity and profile semantics | Canonical | Active |
| [organizations.md](../../features/organizations.md) | Organization ownership and governance boundaries | Canonical | Active |
| [president-member-management.md](../../features/president-member-management.md) | President delegation and member operations | Canonical | Active |
| [activities.md](../../features/activities.md) | Activity lifecycle and publishing states | Canonical | Active |
| [registration.md](../../features/registration.md) | Capacity, waitlist, and registration policies | Canonical | Active |
| [activity-registration.md](../../features/activity-registration.md) | Runtime registration behaviors by activity model | Canonical | Active |
| [member-invite-link.md](../../features/member-invite-link.md) | Invite-link registration path and constraints | Canonical | Active |
| [priority-registration-finalization.md](../../features/priority-registration-finalization.md) | Priority finalization outcome semantics | Canonical | Active |
| [attendance.md](../../features/attendance.md) | Attendance validation and anti-cheat flow | Canonical | Active |
| [volunteer-operations.md](../../features/volunteer-operations.md) | Volunteer-assisted attendance operations | Canonical | Active |
| [background-jobs.md](../../features/background-jobs.md) | Async side effects and reliability behavior | Canonical | Active |
| [analytics.md](../../features/analytics.md) | Admin KPI and reporting behavior | Canonical | Active |
| [stamps-certificates.md](../../features/stamps-certificates.md) | Recognition outcomes lifecycle | Canonical | Planned |

### Supporting references (non-authoritative)

| File | Usage policy | Policy tier |
|---|---|---|
| [async-registration.md](../../features/async-registration.md) | Supporting runtime notes for async behavior | Supporting |
| [ATTENDANCE_SYSTEM_UPDATES.md](../../features/ATTENDANCE_SYSTEM_UPDATES.md) | Change log for attendance evolution | Supporting |
| [ATTENDANCE_WINDOW_GUARDRAILS.md](../../features/ATTENDANCE_WINDOW_GUARDRAILS.md) | Guardrail details used during operational review | Supporting |
| [ATTENDANCE_WINDOW_GUARDRAILS_QUICK_REF.md](../../features/ATTENDANCE_WINDOW_GUARDRAILS_QUICK_REF.md) | Fast-reference companion for operations | Supporting |
| [ATTENDANCE_MARKING_MOBILE_API.md](../../features/ATTENDANCE_MARKING_MOBILE_API.md) | Mobile integration guidance for attendance marking | Supporting |
| [VOLUNTEER_TOTP_UPDATE.md](../../features/VOLUNTEER_TOTP_UPDATE.md) | Volunteer verification update context | Supporting |

### Historical implementation plans (non-authoritative)

| File | Usage policy | Policy tier |
|---|---|---|
| [MEMBER_INVITE_LINK_IMPLEMENTATION_PLAN.md](../../features/MEMBER_INVITE_LINK_IMPLEMENTATION_PLAN.md) | Historical context only, not canonical behavior | Historical |
| [PRIORITY_REGISTRATION_IMPLEMENTATION_PLAN.md](../../features/PRIORITY_REGISTRATION_IMPLEMENTATION_PLAN.md) | Historical context only, not canonical behavior | Historical |

## Design trade-offs and key decisions

The trade-off in this chapter is deliberate: we keep supporting and historical
documents available for learning and auditability, but we enforce canonical
first-read priority to avoid user-facing behavior drift.

Most ADRs linked below are active records that anchor currently visible
behavior. Their rationale is the source for why feature docs use strict role
boundaries, hybrid registration paths, and tokenized attendance controls.

- [ADR 0009: Dual-Model RBAC Architecture](../../decisions/0009-dual-model-rbac-architecture.md)
- [ADR 0011: Hybrid Activity Registration Architecture](../../decisions/0011-hybrid-activity-registration-architecture.md)
- [ADR 0017: Attendance Token Strategy](../../decisions/0017-attendance-token-strategy-short-db-token-primary-with-jwt-fallback.md)
- [ADR 0018: Volunteer TOTP Verification and Shift Key Lifecycle](../../decisions/0018-volunteer-totp-verification-and-shift-key-lifecycle.md)
- [ADR 0020: Priority Finalization Ranking Policy](../../decisions/0020-priority-finalization-ranking-policy-at-registration-close.md)
- [ADR 0010: Admin Analytics Overview Query Strategy](../../decisions/0010-admin-analytics-overview-query-strategy.md)

## What can evolve next

- Add per-document metadata fields for `owner`, `last validated`, and
  `production parity` to make drift detection explicit.
- Add a generated coverage view mapping each chapter section to source docs and
  integration tests.
- Promote [stamps-certificates.md](../../features/stamps-certificates.md) from
  planned to active once issuance rules and APIs are implemented.
- Add a lightweight lint rule requiring supporting and historical docs to carry
  an explicit non-authoritative banner.
- Add an archive policy for superseded plan docs to reduce accidental misuse in
  new feature work.

## Read deeper

- [Features index](../../features/README.md)
- [Architecture overview](../../architecture/overview.md)
- [Activity registration architecture](../../architecture/activity-registration.md)
- [Attendance architecture](../../architecture/attendance.md)
- [Volunteer system architecture](../../architecture/volunteer-system.md)
- [Admin analytics architecture](../../architecture/admin-analytics.md)
- [Decisions index](../../decisions/README.md)
- [ADR 0009: Dual-Model RBAC Architecture](../../decisions/0009-dual-model-rbac-architecture.md)
- [ADR 0011: Hybrid Activity Registration Architecture](../../decisions/0011-hybrid-activity-registration-architecture.md)
- [ADR 0017: Attendance Token Strategy](../../decisions/0017-attendance-token-strategy-short-db-token-primary-with-jwt-fallback.md)


## Chapter Navigation

- Previous: [Roadmap And Next Steps](09-roadmap-and-next-steps.md)
- Next: [Writing Progress Tracker](11-writing-progress-tracker.md)
