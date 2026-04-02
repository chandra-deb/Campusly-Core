# Why CAMS

## Why this chapter matters

Campus activity programs shape student growth, leadership, and scholarship
opportunities, but many universities still run them with fragmented tools.
When registration, attendance, and evaluation are split across paper, sheets,
and chat threads, trust breaks down and improvement becomes guesswork.

This chapter frames CAMS as a product response to that gap: a platform that
turns activity operations into a reliable, auditable, and improvable system.

## User goals and pain points

- Students want fair access to activities, clear participation records, and confidence that records are not lost.
- Presidents want to publish and run activities quickly while still enforcing transparent registration and attendance policies.
- University admins want trusted evidence for scholarship review, organization performance, and policy decisions.

Common pain points across roles:

- No centralized source of truth for activities and participation lifecycle
- Slow, manual registration handling with weak fairness guarantees
- Attendance records that are easy to dispute or hard to verify
- Time-consuming manual stamp checking for scholarship workflows
- Low visibility into what makes activities or organizations effective
- No practical path for cross-organization or cross-university benchmarking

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
- Volunteer-assisted attendance operations for high-throughput events
- Structured role and ownership boundaries for safer operations
- Flexible registration modes (team-based and role-based)
- Custom questionnaires per activity

Planned extensions align with the same lifecycle:

- Organization management workflows and internal performance tracking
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
