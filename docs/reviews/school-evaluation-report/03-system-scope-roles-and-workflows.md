# 03. System Scope, Roles, and Workflows

Page estimate: 4 pages

Section owner: TBD  
Target pages: 4  
Status: Draft  
Last updated: 2026-04-03  
Dependencies: ../../architecture/rbac-and-identity.md, ../../api/auth.md, ../../api/organizations.md, ../../api/registration.md, ../../api/attendance.md, ../../api/team-registration.md, ../../features/president-member-management.md

## Section Objective

Clarify CAMS scope boundaries, role permissions, and end-to-end workflow behavior so evaluators can verify that each operation is both functionally complete and correctly controlled.

## Current Implementation Summary

CAMS currently covers a substantial operational surface for campus activity management. The implemented scope spans identity, governance, activity operations, participation, attendance integrity, and admin visibility. Crucially, these capabilities are not isolated features; they are connected through role-aware workflows designed to reflect real institutional processes.

### Scope Coverage (In Scope Today)

| Scope Area | Implemented Capability |
|---|---|
| Identity and profile | login, refresh, `/auth/me`, student profile context, verification/reset flows |
| Governance | organization provisioning, president assignment, scoped member management |
| Activity operations | activity draft/publish lifecycle, session and attendance-window management |
| Registration | hybrid individual registration, approval tracks, waitlist behavior, team mode |
| Attendance | eligibility check, mark flow, duplicate prevention, volunteer verification mode |
| Admin visibility | overview KPIs and organization-level management endpoints |

### Scope Boundaries (Out of Scope or Planned)

- Full stamps/certificates issuance and verification lifecycle is planned.
- Rich export-oriented analytics (CSV/PDF and advanced dashboards) is not yet fully documented as implemented.
- Some advanced anti-cheat controls remain roadmap items beyond MVP baseline.

### Role Architecture Summary

CAMS enforces a two-layer role model:

1. Global identity role.
- `ADMIN` and `STUDENT` are account-level identity classes.

2. Organization-scoped operational role.
- `PRESIDENT` and other org roles are contextual records linked to organization and student.

This model enables a person to operate as a student generally while acting as president only in authorized organization contexts.

## Key Technical Decisions

1. Route-level authorization via dependency injection.
- Decision: use dependencies to enforce identity, scope, and ownership before endpoint logic runs.
- Why: keep endpoints thin and reduce scattered authorization logic.
- Effect: permission checks are explicit and reusable.

2. Scoped presidency instead of global leadership flag.
- Decision: represent president authority in `organization_roles`, not user-level global role.
- Why: prevent unintended cross-organization control.
- Effect: secure delegation model with cleaner audit semantics.

3. One primary student registration endpoint with mode routing.
- Decision: keep student entry path stable (`POST /api/activities/{id}/register`) and route internally by payload shape.
- Why: reduce client API fragmentation while preserving backend flexibility.
- Effect: simpler student integration at cost of backend branching complexity.

4. Team workflows isolated to dedicated endpoints.
- Decision: separate team lifecycle operations from individual registration endpoints.
- Why: avoid partial-team state conflicts and mixed semantics.
- Effect: clearer team contracts and approval behavior.

5. Attendance split between static and volunteer verification modes.
- Decision: keep base attendance flow simple while allowing stronger volunteer-mode checks.
- Why: support both common and high-control event environments.
- Effect: broader operational coverage with explicit mode-aware validation.

## Trade-offs and Alternatives

### Fine-Grained RBAC Versus Operational Friction

- Benefit: stronger safety, reduced privilege leakage.
- Cost: more dependency wiring and role-debug complexity.
- Alternative: broad, simplified permissions.
- Why rejected: unacceptable for organization-scoped governance.

### Unified Student Entry Versus Explicit Endpoint Multiplicity

- Benefit: clients integrate one registration route.
- Cost: backend mode resolution and testing become more complex.
- Alternative: separate registration endpoints by mode.
- Why rejected: larger client surface and inconsistent UX.

### High Workflow Breadth Versus Deep Single-Flow Optimization

- Benefit: realistic coverage of campus operations.
- Cost: more cross-feature integration cases.
- Alternative: ship only one “golden path” workflow first.
- Why rejected: insufficient for real campus governance and evaluation scope.

### Strict Scope Boundaries Versus Administrative Convenience

- Benefit: presidents cannot overreach beyond organization context.
- Cost: some operations still require admin pathway.
- Alternative: broad president powers across system.
- Why rejected: direct governance and security risk.

## Risks and Open Questions

### Workflow Risk Matrix

