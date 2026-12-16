# Acting President API

## Overview

An organization's real president can temporarily assign **any student** as
**acting president** of that organization. The role is org-wide, lasts until
revoked, and only one acting president can be active per organization at a time.

The acting president receives the same powers as the real president for that
organization (activities, attendance windows, volunteers, special checks,
blocks, registrations, etc.), with one exception: only the real president can
assign or revoke the acting president.

## Data Model

Delegation reuses the `organization_roles` RBAC table. No separate state is
stored on `organizations`.

An active acting president is an `organization_roles` row with:

| Column | Meaning |
|--------|---------|
| `role` | `PRESIDENT` |
| `is_acting` | `true` for acting delegations, `false` for the real president |
| `is_active` | `true` while the delegation is active |
| `assigned_by` | User ID of the president who assigned them |
| `assigned_at` | Assignment timestamp |
| `deactivated_at` | Set when revoked or replaced |

Assigning a new student deactivates the previous active acting-president row
and inserts a new active row, so the table also keeps a simple history. Any
existing non-president membership role for the assigned student is left
untouched.

Because the acting president holds an active `PRESIDENT` role, existing
president authorization checks grant full org-wide powers automatically.
Operations that must target the real president only filter
`OrganizationRole.is_acting == false`.

## Endpoints

All endpoints require a student access token. `GET` is available to the real
president and the acting president; `PUT` and `DELETE` require the real
president.

### `GET /api/organizations/{org_id}/acting-president`

Returns the current acting president, or `null`.

### `PUT /api/organizations/{org_id}/acting-president`

Assign any existing student account. Assigning a new student replaces the
previous acting president.

Request:

```json
{
  "student_id": 42
}
```

`student_id` is the internal CAMS `students.id` (the same `student_id` returned
by `GET /api/students/search`).

Response:

```json
{
  "org_id": 5,
  "acting_president": {
    "student_id": 42,
    "university_id": "STU2024001",
    "name": "Alice Example",
    "assigned_by_user_id": "president-user-uuid",
    "assigned_at": "2026-12-16T10:00:00Z"
  }
}
```

Errors:

- `403` — caller is not the real president of this organization
- `404` — target student not found
- `400` — caller tried to assign the organization's real president

### `DELETE /api/organizations/{org_id}/acting-president`

Revokes the acting president immediately (marks the acting role inactive).
Idempotent; returns `acting_president: null`.

## Current User Context

`GET /api/auth/me` exposes the acting role through the existing
`organization_roles` list. Acting roles have `role: "PRESIDENT"` and
`is_acting: true`:

```json
{
  "organization_roles": [
    {
      "org_id": 5,
      "org_name": "Tech Club",
      "role": "PRESIDENT",
      "is_active": true,
      "is_acting": true
    }
  ]
}
```

Frontends can keep showing president controls when `organization_roles`
contains an active `PRESIDENT` role. Use `is_acting` only to label the user as
acting president.

## Permission Flow

```mermaid
flowchart LR
    A[Request to org/activity president endpoint] --> B{Admin?}
    B -- yes --> P[Allow]
    B -- no --> C{Active PRESIDENT role in owning org?}
    C -- yes --> P
    C -- no --> X[403 Forbidden]
```

`PUT`/`DELETE /organizations/{org_id}/acting-president` additionally require
that the caller's active `PRESIDENT` role has `is_acting == false`.
