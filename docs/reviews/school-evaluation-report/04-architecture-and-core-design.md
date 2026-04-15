# 04. Architecture and Core Design

Page estimate: 5 pages

Section owner: TBD  
Target pages: 5  
Status: Draft  
Last updated: 2026-04-03  
Dependencies: ../../architecture/overview.md, ../../architecture/api-design.md, ../../architecture/bootstrap-and-router-composition.md, ../../architecture/activity-registration.md, ../../architecture/attendance-token-security.md, ../../architecture/background-jobs.md, ../../architecture/admin-analytics.md

## Section Objective

Explain CAMS architecture with enough technical depth for school evaluators to assess design quality, modularity, decision rationale, and readiness under realistic campus workload patterns.

## Current Implementation Summary

CAMS is implemented as a modular monolith with layered boundaries and domain-oriented services. This architecture intentionally balances development velocity and operational clarity: it avoids premature distributed complexity while still separating concerns strongly enough for future scaling and team growth.

### Architectural Layers and Responsibilities

| Layer | Primary Responsibility | Typical Components |
|---|---|---|
| Interface/API | HTTP contracts, auth dependency wiring, response serialization | `app/api/endpoints`, `app/api/dependencies` |
| Domain services | business rules, state transitions, orchestration | `app/services/*` |
| Data model and persistence | relational entities, constraints, migrations | `app/models/*`, Alembic |
| Async infrastructure | cache/ephemeral state, scheduled jobs, background processing | Redis, APScheduler, worker |
| Platform core | config, security helpers, app bootstrap | `app/core/*`, `app/main.py` |

### Architectural Principles in Practice

1. Thin endpoint principle.
- Route handlers remain orchestration-focused and avoid embedding business rules.

2. Service ownership principle.
- Domain complexity is concentrated in services, enabling testable and reusable business logic.

3. Explicit state-transition principle.
- Registration, waitlist, team, and attendance transitions are encoded through enums and service validation.

4. Dependency-gated security principle.
- Access and ownership checks are performed before service mutation logic.

5. Mixed consistency principle.
- Throughput-critical and policy-critical operations are routed through different consistency paths with explicit contracts.

### Module Topology Snapshot

- `app/api/`
  - endpoint composition,
  - exception mapping,
  - dependency-based authorization and ownership verification.
- `app/services/`
  - activity, registration, team registration, attendance, volunteer, scheduler, auth, admin.
- `app/models/`
  - SQLModel entities for identity, governance, participation, attendance, and rewards.
- `app/core/`
  - database setup,
  - security token utilities,
  - scheduler integration,
  - application configuration.
- `app/workers/`
  - registration stream consumer for eventual persistence after atomic intake.

## Key Technical Decisions

1. Keep architecture as modular monolith at current stage.
- Decision: avoid premature microservice split.
- Why: domain is still evolving and shared transaction boundaries are common.
- Effect: faster iteration, lower ops overhead, clearer code navigation.

2. Formalize endpoint-to-service separation.
- Decision: business logic in service layer, endpoint layer remains thin.
- Why: maintainability and testability.
- Effect: consistent behavior across API surfaces and reduced logic duplication.

3. Adopt hybrid registration architecture.
- Decision: Redis atomic intake for high contention, transactional DB for policy-heavy paths.
- Why: one persistence strategy could not satisfy both throughput and policy correctness.
- Effect: improved peak responsiveness with explicit eventual-consistency handling.

4. Standardize scheduler and worker roles.
- Decision: APScheduler for timed transitions, worker for stream persistence.
- Why: separate clock-based and event-driven background responsibilities.
- Effect: clearer runtime model and easier troubleshooting boundaries.

5. Preserve compatibility in attendance token evolution.
- Decision: short token primary and JWT fallback.
- Why: operational scan simplicity without breaking older clients.
- Effect: migration-friendly but dual-path validation complexity.

6. Explicitly document hardening backlog in ADRs.
- Decision: treat reliability risks as first-class architecture work.
- Why: avoid hidden debt in cross-store consistency boundaries.
- Effect: transparent engineering governance and prioritization.

## Service Boundaries and Domain Responsibilities

| Domain Service | Core Responsibilities | Boundary Interfaces | Notes |
|---|---|---|---|
| `auth_service` | register, login, refresh, verification, reset | security helpers, Redis, email service | separates identity flow from user-facing endpoints |
| `admin_service` | organization governance, KPI overview | org and role models, aggregate queries | mostly management and analytics reads |
| `activity_service` | draft/publish lifecycle, session controls, cache warmup | activity/session tables, scheduler service | central lifecycle orchestrator |
| `registration_service` | individual registration, waitlist transitions, atomic persistence handling | Redis Lua, stream payloads, DB writes | highest concurrency sensitivity |
| `team_registration_service` | team creation/join/submit/review and team capacity logic | tracks/teams/members/registrations | track-scoped all-or-nothing semantics |
| `attendance_service` | token eligibility, mark attendance, mode validation | windows/checks/registration state | static and volunteer mode branch logic |
| `volunteer_service` | assignment, shift state, rotating token validation | session volunteers, HMAC utility, logs | anti-replay and accountability layer |
| `scheduler_service` | waitlist expiration and priority finalization scheduling/execution | APScheduler + DB session | timed state transitions and startup recovery |

