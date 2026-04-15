# Technical Docs Reading Guide

This guide is to help quickly understand CAMS and navigate the right source documents without confusion.

## Why this guide exists

Your goal is to explain the system clearly across product, engineering, and operations audiences.

Use this guide to answer three core questions in order:

1. What users experience
2. How the system implements that experience
3. Why the design was chosen

## Source-of-truth order

Always read in this order when validating behavior:

1. Storybook narrative for context and user flow: [book/src/SUMMARY.md](../book/src/SUMMARY.md)
2. Canonical feature behavior contracts: [features/README.md](../features/README.md)
3. Implementation and runtime constraints: [architecture/README.md](../architecture/README.md)
4. Decision rationale and trade-offs: [decisions/README.md](../decisions/README.md)

Important policy:

- Canonical behavior comes from files listed as Canonical in [book/src/10-feature-source-index.md](../book/src/10-feature-source-index.md).
- Supporting and historical files in features are context only and must not override canonical behavior.

## Fast onboarding path (30 to 45 minutes)

1. Read system intent and scope:
   [book/src/SUMMARY.md](../book/src/SUMMARY.md),
   [book/src/00-why-cams.md](../book/src/00-why-cams.md)
2. Read capability map and ownership:
   [book/src/04-feature-map.md](../book/src/04-feature-map.md)
3. Read role journeys:
   [book/src/01-student-journey.md](../book/src/01-student-journey.md),
   [book/src/02-president-journey.md](../book/src/02-president-journey.md),
   [book/src/03-admin-journey.md](../book/src/03-admin-journey.md)
4. Read the most important cross-cutting journey:
   [book/src/06-activity-registration-attendance.md](../book/src/06-activity-registration-attendance.md)
5. Read decision summary:
   [book/src/08-decisions-and-tradeoffs.md](../book/src/08-decisions-and-tradeoffs.md)

## Deep technical path (2 to 3 hours)

After the fast path, follow this module order.

### 1) Identity, access, and trust boundaries

- Features: [features/authentication.md](../features/authentication.md), [features/authentication-email-flows.md](../features/authentication-email-flows.md), [features/users-students.md](../features/users-students.md)
- Architecture: [architecture/rbac-and-identity.md](../architecture/rbac-and-identity.md)
- ADRs: [decisions/0009-dual-model-rbac-architecture.md](../decisions/0009-dual-model-rbac-architecture.md), [decisions/0014-jwt-student-claim-fast-path-for-high-traffic-endpoints.md](../decisions/0014-jwt-student-claim-fast-path-for-high-traffic-endpoints.md)

### 2) Activity lifecycle and registration fairness

- Features: [features/activities.md](../features/activities.md), [features/registration.md](../features/registration.md), [features/activity-registration.md](../features/activity-registration.md), [features/member-invite-link.md](../features/member-invite-link.md), [features/priority-registration-finalization.md](../features/priority-registration-finalization.md)
- Architecture: [architecture/activity-registration.md](../architecture/activity-registration.md), [architecture/team-registration.md](../architecture/team-registration.md)
- ADRs: [decisions/0007-atomic-registration-vending-machine.md](../decisions/0007-atomic-registration-vending-machine.md), [decisions/0011-hybrid-activity-registration-architecture.md](../decisions/0011-hybrid-activity-registration-architecture.md), [decisions/0012-registration-consistency-hardening-roadmap.md](../decisions/0012-registration-consistency-hardening-roadmap.md), [decisions/0013-team-registration-architecture-and-capacity-semantics.md](../decisions/0013-team-registration-architecture-and-capacity-semantics.md), [decisions/0019-redis-first-read-model-and-pending-state-overlay-for-student-activity-detail.md](../decisions/0019-redis-first-read-model-and-pending-state-overlay-for-student-activity-detail.md), [decisions/0020-priority-finalization-ranking-policy-at-registration-close.md](../decisions/0020-priority-finalization-ranking-policy-at-registration-close.md)

### 3) Attendance integrity and volunteer operations

- Features: [features/attendance.md](../features/attendance.md), [features/volunteer-operations.md](../features/volunteer-operations.md)
- Architecture: [architecture/attendance.md](../architecture/attendance.md), [architecture/attendance-token-security.md](../architecture/attendance-token-security.md), [architecture/volunteer-system.md](../architecture/volunteer-system.md), [architecture/volunteer-totp-attendance.md](../architecture/volunteer-totp-attendance.md)
- ADRs: [decisions/0003-mvp-attendance-anti-cheat-strategy.md](../decisions/0003-mvp-attendance-anti-cheat-strategy.md), [decisions/0017-attendance-token-strategy-short-db-token-primary-with-jwt-fallback.md](../decisions/0017-attendance-token-strategy-short-db-token-primary-with-jwt-fallback.md), [decisions/0018-volunteer-totp-verification-and-shift-key-lifecycle.md](../decisions/0018-volunteer-totp-verification-and-shift-key-lifecycle.md)

### 4) Background reliability and analytics visibility

- Features: [features/background-jobs.md](../features/background-jobs.md), [features/analytics.md](../features/analytics.md)
- Architecture: [architecture/background-jobs.md](../architecture/background-jobs.md), [architecture/admin-analytics.md](../architecture/admin-analytics.md)
- ADRs: [decisions/0006-async-scheduler-for-database-ops.md](../decisions/0006-async-scheduler-for-database-ops.md), [decisions/0010-admin-analytics-overview-query-strategy.md](../decisions/0010-admin-analytics-overview-query-strategy.md), [decisions/0016-postgres-advisory-lock-for-multi-worker-startup-init-critical-section.md](../decisions/0016-postgres-advisory-lock-for-multi-worker-startup-init-critical-section.md)

## Question-to-document routing

Use this whenever someone asks a system question.

| Question type | Start here | Then validate in | Finally justify with |
|---|---|---|---|
| What should users see or do? | Story chapter in [book/src/SUMMARY.md](../book/src/SUMMARY.md) | Canonical file in [features/README.md](../features/README.md) | Relevant ADR in [decisions/README.md](../decisions/README.md) |
| Why did this status transition happen? | Journey chapter in [book/src/06-activity-registration-attendance.md](../book/src/06-activity-registration-attendance.md) | Registration and attendance files in [features/README.md](../features/README.md) | ADRs 0011, 0017, 0019, 0020 |
| Why this architecture pattern? | Feature behavior first | Matching file in [architecture/README.md](../architecture/README.md) | Matching ADR record |
| Which document is authoritative? | [book/src/10-feature-source-index.md](../book/src/10-feature-source-index.md) | [features/README.md](../features/README.md) canonical table | ADR if trade-off needs explanation |

## Suggested weekly operating routine

1. Re-read [book/src/04-feature-map.md](../book/src/04-feature-map.md) to keep capability context fresh.
2. Check new ADR entries in [decisions/README.md](../decisions/README.md).
3. Verify feature status changes in [features/README.md](../features/README.md).
4. Reconcile architecture updates in [architecture/README.md](../architecture/README.md).
5. Track planned versus implemented scope in [book/src/09-roadmap-and-next-steps.md](../book/src/09-roadmap-and-next-steps.md).

## Communication template for stakeholder sync

Use this format in demos and reviews:

1. User journey impact: what changed for Student, President, or Admin
2. Behavior contract: canonical feature file and expected states
3. Runtime design: architecture file and system boundary details
4. Decision rationale: ADR number and trade-off summary
5. Open risk: known constraint, guardrail, or planned hardening item

If two documents appear to conflict, treat canonical feature docs as behavior authority and use architecture plus ADR docs to resolve interpretation.