| Workflow Area | Risk | Impact | Current Control |
|---|---|---|---|
| Role enforcement | missing dependency in a new endpoint | unauthorized operations | established dependency pattern and review discipline |
| Registration states | client misreads pending/priority states | poor UX or invalid user actions | explicit state contracts in API docs |
| Team lifecycle | edge cases around approval/waitlist capacity | inconsistent participant outcomes | track-scoped constraints + team-specific endpoints |
| Volunteer flow | wrong volunteer identity in token payload | scan failures and support overhead | documented identity contract and validation |
| Cross-feature demos | incomplete narrative from API-only evidence | lower evaluator confidence | sectioned report + slide bridge mapping |

### Open Questions for Final Review Rehearsal

- Should the final presentation demonstrate all workflow branches or only core high-confidence paths.
- How much UI evidence is expected compared with API and architecture evidence.
- Whether evaluators require live role-switch demonstrations (student and president context in one account).

## Role Scope Matrix

| Capability Area | Student | President (Scoped) | Admin |
|---|---|---|---|
| Authenticate and profile | Yes | Yes | Yes |
| Create organization | No | No | Yes |
| Assign president | No | No | Yes |
| Manage organization members (non-president) | No | Yes (own org) | Yes |
| Create or publish activities | No | Yes (own org/activity) | Yes |
| Configure tracks and team settings | No | Yes (own activity) | Yes |
| Register for activities | Yes | Yes (as student identity) | Not typical |
| Manage attendance windows | No | Yes (own activity/session) | Yes |
| Volunteer shift and verification | Yes (if assigned) | Yes (if assigned) | Not typical |
| View admin overview KPIs | No | No | Yes |

## Workflow A: Governance and Delegation

1. Admin creates organization.
2. Admin assigns president by student reference.
3. President gains scoped operational authority in that organization.
4. President manages members without controlling presidency assignment itself.

Control checkpoints:
- ownership verification and admin role checks for assignment operations,
- prohibition of president self-escalation through member endpoints.

## Workflow B: Activity Lifecycle to Participation

1. President/Admin creates activity draft.
2. Sessions and attendance windows are configured.
3. Activity is published.
4. Students register (individual or team path).
5. Attendance is captured during session windows.
6. Admin reviews overview KPIs and governance posture.

Control checkpoints:
- publish-state gating before registration,
- role-scoped mutation permissions,
- attendance eligibility validation before mark.

## Workflow C: Registration Decision Branches

1. Student calls registration endpoint.
2. Branch 1: no request body, Redis atomic intake path.
3. Branch 2: `track_id` payload, DB transactional policy path.
4. Branch 3: team-enabled track, dedicated team endpoint suite.
5. Student status endpoint reflects durable or pending-overlay state as needed.

Control checkpoints:
- team-mode guard rejects incorrect individual flow,
- idempotency and uniqueness constraints prevent duplicate enrollment state.

## Workflow D: Attendance and Anti-Cheat Operations

1. President creates live or scheduled attendance window.
2. Student checks eligibility with token.
3. Student marks attendance.
4. Service validates registration, timing, mode, and duplicate status.
5. Optional volunteer mode verifies rotating token and active shift state.

Control checkpoints:
- unique `(window_id, student_id)` attendance guard,
- strict window open/close checks,
- mode-specific validation for volunteer flow.

## Workflow E: Team Registration and Review

1. Leader creates team in team-enabled track.
2. Members join via token and submit answers.
3. Leader submits team.
4. Organizer approves/rejects or team is waitlisted by capacity semantics.
5. Approval materializes per-student registration records.

Control checkpoints:
- track lock and all-or-nothing team capacity decision,
- team waitlist semantics separate from individual queue rows.

## Workflow Control Checkpoint Map

| Checkpoint | Enforced In | Purpose |
|---|---|---|
| Global role verification | auth dependencies | prevent unauthorized base access |
| Org/activity ownership | scoped dependencies/verifiers | prevent cross-tenant mutations |
| Registration state validation | registration/team services | ensure legal transitions only |
| Attendance eligibility chain | attendance service | ensure attendance authenticity |
| Timed state transitions | scheduler service | enforce non-user-triggered lifecycle moves |

## Gap Notes

- Gap: Complete stamps/certificates flow is still planned, so workflow narrative ends before full recognition lifecycle closure.
- Gap: A single canonical UI journey artifact for all role paths is not yet centralized; current evidence is primarily API and architecture based.

## Source Links

- [RBAC architecture](../../architecture/rbac-and-identity.md)
- [System overview](../../architecture/overview.md)
- [Auth API](../../api/auth.md)
- [Organizations API](../../api/organizations.md)
- [Registration API](../../api/registration.md)
- [Team registration API](../../api/team-registration.md)
- [Attendance API](../../api/attendance.md)
- [President member management feature](../../features/president-member-management.md)
- [Activity registration feature](../../features/activity-registration.md)
- [ADR-0009](../../decisions/0009-dual-model-rbac-architecture.md)
- [ADR-0011](../../decisions/0011-hybrid-activity-registration-architecture.md)
- [ADR-0013](../../decisions/0013-team-registration-architecture-and-capacity-semantics.md)
