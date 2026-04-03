# Why CAMS

## Why this chapter matters

Campus activity programs shape student growth, leadership, and scholarship
opportunities. Universities regularly organize these activities through many
student organizations, but operations are often fragmented across manual
coordination, spreadsheets, chat threads, and isolated systems. This creates
avoidable friction in registration, attendance tracking, and performance
evaluation, while weakening trust in outcomes.

This chapter frames CAMS as the product response: a centralized, scalable
Activity Management System that streamlines planning and execution, protects
fair participation, and provides data-driven insights for continuous
improvement. The goal is not only faster operations, but reliable, auditable
evidence for students, presidents, and university administrators.

## Problem statement

Current activity management in universities faces several persistent challenges:

- Lack of a centralized system for managing activities and participants
- Inefficient registration processes with no fairness guarantees
- Manual or unreliable attendance tracking
- No structured way to evaluate participation and engagement
- Limited visibility into organizational and activity performance
- Very inefficient stamp-checking workflows for scholarship evaluation by authorities
- Students sometimes lose activity cards and, with them, proof of participation
- No practical mechanism for cross-organization or cross-university learning
- Weak performance evaluation loops, making it harder for university authorities to identify problems and improve activity design

Together, these issues reduce trust, increase administrative overhead, and
limit continuous improvement in campus activity programs.

## Objectives

The main objectives of this project are:

- To design and implement a centralized activity management platform
- To ensure fair and configurable registration mechanisms
- To provide secure and scalable attendance tracking
- To enable data-driven insights for students, organizations, and authorities
- To build a foundation for future multi-university collaboration and benchmarking

These objectives convert the problem statement into clear product and
architecture priorities for CAMS.

## User journey and key states

From a user perspective, the lifecycle is simple but high-risk if unmanaged:

1. Discover and decide: students review activity details and eligibility.
2. Register and wait: students move through configured registration states
   including waitlist and priority outcomes.
3. Attend and verify: attendance is captured through time-bound QR flows,
   potentially across multiple checkpoints.
4. Complete and evaluate: participation contributes to stamps, certificates,
   and analytics used by organizers and administrators.
5. Review and improve: admins and leaders analyze outcomes and refine policy.

Without strong system states, users feel friction at every step: confusion
about registration fairness, uncertainty about attendance validity, and delayed
or missing proof of participation.

## How CAMS solves it (feature and API behavior)

CAMS provides a centralized activity lifecycle with role-aware behavior:

- Student experience:
  registration and withdrawal, FIFO waitlist handling, participant visibility,
  QR attendance, and personal participation history.
- Organizer experience:
  activity drafting and publishing, configurable registration constraints,
  priority rules, attendance window setup, and attendance statistics.
- Admin experience:
  organization governance and analytics-ready participation evidence.

Security and reliability are built into behavior, not added later:

- Dynamic attendance token strategy for anti-cheat and scale support
- Volunteer-assisted attendance operations for high-throughput events and anti-cheat control
- Structured role and ownership boundaries for safer operations
- Flexible registration modes (individual, team-based, and role-based participation)
- Mode-aware questionnaires per activity and track for selection, evaluation, and filtering

Implemented extensions in the current system include:

- Organization management workflows with president-scoped member operations
- Internal performance tracking signals from attendance and volunteer analytics

Longer-term optional scope includes:

- Optional learning materials and light assessment support

## Design trade-offs and key decisions

Major product and architecture decisions prioritize fairness, trust, and
operational scale:

- Hybrid registration policy balances strict FIFO fairness with business-aware
  priority rules when needed.
- Attendance tokens are short-lived and verification-aware to reduce replay and
  proxy-attendance abuse while keeping flows usable on mobile.
- RBAC and ownership boundaries reduce accidental privilege bleed between
  student, president, and admin contexts.
- Analytics strategy emphasizes actionable summaries for university decisions,
  not raw data dumps that increase manual interpretation overhead.

These trade-offs intentionally favor auditable behavior over ad hoc speed.

## What can evolve next

After core maturity, CAMS can expand into:

- Incentive and scoring frameworks for organizations and participants
- Comparative benchmarking across departments and institutions
- Cross-university activity sharing and collaboration models
- Deeper observability and reliability maturity across services

The long-term vision is not only activity management, but a connected
engagement intelligence layer for universities.

For roadmap-level outcomes, see [Expected impact](09-roadmap-and-next-steps.md#expected-impact) and [Conclusion](09-roadmap-and-next-steps.md#conclusion).

## Read deeper

- [Features overview](../../features/README.md)
- [Registration behavior](../../features/activity-registration.md)
- [Attendance behavior](../../features/attendance.md)
- [Analytics behavior](../../features/analytics.md)
- [System overview](../../architecture/overview.md)
- [Activity registration architecture](../../architecture/activity-registration.md)
- [Attendance architecture](../../architecture/attendance.md)
- [ADR 0009: Dual-Model RBAC Architecture](../../decisions/0009-dual-model-rbac-architecture.md)
- [ADR 0011: Hybrid Activity Registration Architecture](../../decisions/0011-hybrid-activity-registration-architecture.md)
- [ADR 0017: Attendance Token Strategy](../../decisions/0017-attendance-token-strategy-short-db-token-primary-with-jwt-fallback.md)
- [ADR 0010: Admin Analytics Query Strategy](../../decisions/0010-admin-analytics-overview-query-strategy.md)


## Chapter Navigation

- Previous: [Welcome](README.md)
- Next: [Feature Map At A Glance](04-feature-map.md)
