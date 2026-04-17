# Admin Journey

## Why this chapter matters

Admins are the trust stewards of CAMS. They are the people who turn platform
signals into decisions that affect student opportunities, organization health,
and scholarship evaluation confidence.

If the admin journey is unclear, two things break quickly: policy enforcement
becomes inconsistent, and high-stakes decisions lose transparency.

This chapter follows the admin from secure access to leadership governance and
analytics-driven intervention.

## User goals and UX pain points

Admin goals:

- Maintain healthy organizations with verified leadership.
- Detect operational risk early (inactive orgs, missing presidents, low
	activity).
- Use reliable metrics for scholarship-facing and policy-facing decisions.
- Keep all high-impact actions auditable.

Admin-facing pain points this flow addresses:

- "I can see activity numbers, but I cannot tell where intervention is needed
	first."
- "I need to assign a president quickly, but identity and ownership checks can
	fail if data is incomplete."
- "The dashboard is real-time, but at scale I may feel response delay exactly
	when I need decisions fast."
- "Some metrics are owner-scoped while others are global, which can be
	misread without explicit context."

## User journey and key states

1. Identity and authority gate:
	 admin signs in and accesses admin-only endpoints protected by
	 `require_admin`.
2. Organization portfolio scan:
	 admin reviews organization list and checks leadership readiness.
3. Leadership assignment or correction:
	 admin finds a student and assigns or updates president role for a specific
	 organization they own.
4. Dashboard interpretation:
	 admin loads overview KPIs and identifies action queues (for example,
	 organizations without an active president).
5. Governance follow-through:
	 admin uses outputs for policy decisions, scholarship signals, and targeted
	 operational interventions.

Common edge states admins feel directly:

- `403 Forbidden` when a non-admin token or wrong org ownership context reaches
	admin write paths.
- `404 Not Found` when assigning/retrieving president against missing or
	unlinked student records.
- Organizations that are active but have no active `PRESIDENT` role.
- Dashboard interpretation friction caused by mixed KPI scope
	(owner-scoped org/activity counts versus global student count).
- Potential latency growth on repeated live aggregate queries as data volume
	increases.

## How CAMS solves it (feature and API behavior)

Admin governance is delivered through role-guarded, service-layer APIs:

- Organization lifecycle and leadership management:
	`GET /admin/organizations`, `POST /admin/organizations`,
	`POST /admin/organizations/{org_id}/president`, and
	`GET /admin/organizations/{org_id}/president`.
- Student lookup for assignment workflows:
	`GET /admin/students/search` reduces manual mapping errors while assigning
	president roles.
- Dashboard overview for rapid intervention:
	`GET /admin/stats/overview` returns seven KPI counters in one payload,
	including `organizations_without_president` as a direct operational signal.
- Access boundaries and safety:
	global admin checks and organization ownership scoping prevent cross-tenant
	writes.

UX impact:

- Admins can move from detection to action in one flow, instead of stitching
	multiple spreadsheets and manual audits.
- Leadership gaps are explicit and actionable, not hidden in raw records.
- Security boundaries reduce accidental cross-organization changes.
- Real-time KPI freshness improves confidence for same-day governance decisions.

### Concrete intervention loop example

This is a real admin loop from KPI signal to governance outcome:

1. Detect a risk signal:
	admin opens the dashboard and `GET /admin/stats/overview` returns
	`organizations_without_president = 4`.
2. Identify the exact gap:
	admin checks `GET /admin/organizations` and finds an active organization
	without a current president assignment.
3. Find a valid candidate:
	admin calls `GET /admin/students/search?q=...` to locate the correct student
	record and confirm identity before assignment.
4. Execute reassignment:
	admin submits `POST /admin/organizations/{org_id}/president` with the target
	`student_id`, creating or updating the scoped `PRESIDENT` role record.
5. Verify immediately:
	admin calls `GET /admin/organizations/{org_id}/president` and confirms the
	new assignee and assignment timestamp.
6. Confirm platform-level outcome:
	on the next overview refresh, `organizations_without_president` decreases
	from `4` to `3`, and the organization can resume president-scoped
	operations (for example, activity publishing and attendance control).

Failure branch that preserves trust:

- If assignment fails with `403 Forbidden`, the admin is outside ownership
	scope for that organization and the intervention must be routed to the
	organization owner.
- If assignment fails with `404 Not Found`, admin fixes student identity data
	or selection first, then retries the same loop.

## Design trade-offs and key decisions

- Dual-model RBAC (ADR-0009, Accepted):
	separates global user type from organization-scoped roles, improving
	isolation at the cost of additional dependency and lookup complexity.
- Owner-scoped admin governance model:
	admin organization operations are constrained by ownership
	(`org.created_by == admin_id`), improving safety but reducing cross-admin
	flexibility.
- Live aggregate query strategy for dashboard KPIs (ADR-0010, Accepted):
	gives real-time freshness and low implementation complexity for MVP, but can
	become expensive under larger datasets.
- Mixed KPI scope contract:
	most overview counters are owner-scoped while `total_students` is global,
	which is useful for adoption tracking but must be explained clearly in UI and
	documentation.

## What can evolve next

- Add trend-aware views (week-over-week, semester slices) so admins can detect
	momentum, not only snapshots.
- Add explicit metric scope labels in dashboard UI to prevent policy
	misinterpretation.
- Introduce cached/materialized overview paths when latency thresholds are
	exceeded.
- Add governance workflows that prioritize and assign follow-up tasks for
	organizations missing active leadership.

## Read deeper

- [Organizations feature](../../features/organizations.md)
- [Analytics feature](../../features/analytics.md)
- [Users and students feature](../../features/users-students.md)
- [Background jobs feature](../../features/background-jobs.md)
- [Organizations API](../../api/organizations.md)
- [Admin analytics API](../../api/admin.md)
- [Admin analytics architecture](../../architecture/admin-analytics.md)
- [RBAC and identity architecture](../../architecture/rbac-and-identity.md)
- [Analytics query strategy decision](../../decisions/0010-admin-analytics-overview-query-strategy.md)
- [Dual-model RBAC decision](../../decisions/0009-dual-model-rbac-architecture.md)


## Chapter Navigation

- Previous: [President Journey](02-president-journey.md)
- Next: [Auth And Identity Experience](05-auth-and-identity-experience.md)
