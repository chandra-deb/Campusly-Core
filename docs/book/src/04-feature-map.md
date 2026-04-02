# Feature Map At A Glance

## Why this chapter matters

The journey chapters show what each role experiences. This chapter shows where
that experience is implemented and who is accountable for it.

Use this map when you need fast answers to:

- Which feature controls this behavior?
- Which role owns policy decisions versus runtime execution?
- Is the capability complete, constrained, or still planned?

## User goals and UX pain points

- Students need predictable outcomes (register, waitlist, attend) and durable
  participation history.
- Presidents need fast operational controls that still enforce fairness and
  anti-cheat rules.
- Admins need trusted, explainable summaries for organization oversight and
  scholarship decisions.

Without a coherent feature map, teams ship unevenly: users feel inconsistent
rules, unclear next steps, and low trust in participation evidence.

## User journey and key states

Across all roles, CAMS moves through a shared lifecycle:

1. Identity and access: account verified, role resolved, permissions
   enforced.
2. Organization governance: organization context and ownership boundaries
   established.
3. Activity operation: draft, published, registration open/closed,
   attendance active, completion.
4. Evidence and insight: attendance records, participation history,
   and analytics rollups available for decisions.

When an issue appears in one lifecycle stage, this map points to the primary
feature docs and the architectural decisions that shape behavior.

## How CAMS solves it (feature and API behavior)

### Current system (implemented features)

Student features:

- Activity registration and withdrawal with FIFO waitlist support
- Visibility of registered participants with timestamps
- QR-based attendance marking
- Personal activity participation history

Organizer features:

- Activity creation and publishing
- Configurable registration system (including waitlist and priority rules)
- Priority-based registration (for example, by major or eligibility)
- Attendance window configuration
- Attendance statistics and tracking
- Volunteer-based attendance operations using dynamic rotating QR (TOTP-style)

Recently implemented extensions (now baseline, not proposed):

- Team-based registration
- Role-based participation (audience, participant, volunteer)
- Configurable registration schemas per activity
- Organizer-defined questionnaires during registration
- Organization member management
- Organization-level performance tracking

### Innovation and key contributions

#### Intelligent registration system

- Hybrid model combining FIFO fairness and priority-based selection

#### Secure attendance mechanism

- QR-based attendance enhanced with time-sensitive rotating tokens (TOTP-style)
- Distributed attendance verification via assigned volunteers for scale and anti-cheat control

#### Data intelligence layer

- Participation trend analysis (for example, by major, activity type, and time)
- Attendance reliability tracking (including no-show detection)
- Activity popularity metrics
- Organization performance metrics

| Capability group | User-visible promise | What became easier | What became safer | Current constraint | Owner tags | Core feature docs | Maturity |
|---|---|---|---|---|---|---|---|
| Identity and account trust | Sign in and recover access without role confusion | One auth path for students and admins | Email verification and reset protection reduce account abuse | Email channel reliability is still an external dependency | Platform, Student | [Authentication](../../features/authentication.md), [Authentication email flows](../../features/authentication-email-flows.md), [Users and students](../../features/users-students.md) | Complete |
| Organization governance and leadership | Operations are scoped to the correct organization | Admins can assign leadership in one flow | Scoped presidency avoids global privilege bleed | Leadership handoff quality depends on timely admin updates | Admin, President | [Organizations](../../features/organizations.md), [President member management](../../features/president-member-management.md) | Complete |
| Activity setup and lifecycle control | Students see stable publish and run states | Presidents manage draft-to-publish behavior consistently | Immutable publish direction reduces accidental rollback risk | Complex event policy variants still rely on careful setup | President | [Activities](../../features/activities.md), [Activity registration behavior](../../features/activity-registration.md) | Complete |
| Registration fairness and selection | Capacity, waitlist, and approval behavior feel predictable | One student entry flow supports multiple policy modes | Atomic and transactional paths protect both speed and correctness | Priority finalization has MVP guardrails in multi-track contexts | President, Platform | [Registration](../../features/registration.md), [Activity registration behavior](../../features/activity-registration.md), [Member invite link](../../features/member-invite-link.md), [Priority registration finalization](../../features/priority-registration-finalization.md) | Complete with guardrails |
| Attendance integrity and scale | Attendance proof is trusted beyond a single static scan | Presidents and volunteers can run live attendance windows | Multi-window and short-lived token checks reduce replay and proxy abuse | Strong identity proof is improved, not absolute, in MVP conditions | President, Volunteer, Platform | [Attendance](../../features/attendance.md), [Volunteer operations](../../features/volunteer-operations.md) | Complete |
| Operational reliability and async side effects | High-load behavior stays usable during background processing | Side effects are moved off request paths where needed | Scheduler and async patterns reduce visible drift from transient spikes | Pending overlays and async paths require observability discipline | Platform | [Background jobs](../../features/background-jobs.md), [Async registration notes](../../features/async-registration.md) | Complete plus reference notes |
| Insights and institutional decisions | Admins can make decisions using platform-wide signals | KPI overview is available immediately after login | Consistent aggregation reduces ad-hoc spreadsheet decision risk | Query strategy is MVP-first and may need caching at scale | Admin | [Analytics](../../features/analytics.md) | Complete |
| Recognition outcomes | Students receive formal recognition for participation | Planned workflows will unify stamps and certificates | Planned policy model can reduce manual ambiguity | Feature scope is documented but intentionally not implemented yet | Admin, President | [Stamps and certificates](../../features/stamps-certificates.md) | Planned |

## Design trade-offs and key decisions

- **ADR-0009 (Accepted):** strict dual-model RBAC increases policy wiring
  complexity, but directly improves safety by preventing cross-organization
  privilege bleed.
- **ADR-0011 (Accepted):** hybrid registration keeps a single user entry point
  while splitting runtime behavior by policy complexity, trading simplicity for
  throughput and correctness.
- **ADR-0017 (Accepted):** short DB token primary with JWT fallback improves QR
  ergonomics and compatibility, at the cost of maintaining dual validation
  paths.
- **ADR-0010 (Accepted):** live aggregate analytics queries keep MVP data fresh
  and simple, while deferring caching complexity until real scale pressure
  appears.

## What can evolve next

- Add a per-capability acceptance checklist that links user promises to test
  suites and SLA expectations.
- Split maturity into two dimensions: behavior completeness and operational
  confidence.
- Add explicit failure-state callouts per capability so support teams can map
  incidents to expected recovery paths.
- Promote recognition workflows from planned scope to full lifecycle docs once
  policy and issuing authority rules are finalized.

## Read deeper

- [Features index](../../features/README.md)
- [Architecture overview](../../architecture/overview.md)
- [Activity registration architecture](../../architecture/activity-registration.md)
- [Attendance architecture](../../architecture/attendance.md)
- [Admin analytics architecture](../../architecture/admin-analytics.md)
- [ADR 0009: Dual-Model RBAC Architecture](../../decisions/0009-dual-model-rbac-architecture.md)
- [ADR 0011: Hybrid Activity Registration Architecture](../../decisions/0011-hybrid-activity-registration-architecture.md)
- [ADR 0017: Attendance Token Strategy](../../decisions/0017-attendance-token-strategy-short-db-token-primary-with-jwt-fallback.md)
- [ADR 0010: Admin Analytics Overview Query Strategy](../../decisions/0010-admin-analytics-overview-query-strategy.md)


## Chapter Navigation

- Previous: [Why CAMS](00-why-cams.md)
- Next: [Student Journey](01-student-journey.md)
