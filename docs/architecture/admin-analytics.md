# Admin Analytics Architecture

## Summary

The admin analytics overview is a read-path architecture that serves dashboard KPI counters through one endpoint:

- `GET /api/admin/stats/overview`

Current implementation characteristics:

- Live SQL aggregation (`COUNT`) at request time.
- Admin-guarded access (`require_admin`).
- Owner-scoped tenant filtering for organization and activity metrics.
- One response payload with seven counters for fast dashboard boot.

## Why This Architecture Exists

The system needs a simple, trustworthy operational view for university admins without introducing analytics infrastructure too early.

Key goals:

- Keep MVP analytics implementation small and easy to maintain.
- Return accurate current-state counters from source tables.
- Enforce strict auth boundaries while preserving low latency.

## Scope And Boundaries

In scope for this architecture:

- Dashboard overview counters only.
- API route, auth dependency, service query orchestration, and response contract.

Out of scope:

- Time-series analytics and historical rollups.
- Export pipelines (CSV/PDF).
- Materialized views, OLAP replicas, and cache layers.

## Execution Surfaces

| Layer | Component | Responsibility |
|------|-----------|----------------|
| API | `app/api/endpoints/admin.py` | Exposes `/stats/overview`, injects session and admin dependency |
| Auth | `require_admin` dependency | Enforces `ADMIN` access before service logic |
| Service | `app/services/admin_service.py` (`get_admin_stats_overview`) | Builds count queries, applies tenant filters, returns typed payload |
| Schema | `app/schemas/organization.py` (`AdminStatsOverviewResponse`) | Stable response contract for frontend dashboard |
| Data | `organizations`, `organization_roles`, `activities`, `activity_registrations`, `students` | Source-of-truth data for KPI computation |

## Runtime Flow

```mermaid
flowchart TD
    A[Admin Client] -->|GET /api/admin/stats/overview| B[Admin Endpoint]
    B -->|Depends require_admin| C[Auth Dependency]
    C -->|Authorized admin_id| D[Admin Service]
    D -->|7 scalar COUNT queries| E[(PostgreSQL)]
    E --> D
    D -->|AdminStatsOverviewResponse| B
    B --> A
```

## KPI Contract

Response model: `AdminStatsOverviewResponse`

Fields:

- `total_organizations`
- `active_organizations`
- `organizations_without_president`
- `total_activities`
- `active_activities`
- `total_registrations`
- `total_students`

## Query Strategy And KPI Semantics

The service executes scalar `COUNT` statements and normalizes null-like results to zero via `_count_statement`.

Metric semantics:

1. `total_organizations`
- Count of orgs where `Organization.created_by == admin_id`.

2. `active_organizations`
- Count of owner-scoped orgs where `Organization.is_active == True`.

3. `organizations_without_president`
- Owner-scoped active orgs with no active `PRESIDENT` role (`NOT EXISTS` subquery over `organization_roles`).

4. `total_activities`
- Count of activities under organizations created by this admin.

5. `active_activities`
- Same ownership scope, filtered by `ActivityStatus in (PUBLISHED, ACTIVE)`.

6. `total_registrations`
- Count of `ActivityRegistration` under owner-scoped activities where `status == REGISTERED`.

7. `total_students`
- Global count across `students` table (deliberately not owner-scoped in current implementation).

## Authorization And Tenant Boundary

Access control is enforced at route dependency level:

- Only `ADMIN` users can access the endpoint.

Tenant scoping behavior:

- Organization/activity/registration metrics are scoped by `Organization.created_by == admin_id`.
- `total_students` is intentionally global and represents platform-wide adoption.

This is a deliberate "mostly tenant-scoped" model and should be treated as the current contract for frontend interpretation.

## Consistency And Performance Model

Consistency:

- Reads are live against transactional tables.
- Dashboard reflects current committed state with no snapshot lag.

Performance:

- Fixed-size query workload (seven aggregate queries per request).
- No cache or precomputed table in MVP.
- As data grows, aggregate scans can become a bottleneck and may require cache/materialization strategies.

## Known Trade-Offs

- Simpler architecture now, but less headroom for very high-cardinality datasets.
- Live counts maximize correctness, but increase repetitive DB work for frequent dashboard loads.
- Mixed scoping model (`total_students` global, others owner-scoped) can confuse consumers if not documented clearly.

## Evolution Paths

Potential upgrades when scaling demands:

- Read-through cache for overview payload with short TTL.
- Materialized aggregate table refreshed by scheduled jobs.
- Optional per-admin pre-aggregation for high-traffic dashboards.
- Strictly tenant-scoped alternative to `total_students` if product policy changes.

## Related Documents

- Design spec: `docs/designs/admin-analytics.md`
- Feature doc: `docs/features/analytics.md`
- ADR: `docs/decisions/0010-admin-analytics-overview-query-strategy.md`
- API reference: `docs/api/admin.md`