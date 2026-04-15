# 06. Security, Consistency, and Reliability

Page estimate: 5 pages

Section owner: TBD  
Target pages: 5  
Status: Draft  
Last updated: 2026-04-03  
Dependencies: ../../architecture/rbac-and-identity.md, ../../architecture/attendance-token-security.md, ../../architecture/background-jobs.md, ../../architecture/activity-registration.md, ../../decisions/0003-mvp-attendance-anti-cheat-strategy.md, ../../decisions/0012-registration-consistency-hardening-roadmap.md, ../../decisions/0018-volunteer-totp-verification-and-shift-key-lifecycle.md

## Section Objective

Assess CAMS security controls, correctness guarantees, and operational reliability posture in a way that is transparent about strengths, current limitations, and concrete hardening priorities.

## Current Implementation Summary

CAMS security and reliability architecture is intentionally layered. Instead of relying on a single defense mechanism, the project composes multiple controls across identity, authorization, state validation, database constraints, and background processing behavior.

### Layered Posture Overview

| Layer | Primary Concern | Current Mechanism |
|---|---|---|
| Identity | who is calling | JWT auth, user type checks, verification flows |
| Authorization | what caller may do | dependency-injected role and ownership verification |
| Business-state validity | whether action is legal now | service-level state machine checks |
| Data integrity | prevent duplicates and illegal coexistence | unique constraints and FK model |
| Time-based correctness | lifecycle events beyond request timing | scheduler jobs and startup recovery |
| Eventual consistency management | Redis and PostgreSQL coherence | pending overlay and hardening roadmap |

### Security Controls Already in Place

- role and scope checks before mutation operations,
- account verification and password reset safety controls,
- anti-duplicate and anti-replay attendance protections,
- volunteer shift-scoped rotating-token checks,
- conflict-aware registration and waitlist transitions.

### Reliability Controls Already in Place

- async scheduler migration to avoid event-loop conflicts,
- startup re-scheduling of pending timed jobs,
- worker persistence flow for high-throughput registration decisions,
- explicit visibility of pending state where durable write lag exists.

## Key Technical Decisions

1. Dual-level authorization model (ADR-0009).
- Decision: separate account role from organization-scoped role.
- Why: preserve least privilege in multi-organization context.
- Effect: reduced risk of presidency privilege leakage.

2. Email verification and reset via Redis code flows (ADR-0008).
- Decision: one-time TTL codes rather than purely stateless links.
- Why: mobile-first usability and operationally clear invalidation behavior.
- Effect: better user flow with reliance on Redis availability.

3. Hybrid consistency for registration (ADR-0011, ADR-0019).
- Decision: immediate response from atomic path with durable sync and pending overlay.
- Why: preserve throughput and user responsiveness under spikes.
- Effect: explicit eventual-consistency boundary and reconciliation requirements.

4. Attendance anti-cheat baseline (ADR-0003, ADR-0017).
- Decision: multiple windows, strict validity checks, duplicate prevention, short token primary path.
- Why: improve attendance credibility without heavy privacy-invasive controls.
- Effect: strong MVP posture with room for advanced anti-fraud expansion.

5. Volunteer rotating token model (ADR-0018).
- Decision: shift-scoped secret and short interval HMAC token validation.
- Why: reduce replay and improve accountability in high-control attendance scenarios.
- Effect: better anti-proxy friction, clock-sync sensitivity to manage operationally.

6. Reliability hardening roadmap as explicit architecture work (ADR-0012).
- Decision: prioritize consistency hardening tasks before broad new features.
- Why: protect data integrity and operational confidence.
- Effect: transparent risk governance with ordered engineering backlog.

## Trade-offs and Alternatives

### Security Strictness Versus User Convenience

- Current approach favors explicit checks and guarded workflows.
- Benefit: stronger confidence in role and attendance validity.
- Cost: added flow steps (verification, scoped access rules).
- Alternative: simpler access flows with broader permissions.
- Why rejected: too risky for governance-critical domains.

### Throughput Versus Immediate Relational Durability

- Current approach uses Redis-first path for burst intake.
- Benefit: reduced registration latency during high contention.
- Cost: temporary cross-store synchronization windows.
- Alternative: DB-only synchronous writes for all registrations.
- Why rejected: poorer user experience at peak demand.

### In-Process Scheduling Versus External Job Orchestration

- Current approach keeps timed transitions in APScheduler.
- Benefit: simpler operations at current scale.
- Cost: in-memory jobstore dependence and startup rehydration requirement.
- Alternative: external durable scheduler/workflow platform.
- Why deferred: higher ops cost than current need justifies.

### Compatibility Strategy Versus Protocol Simplicity

- Current attendance token strategy supports fallback compatibility.
- Benefit: safer client migration.
- Cost: dual validation path complexity.
- Alternative: immediate deprecation of fallback path.
- Why deferred: migration disruption risk.

## Risks and Open Questions

### Security and Reliability Risk Register

