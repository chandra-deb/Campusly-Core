# Admin Analytics Overview - Tech Spec

> **Status:** Design Locked for Current Implementation ✅  
> **Date:** April 2, 2026  
> **Author:** CAMS Backend Team  
> **Priority:** High (MVP Operations)

---

## 📋 Executive Summary

This document describes the current implementation of the Admin Analytics Overview dashboard. 

The system relies on a single endpoint (`GET /api/admin/stats/overview`) that computes Key Performance Indicators (KPIs) dynamically per request using native SQL aggregation (`COUNT()`). There is deliberately no caching layer, snapshot table, or background aggregation job in this design to prioritize architectural simplicity for the MVP.

## 🎯 Use Cases

| Scenario | What current implementation provides |
|----------|--------------------------------------|
| Admin opens dashboard home | Returns 7 essential KPI counters in one lightweight payload. |
| Admin monitors governance health | Flags active organizations that currently lack an assigned president. |
| Admin checks platform pulse | Reports total and active activities to monitor engagement. |
| Dashboard bootstrapping | Provides a simple, stable numerical schema for immediate UI rendering. |

## ✅ Locked Design Decisions (Current Behavior)

| Decision | Current Choice | Rationale |
|----------|----------------|-----------|
| **Authorization** | `require_admin` dependency | Only users with `UserType.ADMIN` can access overview statistics. |
| **Tenant Scope** | Scoped by `Organization.created_by == admin_id` | Each admin only sees metrics corresponding to organizations they manage. |
| **Active Activity Definition** | `status IN ('PUBLISHED', 'ACTIVE')` | Excludes Draft, Completed, Cancelled, and Archived states from "active" metrics. |
| **Registration Metric** | Only `RegistrationStatus.REGISTERED` | Pending, rejected, withdrawn, and cancelled registrations do not count toward KPI. |
| **Compute Strategy** | Live SQL `COUNT()` per request | Simple, accurate, and avoids caching complexity. |

## 🏗️ Architecture Overview

```mermaid
flowchart TD
    A[Admin Client] -->|GET /api/admin/stats/overview| B[Endpoint Router]
    B -->|Auth: require_admin| C[Dependency Injection]
    C --> D[AdminService.get_admin_stats_overview]
    D -->|Executes 7 scalar queries| E[(PostgreSQL Database)]
    E -->|Returns aggregates| D
    D --> F[AdminStatsOverviewResponse]
    F --> A
```

### Request Sequence

1. Client sends request with Bearer token.
2. FastAPI dependency validates the token and enforces the `ADMIN` role.
3. The `admin.id` securely passes into the service layer.
4. The service layer safely executes 7 optimized SQL `COUNT` queries against the core tables.
5. Service shapes and returns the Pydantic schema.

## 📊 Data Model & Compute Logic

The endpoint computes 7 specific metrics directly from the following tables: `organizations`, `organization_roles`, `activities`, `activity_registrations`, and `students`. 

All count queries execute against live transactional tables without analytical replicas.

### 1. `total_organizations`
Counts every organization created by this admin, regardless of visibility.

### 2. `active_organizations`
Counts organizations created by this admin where `is_active = TRUE`.

### 3. `organizations_without_president`
Identifies orphaned organizations.
```sql
-- Conceptual SQL
SELECT COUNT(*) FROM organizations 
WHERE created_by = :admin_id 
AND is_active = TRUE 
AND NOT EXISTS (
    SELECT 1 FROM organization_roles 
    WHERE org_id = organizations.id 
    AND role = 'PRESIDENT' 
    AND is_active = TRUE
)
```

### 4. `total_activities`
Total activities belonging to organizations managed by this admin.

### 5. `active_activities`
Activities (under admin's orgs) strictly matching status `PUBLISHED` or `ACTIVE`.

### 6. `total_registrations`
Total confirmed registrations (`REGISTERED` status) for activities under this admin's purview.

### 7. `total_students`
A global platform count (`COUNT(students.id)`) to show total userbase size. **Note:** This metric is not admin-scoped by design.

## 🛤️ API Contract

**Endpoint:** `GET /api/admin/stats/overview`  
**Authentication:** Required (`UserType.ADMIN`)

### Response Shape

```json
{
  "total_organizations": 42,
  "active_organizations": 40,
  "organizations_without_president": 3,
  "total_activities": 150,
  "active_activities": 12,
  "total_registrations": 4500,
  "total_students": 12500
}
```

## 🔒 Security Considerations

- **Strict Multi-Tenancy (Almost):** While most data is scoped to organizations created by the requesting admin, the `total_students` metric deliberately exposes a global platform statistic.
- **Data Minimization:** Endpoint payload strictly contains scalar numbers. No lists of organizations, names, or student PII leak through this endpoint.

## 🚀 Future Considerations (Post-MVP)

Our strict focus is currently on the MVP, driven by direct SQL execution. As the platform transitions to thousands of students and tens of thousands of active registrations:
- A caching layer (like a Redis read-through cache) might be needed to shield the DB from redundant full-table scans.
- Alternatively, read-replicas or materialized views could be evaluated if live `COUNT()` becomes a bottleneck.

*Until latency constraints mandate it, the "live SQL only" strategy remains the required architecture.*
