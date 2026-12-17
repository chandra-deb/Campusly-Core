# Acting President API

## Overview

An organization's real president can temporarily assign **any student** as
**acting president** of that organization. The role is org-wide, lasts until
revoked, and an organization may have **multiple active acting presidents** at
the same time.

Each acting president receives the same powers as the real president for that
organization (activities, attendance windows, volunteers, special checks,
blocks, registrations, etc.), with one exception: only the real president can
assign or revoke acting presidents.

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
| `deactivated_at` | Set when revoked |

Multiple active acting presidents are represented by multiple active
`organization_roles` rows with distinct `student_id` values. Assigning an
already active acting president is idempotent and does not create duplicate
active rows. Re-assigning a previously revoked student inserts a new active row,
so the table also keeps a simple history. Any existing non-president membership
role for the assigned student is left untouched. No database migration is
required for support of multiple acting presidents.

Because each acting president holds an active `PRESIDENT` role, existing
president authorization checks grant full org-wide powers automatically.
Operations that must target the real president only filter
`OrganizationRole.is_acting == false`.

## Endpoints

All endpoints require a student access token. `GET` is available to the real
president and acting presidents; `PUT` and `DELETE` require the real president.
All successful responses use the same list shape:

```json
{
  "org_id": 5,
  "acting_presidents": [
    {
      "student_id": 42,
      "university_id": "STU2024001",
      "name": "Alice Example",
      "assigned_by_user_id": "president-user-uuid",
      "assigned_at": "2026-12-16T10:00:00Z"
    }
  ]
}
```

`acting_presidents` is sorted deterministically by `(assigned_at, id)` ascending
and is an empty list when there are no active acting presidents.

### `GET /api/organizations/{org_id}/acting-president`

Lists all active acting presidents for the organization. Available to the real
president and any active acting president of the organization.

### `PUT /api/organizations/{org_id}/acting-president`

Adds another acting president without replacing existing ones. Real president
only.

Request:

```json
{
  "student_id": 42
}
```

`student_id` is the internal CAMS `students.id` (the same `student_id` returned
by `GET /api/students/search`).

If the target student is already an active acting president of this
organization, the call is idempotent and returns the current list without
creating a duplicate active row.

Errors:

- `403` — caller is not the real president of this organization
- `404` — target student not found (or organization not found)
- `400` — caller tried to assign the organization's real president

### `DELETE /api/organizations/{org_id}/acting-president/{student_id}`

Revokes that student's active acting-president role for the organization and
returns the updated list. Other acting presidents remain active. Idempotent: if
the student is not currently an active acting president, the call still
succeeds and returns the current list. Real president only.

### `DELETE /api/organizations/{org_id}/acting-president`

Revokes **all** active acting presidents for the organization and returns the
list shape with `acting_presidents: []`. Idempotent. Real president only.

## Current User Context

`GET /api/auth/me` exposes each acting role through the existing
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

`PUT`/`DELETE /organizations/{org_id}/acting-president...` additionally require
that the caller's active `PRESIDENT` role has `is_acting == false`.
