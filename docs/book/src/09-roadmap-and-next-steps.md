# Roadmap And Next Steps

## Why this chapter matters

A good storybook should end with a clear answer to one question: what gets better next for real users.

This chapter turns roadmap notes into a user-facing progression so students, presidents, and admins can understand what is stabilizing now, what is completing next, and what is intentionally deferred.

## User goals and UX pain points

- Students want clear completion outcomes, not just attendance logs.
- Presidents want reliable operations under load without manual cleanup.
- Admins want analytics and exports they can trust for scholarship and policy decisions.

Current friction users still feel:

- Recognition outcomes are not fully delivered yet: stamps and certificates are still planned behavior.
- Registration consistency hardening work is mostly operational and can be invisible unless surfaced in status messaging.
- Some historical planning docs can be mistaken for current contracts if not clearly separated from feature and ADR sources.

## User journey and key states

The roadmap is easiest to follow as a state progression, not a task list:

1. Stabilize trust boundaries.
2. Complete recognition outcomes.
3. Scale policy richness and institutional reporting.
4. Build a multi-university activity network.

### 1) Stabilize trust boundaries (near-term)

- Student state improves from "submitted and maybe pending" to "submitted, pending, and durably reconciled with clear status semantics."
- President state improves from "handle edge cases manually" to "edge-case behavior follows deterministic policy and job-driven reconciliation."
- Admin state improves from "dashboard is useful" to "dashboard metrics map to hardened registration and attendance contracts."

### 2) Complete recognition outcomes (next)

- Student journey extends from attendance completion to formal recognition visibility.
- President journey extends from operating sessions to issuing outcomes with clearer policy enforcement.
- Admin journey extends from activity KPIs to evidence usable for scholarship workflows.

### 3) Scale policy richness and reporting (post-MVP)

- Registration modes, team flows, and anti-cheat strength increase without fragmenting the student entry flow.
- Analytics evolve from overview metrics into exportable, decision-grade reporting.
- Performance and incentive frameworks can be introduced to evaluate organizations, activities, and participants using metrics-based scoring.
- Incentive mechanisms (awards, recognition, rankings) can reinforce participation quality, not only participation volume.

### 4) Multi-university activity network (long-term vision)

- Universities can share successful activity ideas and operational playbooks.
- Institutions can gain visibility into high-performing events and organizations.
- Cross-university benchmarking can be introduced to compare outcomes and identify improvement opportunities.
- Collaboration pathways can expand student engagement innovation beyond a single campus.

This shifts isolated systems toward a connected ecosystem for student
engagement and institutional learning.

## How CAMS solves it (feature and API behavior)

Roadmap delivery is organized in user-impact horizons.

| Horizon | What changes in behavior | UX impact |
|---|---|---|
| Near-term hardening | Registration consistency boundaries are tightened and participation history is prioritized as an MVP-visible improvement. | Students see fewer ambiguous transitions; presidents and admins spend less time reconciling mismatches. |
| Recognition completion | Stamps and certificates move from planned scope to explicit lifecycle behavior. | Students can understand completion outcomes; presidents can issue with less ambiguity. |
| Post-MVP expansion | Approval modes, rotating attendance protections, and richer analytics/reporting are added in controlled phases. | User control increases without sacrificing fairness and auditability. |
| Long-term ecosystem network | Cross-university sharing and benchmarking capabilities connect institutions beyond local activity operations. | Leaders get comparative insight and collaboration opportunities that improve engagement quality over time. |

Behavior contract rule for this roadmap: feature docs define "what users should expect," architecture docs define "how it works," and ADRs define "why we chose this path."

## Design trade-offs and key decisions

This roadmap is intentionally decision-driven rather than feature-accumulation driven.

- ADR-0011 is Accepted and keeps a single student registration entry flow while allowing policy-specific execution paths for throughput and fairness.
- ADR-0012 is Proposed and prioritizes consistency hardening before adding broad new registration features, trading short-term visible feature speed for lower operational risk.
- ADR-0017 is Accepted and uses short DB-backed attendance tokens with JWT fallback, balancing anti-cheat posture with compatibility.
- ADR-0006 is Accepted (superseding ADR-0002) and keeps scheduler behavior in the async app model for exact-time operational transitions.

Trade-off summary:

- What became easier: user-facing outcomes stay consistent even when backend flow is hybrid.
- What became safer: hardening-first sequencing reduces silent drift between Redis and PostgreSQL states.
- What remains constrained: recognition workflows and export depth still need explicit implementation and review passes.

## What can evolve next

1. Convert planned recognition docs into finalized user-state contracts with explicit issuance, verification, and failure messaging.
2. Add student-facing timeline language for pending, promoted, approved, rejected, and finalized states across all registration modes.
3. Publish reliability SLOs for registration/attendance pathways so operational quality is measurable, not assumed.
4. Tighten decision hygiene by keeping ADR status and roadmap references synchronized each iteration.
5. Add a formal Performance and Incentive Framework that evaluates organizations, activities, and participants with metrics-based scoring plus incentive mechanisms (awards, recognition, rankings) to improve engagement and activity quality.
6. Define a Multi-University Activity Network model for shared activity catalogs, benchmarking contracts, and collaboration governance between institutions.

## Expected impact

- Simplifies activity management for students and organizers.
- Improves fairness and transparency in participation outcomes.
- Enables more data-driven decision-making for universities.
- Encourages innovation through structured evaluation and incentive mechanisms.
- Provides a scalable foundation for broader institutional adoption.
- Significantly reduces time-consuming manual activity administration for authorities and organizations.

## Conclusion

CAMS is designed to move beyond a traditional activity management tool and
evolve into a data-driven student engagement platform. With a working core
system and a clear roadmap of enhancements, it has strong potential for
institutional adoption at broader scale.

## Read deeper

- [Roadmap index](../../roadmap/README.md)
- [MVP fixes and scope lock](../../roadmap/MVP_FIXES_AND_SCOPE.md)
- [Post-MVP feature planning](../../roadmap/POST_MVP_FEATURE_PLANNING.md)
- [Feature ideas backlog](../../roadmap/FEATURE_IDEAS_BACKLOG.md)
- [Attendance evolution roadmap](../../roadmap/ATTENDANCE_EVOLUTION.md)
- [Stamps and certificates feature](../../features/stamps-certificates.md)
- [Activity registration feature](../../features/activity-registration.md)
- [Analytics feature](../../features/analytics.md)
- [Architecture overview](../../architecture/overview.md)
- [Activity registration architecture](../../architecture/activity-registration.md)
- [ADR index](../../decisions/README.md)
- [ADR-0011: Hybrid registration architecture](../../decisions/0011-hybrid-activity-registration-architecture.md)
- [ADR-0012: Registration consistency hardening roadmap](../../decisions/0012-registration-consistency-hardening-roadmap.md)
- [ADR-0017: Attendance token strategy](../../decisions/0017-attendance-token-strategy-short-db-token-primary-with-jwt-fallback.md)


## Chapter Navigation

- Previous: [Decisions And Trade-Offs](08-decisions-and-tradeoffs.md)
- Next: [Feature Source Index](10-feature-source-index.md)
