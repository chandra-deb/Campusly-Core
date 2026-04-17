# 05. Data Model and API Contract

Page estimate: 5 pages

Section owner: TBD  
Target pages: 5  
Status: Draft  
Last updated: 2026-04-03  
Dependencies: ../../architecture/database.md, ../../architecture/diagrams/erd.md, ../../api/openapi.yaml, ../../api/registration.md, ../../api/attendance.md, ../../api/auth.md, ../../api/organizations.md

## Section Objective

Provide an evaluator-ready explanation of CAMS data modeling and API contract strategy, emphasizing integrity guarantees, policy expressiveness, and integration stability.

## Current Implementation Summary

CAMS uses a relational model centered on identity, governance, activities, attendance, and registration policy control. The model is intentionally normalized where auditability and rule integrity matter most, while selectively using JSON/JSONB fields where policy flexibility is needed (for example questionnaire schemas and priority lists).

The API surface mirrors this model through domain-aligned endpoints and explicit status contracts, supported by OpenAPI for machine-readable validation and markdown references for workflow semantics.

### Data Model Posture at a Glance

| Modeling Priority | Current Approach | Why It Matters for Evaluation |
|---|---|---|
| Integrity | unique constraints and foreign keys for key identities | reduces ambiguous participation records |
| Policy flexibility | track/team and questionnaire schemas in relational + JSON fields | supports diverse activity formats |
| Queryability | targeted indexes on high-frequency filters | protects operational response times |
| State clarity | enum-based lifecycle statuses | improves correctness and reviewability |
| Auditability | role assignment and attendance log structures | supports institutional verification use cases |

### API Contract Posture at a Glance

| Contract Priority | Current Approach |
|---|---|
| Discoverability | OpenAPI + domain API documentation |
| Role safety | dependency-based authorization per route group |
| State transparency | explicit status fields including pending/priority semantics |
| Error consistency | domain exception mapping to clear HTTP status families |
| Client alignment | dedicated references for mobile-facing integration paths |

## Key Technical Decisions

1. Separate identity from student profile data.
- Decision: one-to-one split between `users` and `students`.
- Why: keep authentication concerns and campus profile concerns decoupled.
- Effect: cleaner lifecycle handling for admins, students, and future profile evolution.

2. Represent scoped authority as relational records.
- Decision: use `organization_roles` for context-specific leadership.
- Why: preserve organization-level permission boundaries and role history.
- Effect: clear authorization queries and safer multi-organization governance.

3. Split registration into multiple cooperating entities.
- Decision: use tracks, registrations, waitlist, teams, and team members as separate tables.
- Why: one table cannot express both simple and policy-rich enrollment semantics cleanly.
- Effect: stronger rule modeling at cost of higher domain complexity.

4. Encode attendance integrity in both schema and service logic.
- Decision: unique `(window_id, student_id)` and window token uniqueness plus validation chain.
- Why: prevent duplicate attendance and token ambiguity.
- Effect: reliable participation records for downstream analytics and evaluation.

5. Publish contract-first API artifacts.
- Decision: maintain OpenAPI and domain docs as canonical API evidence.
- Why: reduce integration ambiguity and support external review.
- Effect: faster client alignment and stronger submission traceability.

## Entity and Relationship Model (Evaluation View)

### Domain Grouping

| Domain | Core Entities | Core Question Answered |
|---|---|---|
| Identity | `users`, `students` | Who is this user, and in what academic profile context do they act? |
| Governance | `organizations`, `organization_roles` | Who can manage what organization and with which role? |
| Activity lifecycle | `activities`, `activity_sessions` | What events exist and how are they structured over time? |
| Attendance | `attendance_windows`, `attendance_checks`, `session_volunteers`, `volunteer_scan_logs` | Who attended, when, and under what verification mode? |
| Registration policy | `registration_tracks`, `activity_registrations`, `registration_waitlist`, `teams`, `team_members` | Who is enrolled, waiting, pending approval, or team-bound? |
| Rewards | `stamp_rules`, `stamps`, `certificates` | How should participation recognition be represented? |

### Relationship Strengths

- Identity and profile consistency is protected by one-to-one uniqueness.
- Scoped role links enforce organization context rather than global privilege.
- Attendance and registration relationships are explicit enough for audit and analytics.
- Team relationships preserve group semantics while still producing per-student registration outcomes.

### Modeling Tensions

- High expressiveness increases state complexity.
- JSON policy fields increase flexibility but require strong validation discipline.
- Track and team semantics improve realism but increase migration and query design considerations.

## Key Constraints and Indexing Strategy

### Integrity Constraints (Representative)

| Constraint | Purpose | Evaluation Impact |
|---|---|---|
| unique `students.user_id` | one profile per user identity | avoids split student identity |
| unique `students.student_id` | one academic ID mapping | prevents duplicate campus identity |
| unique `(activity_id, student_id)` in registrations | one active registration identity per activity | reduces enrollment ambiguity |
| unique `(window_id, student_id)` in attendance | one attendance mark per window per student | anti-cheat baseline integrity |
| unique `(session_id, student_id)` in session volunteers | no duplicate volunteer assignment per session | clearer accountability |
| unique `(activity_id, name)` in tracks | track naming and policy uniqueness per activity | prevents ambiguous selection contexts |

### Index Strategy (Representative)