Boundary strength:
- responsibilities are explicit and map cleanly to docs/ADRs.

Boundary challenge:
- cross-service orchestration requires disciplined integration testing and contract stability.

## Core Runtime Flows

### Flow A: Atomic Registration Intake (Hot Path)

1. Student submits register request without track payload.
2. Redis Lua script performs atomic decision and ticket assignment.
3. API returns immediate status to client.
4. Stream event is emitted.
5. Worker consumes event and persists durable relational records.
6. Student detail endpoint may overlay pending Redis state while durable sync completes.

Evaluation value:
- demonstrates practical high-concurrency engineering beyond CRUD-level implementation.

### Flow B: Transactional Track or Team Registration

1. Student submits track-aware registration or team workflow request.
2. Service validates track scope and policy constraints.
3. DB locks and transactional checks resolve capacity and status.
4. Durable registration/waitlist/team state commits in request path.

Evaluation value:
- demonstrates policy-correct handling where immediate consistency is required.

### Flow C: Attendance Validation and Marking

1. President configures attendance windows.
2. Student checks token eligibility.
3. Mark path validates registration, window time bounds, duplicate status, and mode-specific rules.
4. Attendance check record is inserted.
5. Volunteer mode optionally writes verifier-linked scan logs.

Evaluation value:
- combines UX simplicity with anti-cheat controls and auditability.

### Flow D: Timed State Transition Engine

1. Activity publish triggers schedule creation.
2. Waitlist expiration and priority finalization jobs run at deterministic times.
3. Startup rehydration re-schedules pending jobs after restart.

Evaluation value:
- shows mature treatment of non-request-driven lifecycle logic.

## Trade-offs and Alternatives

### Modular Monolith Versus Microservices

- Chosen: modular monolith.
- Benefits: simpler deployment, faster development loops, easier shared-transaction handling.
- Costs: eventual scaling limits and larger codebase coordination overhead.
- Alternative: split by domain services now.
- Why deferred: cost exceeds current scale benefit.

### Hybrid Consistency Versus Single Persistence Model

- Chosen: mixed Redis/DB model by workflow type.
- Benefits: better user responsiveness under burst conditions and policy-correct transactional paths.
- Costs: cross-store drift risk and harder operational reasoning.
- Alternatives: DB-only or Redis-only.
- Why not chosen: each fails one of the critical workload requirements.

### In-Process Scheduler Versus External Orchestration

- Chosen: APScheduler in app process plus startup rehydration.
- Benefits: low operational complexity and fast implementation.
- Costs: memory-backed jobstore and dependency on startup recovery logic.
- Alternative: external scheduler/workflow platform.
- Why deferred: unnecessary infrastructure overhead at current stage.

### Compatibility Paths Versus Immediate Protocol Cutover

- Chosen: attendance token fallback compatibility.
- Benefits: smoother migration and lower client disruption.
- Costs: dual-validation maintenance burden.
- Alternative: immediate one-path cutover.
- Why deferred: higher integration risk for clients in transition.

## Risks and Open Questions

### Architecture Risk Register

| Risk | Impact | Likelihood | Current Position |
|---|---|---|---|
| Redis/PostgreSQL drift in hybrid path | High | Medium | recognized and tracked via ADR-0012 |
| Scheduler recovery gaps after restart | Medium-High | Medium | mitigated by startup rescheduling logic |
| Growth pressure on live analytics queries | Medium | Medium | acceptable now, monitor for scale threshold |
| Complex state matrix regressions | High | Medium | requires stronger integration test depth |
| Dual token mode maintenance overhead | Medium | Medium | acceptable during compatibility window |

### Open Architecture Questions

- What scale thresholds will trigger migration of analytics and scheduler infrastructure.
- Whether attendance fallback token support should be sunset in a planned release cycle.
- Which observability standards (latency, worker lag, job success SLOs) must be formalized pre-production.
- How to enforce unsupported feature combinations at config-validation level rather than documentation-only guardrails.

## Gap Notes

- Gap: No centralized architecture SLO specification currently defines measurable latency/reliability targets.
- Gap: Canonical docs are strong for design rationale, but operational dashboards and runbook-level evidence are still limited.
- Gap: Rewards and advanced reporting subsystems remain outside fully implemented architecture baseline.

## Source Links

- [Architecture overview](../../architecture/overview.md)
- [API design architecture](../../architecture/api-design.md)
- [Bootstrap and router composition](../../architecture/bootstrap-and-router-composition.md)
- [Database architecture](../../architecture/database.md)
- [Registration architecture](../../architecture/activity-registration.md)
- [Team registration architecture](../../architecture/team-registration.md)
- [Attendance architecture](../../architecture/attendance.md)
- [Attendance token security](../../architecture/attendance-token-security.md)
- [Volunteer TOTP architecture](../../architecture/volunteer-totp-attendance.md)
- [Background jobs architecture](../../architecture/background-jobs.md)
- [Admin analytics architecture](../../architecture/admin-analytics.md)
- [ADR index](../../decisions/README.md)
