# President Organization Member Management

## Summary
This feature allows a president to manage day-to-day membership for their own organization without admin intervention.

It covers:
- listing organization members with pagination,
- adding or reactivating members,
- soft-removing members,
- and strict role boundaries that keep president assignment as an admin-only operation.

## Problem
Presidents need operational control over their organization roster (members and vice presidents), but this must remain safe:
- a president must not manage another organization's roster,
- a president must not change president assignments,
- membership removals should preserve history,
- and API behavior must remain consistent for mobile/web clients.

Without this feature, routine roster management is either blocked or pushed to admin endpoints, increasing operational overhead.

## Solution
CAMS provides president-scoped member management endpoints under the president namespace, backed by service-layer business rules:

- Authorization is enforced by organization ownership context using `require_president_of_org`.
- Membership writes are performed on `organization_roles` with soft-delete semantics (`is_active` + `deactivated_at`).
- President role assignment is explicitly blocked from president-managed member APIs.
- Existing inactive roles are reactivated instead of creating duplicate role records.

This keeps leadership assignment centralized at admin level while enabling presidents to handle normal roster operations.

## User Flow

### 1. President lists members
1. President opens organization member management screen.
2. Client calls member list endpoint with optional pagination and inactive toggle.
3. API returns non-president members only.

### 2. President adds member
1. President selects a student and target role (`MEMBER` or `VICE_PRESIDENT`).
2. API validates that the target user is a student.
3. If an inactive role exists for that student+org, system reactivates it.
4. If an active role already exists, API returns conflict.
5. Member is returned with full profile summary.

### 3. President removes member (soft delete)
1. President requests removal for a target student.
2. API rejects self-removal and rejects president-role removal via this flow.
3. API sets role inactive and records deactivation timestamp.
4. Member remains in history and can be reactivated later.

## User Flow Diagram

```mermaid
flowchart TD
  A[President sends request] --> B[Endpoint under /api/president/organizations/{org_id}/members]
  B --> C[Dependency: require_president_of_org]
  C -->|Forbidden or not found| X[Reject request]
  C -->|Authorized| D{Operation}

  D -->|GET| E[List non-president members with pagination]

  D -->|POST| F{Existing role for student+org}
  F -->|None| G[Create MEMBER or VICE_PRESIDENT role]
  F -->|Inactive| H[Reactivate role]
  F -->|Active| I[Return 409 conflict]

  D -->|DELETE| J[Soft-delete active non-president role]
  J --> K[Set is_active=false and deactivated_at]

  E --> Z[Return response payload]
  G --> Z
  H --> Z
  K --> Z
```

## Technical Details

### Endpoint Map
- `GET /api/president/organizations/{org_id}/members`
- `POST /api/president/organizations/{org_id}/members`
- `DELETE /api/president/organizations/{org_id}/members/{student_id}`

### Security and Scope
- Endpoint guard: `require_president_of_org(org_id)`
- Scope behavior:
  - organization must exist,
  - authenticated user must be a student,
  - authenticated student must hold active `PRESIDENT` role for the same `org_id`.

### Data Model Behavior
Membership is represented by `OrganizationRole`:
- role values: `PRESIDENT`, `VICE_PRESIDENT`, `MEMBER`
- audit and lifecycle fields: `assigned_by`, `assigned_at`, `is_active`, `deactivated_at`
- indexed for permission and roster lookups.

### Business Rules
- Presidents cannot assign `PRESIDENT` role through member endpoints.
- Presidents cannot remove themselves.
- Presidents cannot remove or modify president role using member flows.
- Active duplicate membership in same org is rejected.
- Previously inactive membership can be reactivated in-place.
- List endpoint excludes president role and supports `include_inactive`.

### Response Contracts
List response (`OrganizationMembersResponse`):
- `members`, `total`, `skip`, `limit`

Member row (`OrganizationMemberResponse`) includes:
- role metadata (`role_id`, `org_id`, `role`, `is_active`, `assigned_at`)
- student summary (`student_id`, `department`, `year`, `phone`)
- user summary (`user_id`, `name`, `email`)

### Error Semantics
- `400` invalid role/state transitions (for example, forbidden self-removal)
- `403` user is not president of target organization
- `404` organization, user, or member not found
- `409` membership conflict (already active role)

## Future Considerations
- Expose role update endpoint at API layer with explicit audit trail messages.
- Add search and role filters to member listing for large organizations.
- Add bulk member import and bulk deactivation tools.
- Add optional invite-link onboarding for member self-join with president approval.

## Related Documentation
- [organizations.md](./organizations.md)
- [../api/president-members.md](../api/president-members.md)
- [../architecture/api-design.md](../architecture/api-design.md)