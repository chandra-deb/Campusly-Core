# Admin Analytics API

## Overview
This API group services the dashboards used exclusively by University Administrators. 
It aggregates data across organizations, activities, and students to calculate real-time platform Key Performance Indicators (KPIs).

## Endpoints

### GET /admin/stats/overview
**Summary:** Get the core KPI counters used to render the admin dashboard homepage.

**Auth:** `admin` (Requires `UserType.ADMIN` token)

**Response:** `200 OK`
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

**Errors:**
- `401 Unauthorized` — Invalid or missing authentication token.
- `403 Forbidden` — Access denied (User is a STUDENT, not an ADMIN).
