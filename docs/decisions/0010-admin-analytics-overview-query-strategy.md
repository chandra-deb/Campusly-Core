# ADR-0010: Admin Analytics Overview Query Strategy

## Status
Accepted

## Context
The admin dashboard currently exposes `GET /admin/stats/overview`, which returns platform KPIs such as total organizations, active activities, and total registrations.

For MVP, direct aggregate SQL queries are simple and accurate. However, as data volume increases, repeated full-table counts can increase latency and contend with student-facing operations.

We need a strategy that preserves correctness now while creating a safe path to scale.

## Decision
We adopt a simple, direct approach for the MVP:
- Serve overview KPIs using live aggregate SQL queries (`COUNT()`).
- No caching layer, no pre-computed snapshot tables, and no background aggregations.
- Rely on database indexes to keep queries fast.

## Consequences

### Positive
- **Development Speed:** Extremely fast to implement.
- **Data Freshness:** Data is always 100% real-time and accurate.
- **Architectural Simplicity:** No new infrastructure (like Redis or scheduling workers) is required for this feature, keeping the MVP lean.

### Negative
- **Scalability Risk:** As data volume grows (thousands of activities/registrations), repeated full-table counts will increase latency and put pressure on the primary database.
- **No Historical Snapshots:** We only know the current state, not what the count was yesterday.

### Alternatives Considered
- **Redis Read-Through Cache:** Rejected for MVP. Introduces unnecessary infrastructure overhead and cache invalidation complexity before the system has proven it needs it.
- **Materialized Views / Pre-computation:** Rejected. Too heavy for the current stage. We will reconsider when query latency becomes a measurable issue.ed refresh is simpler and safer initially.