| Risk | Severity | Operational Effect | Current Mitigation |
|---|---|---|---|
| worker ACK ambiguity during failure paths | High | potential silent inconsistency | ADR-0012 hardening plan |
| Redis/PostgreSQL drift after complex transitions | High | user-state and durable-state mismatch | pending overlay + reconciliation backlog |
| unsupported config combinations in priority flows | Medium-High | policy outcome confusion | MVP guardrails documented |
| missing formal SRE runbook | Medium | slower incident response standardization | architecture docs + roadmap notes |
| limited centralized reliability metrics | Medium | harder to prove operational quality to evaluators | traceability + planned metrics appendix |
| shared secret posture in some token contexts | Medium | broader blast radius if mishandled | noted in security architecture docs |

### Open Questions for Final Submission Quality

- Which reliability metrics must be presented as hard evidence (job success rate, worker lag, retry rates, latency percentiles).
- Whether evaluation requires documented incident response and on-call process maturity.
- How much threat-model formalization judges expect beyond ADR and architecture narratives.

## Security Control Matrix

| Threat/Concern | Control | Control Layer | Residual Risk |
|---|---|---|---|
| unauthorized admin operations | admin dependency + ownership checks | auth and authorization | dependency misuse in future endpoints |
| cross-organization president access | scoped org-role verification | authorization | role assignment errors if governance process weak |
| duplicate attendance marks | service duplicate checks + DB unique constraint | business logic + data integrity | minimal residual under race edge cases |
| stale/invalid attendance token use | time-bound window checks + token validation | business logic | clock and UX confusion risk |
| volunteer token replay | short rotation + grace bound + shift gating | verification logic | limited replay window remains |
| registration surge contention | Redis atomic Lua decision path | throughput consistency | eventual durable sync window |
| timed lifecycle drift | scheduler + startup rehydration | reliability ops | restart corner cases without monitoring |

## Consistency and Correctness Model

### Explicit Mixed-Consistency Design

CAMS intentionally does not force one consistency model for all workflows.

- Strong immediate consistency is used where policy/legal transitions require it.
- Eventual consistency is accepted where throughput and fairness under contention dominate.
- Client-visible pending semantics are used to reduce UX ambiguity during sync windows.

### Correctness Guardrails

1. Database invariants.
- uniqueness and foreign key constraints prevent invalid coexisting states.

2. Service-level transition checks.
- enforce legal status transitions before writes.

3. Timed enforcement.
- scheduled jobs apply lifecycle rules independent of user action timing.

4. Overlay transparency.
- student detail endpoints explicitly expose pending state instead of masking uncertainty.

### Where Correctness Is Still Maturing

- stream worker failure semantics and retry/dead-letter discipline,
- post-finalization reconciliation consistency,
- comprehensive test depth around rare cross-mode transitions.

## Reliability Improvement Priorities (Aligned to ADR-0012)

### Priority Order

1. Worker ACK contract hardening.
2. Stream reclaim, retry, and dead-letter behavior.
3. Redis reconciliation after close-time finalization.
4. Deterministic metadata persistence in edge ordering cases.
5. Additional throughput and lock-granularity optimization after correctness closure.

### Why This Order

- It addresses highest data-integrity risk first.
- It improves incident diagnosability before adding new feature complexity.
- It produces clearer reliability evidence for evaluators.

## Gap Notes

- Gap: No canonical incident-response runbook currently centralizes failure handling, escalation paths, and recovery playbooks.
- Gap: Threat-model artifacts are distributed across docs and ADRs but not consolidated into one formal threat-model document.
- Gap: A complete reliability metrics appendix is not yet present in canonical report sources.

## Source Links

- [RBAC and identity architecture](../../architecture/rbac-and-identity.md)
- [Authentication feature](../../features/authentication.md)
- [Authentication email flows](../../features/authentication-email-flows.md)
- [Attendance architecture](../../architecture/attendance.md)
- [Attendance security architecture](../../architecture/attendance-token-security.md)
- [Volunteer TOTP architecture](../../architecture/volunteer-totp-attendance.md)
- [Volunteer operations feature](../../features/volunteer-operations.md)
- [Background jobs architecture](../../architecture/background-jobs.md)
- [Registration architecture](../../architecture/activity-registration.md)
- [ADR-0003 attendance anti-cheat](../../decisions/0003-mvp-attendance-anti-cheat-strategy.md)
- [ADR-0008 verification/reset strategy](../../decisions/0008-use-redis-codes-for-email-verification-and-password-reset.md)
- [ADR-0011 hybrid registration](../../decisions/0011-hybrid-activity-registration-architecture.md)
- [ADR-0012 hardening roadmap](../../decisions/0012-registration-consistency-hardening-roadmap.md)
- [ADR-0017 attendance token strategy](../../decisions/0017-attendance-token-strategy-short-db-token-primary-with-jwt-fallback.md)
- [ADR-0018 volunteer TOTP lifecycle](../../decisions/0018-volunteer-totp-verification-and-shift-key-lifecycle.md)
- [ADR-0019 pending-state overlay](../../decisions/0019-redis-first-read-model-and-pending-state-overlay-for-student-activity-detail.md)