| Index Focus | Purpose |
|---|---|
| token lookup indexes | fast attendance token resolution |
| status-composite indexes | efficient registration and attendance state queries |
| waitlist ordering indexes | FIFO and promotion efficiency |
| role-scope indexes | fast authorization checks for org-scoped operations |
| activity timeline indexes | filtering by lifecycle and date windows |

Evaluation interpretation:
- index design aligns with known hot paths (registration, attendance, role checks), indicating practical operational planning.

## Enum and State Contract Strategy

### Why enum-backed states matter

CAMS relies on explicit state machines across multiple domains. This is critical in school evaluation because correctness depends on whether transitions are legal and auditable, not just whether data exists.

### State families

| State Family | Examples |
|---|---|
| Identity role | `ADMIN`, `STUDENT` |
| Organization role | `PRESIDENT`, `VICE_PRESIDENT`, `MEMBER` |
| Activity lifecycle | `DRAFT`, `PUBLISHED`, `COMPLETED`, etc. |
| Registration lifecycle | `PENDING_APPROVAL`, `REGISTERED`, `WITHDRAWN`, `CANCELLED` |
| Waitlist lifecycle | `WAITING`, `PROMOTED`, `EXPIRED`, `CANCELLED` |
| Attendance mode and verification mode | static and volunteer verification contexts |
| Team lifecycle | `FORMING`, `PENDING_APPROVAL`, `WAITLISTED`, `APPROVED`, `REJECTED` |

### Benefits

- clearer backend contracts,
- easier client-state rendering,
- stronger testability of legal transitions,
- better audit narrative in institutional reviews.

## API Contract Strategy

### Route Design

- Resource-first URL patterns under `/api`.
- Nested paths for scoped sub-resources.
- Action endpoints for explicit state changes.

### Request and Response Modeling

- Pydantic-driven validation and serialization.
- Role-aware payloads where needed.
- Registration and attendance responses expose operational state clearly for client control.

### Error Contract

- Domain exceptions mapped to stable HTTP categories (`400`, `403`, `404`, `409`).
- Payload validation failures separated from business-rule failures.
- Conflict semantics intentionally used where duplicate or illegal transition states occur.

### Contract Governance and Client Coordination

- `openapi.yaml` provides machine-level contract baseline.
- Domain markdown docs provide behavior-level context.
- mobile integration notes exist for high-traffic endpoints.

## Trade-offs and Alternatives

### Strongly Structured Relational Model Versus Minimal Schema

- Benefits: auditability, consistency, and explicit policy expression.
- Costs: larger migration surface and more relationship management.
- Alternative: flattened or weakly constrained schema.
- Why rejected: insufficient correctness under complex workflows.

### Flexible Policy Fields Versus Fully Static Columns

- Benefits: fast adaptation for questionnaires and policy metadata.
- Costs: validation burden and potential schema drift risk.
- Alternative: fully static columns per policy type.
- Why not chosen: brittle schema growth for changing activity formats.

### Action Endpoints Versus Pure CRUD Surface

- Benefits: transitions like `publish`, `approve`, `reject`, and `withdraw` remain explicit.
- Costs: larger endpoint catalog.
- Alternative: overloaded generic `PATCH` operations.
- Why rejected: reduced semantic clarity and higher misuse risk.

### Unified API Without Versioning Versus Versioned Contract Strategy

- Current state: stability managed through disciplined route and schema evolution.
- Benefit: less overhead now.
- Cost: potential future migration friction.
- Open alternative: explicit versioning strategy when client fragmentation grows.

## Risks and Open Questions

### Data/API Risk Register

| Risk | Severity | Why It Matters | Current Handling |
|---|---|---|---|
| multi-track + priority guardrail complexity | High | policy and allocation expectations may diverge | MVP constraint documented |
| state-transition matrix complexity | Medium-High | regression risk across many status combinations | ADR-driven and service-layer patterns |
| absent centralized enum transition dictionary | Medium | harder onboarding for new contributors | spread across docs/models currently |
| no formal API versioning policy | Medium | future client compatibility pressure | contract stability discipline in current cycle |
| rewards domain still planned | Medium-High | end-to-end scholarship evidence story incomplete | roadmap visibility and explicit gap notes |

### Open Questions

- At what client scale should API versioning become mandatory.
- Whether school evaluators require migration-history evidence as part of data-model scoring.
- How much formal specification depth is needed for allowed state transitions per domain.

## Gap Notes

- Gap: No single canonical state-transition dictionary aggregates all enum transitions in one reviewer-friendly artifact.
- Gap: API versioning policy is implicit rather than formally documented as a canonical architecture decision.
- Gap: Rewards model entities exist, but feature-level implementation evidence remains limited.

## Source Links

- [Database architecture](../../architecture/database.md)
- [ERD index](../../architecture/diagrams/erd.md)
- [System overview](../../architecture/overview.md)
- [API index](../../api/README.md)
- [OpenAPI spec](../../api/openapi.yaml)
- [Auth API](../../api/auth.md)
- [Organizations API](../../api/organizations.md)
- [Registration API](../../api/registration.md)
- [Team registration API](../../api/team-registration.md)
- [Attendance API](../../api/attendance.md)
- [ADR-0011](../../decisions/0011-hybrid-activity-registration-architecture.md)
- [ADR-0013](../../decisions/0013-team-registration-architecture-and-capacity-semantics.md)
- [ADR-0017](../../decisions/0017-attendance-token-strategy-short-db-token-primary-with-jwt-fallback.md)
