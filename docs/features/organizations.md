# Organizations & Roles (RBAC)

## Summary
The system provides a hierarchical Role-Based Access Control (RBAC) mechanism where University Admins create and manage Student Organizations, and then delegate operational control to appointed Presidents. A President is essentially a standard Student profile augmented with scoped elevation over specific organization resources.

## Problem
In classic RBAC architectures, roles like `ADMIN`, `STUDENT`, and `PRESIDENT` are often simple flags on a User table. However, presidents need to participate in activities as standard students while exclusively managing only their *own* organization's events. A single `is_president` flag cannot scope permissions to specific clubs securely.

## Solution
We separate baseline system access (`UserType`) from domain operational roles (`OrgRole`).
- **Base Authority (`UserType`)**: Differentiates `ADMIN` (university staff) from `STUDENT` (device users).
- **Delegated Authority (`OrgRole`)**: Connects a `Student` to an `Organization` with a specific role like `PRESIDENT`.

This separation allows a single authenticated user to cleanly act as a Student across the university while acting as a President solely for "Tech Club."

## User Flow

1. **Organization Creation**:
   - A University Admin logs in.
   - Admin creates an `Organization` (e.g., "Photography Club").
   - The system records the Admin as the owner (`created_by`).
2. **President Assignment**:
   - The Admin searches for a student by their University Student ID or Name.
   - The Admin assigns the `PRESIDENT` role to the selected student for that specific organization.
   - The system generates an `OrganizationRole` record linking the `Student` and `Organization`.
3. **President Operations**:
   - The student logs in normally.
   - When attempting to create a new activity (e.g., `POST /activities`), the system's dependency injection (`require_president_of_org`) verifies they hold an active `PRESIDENT` record for the target organization.

## Technical Details

### Database Architecture
- **Model `Organization`**:
  - `id`: Internal PK.
  - `name`: Unique name of the organization.
  - `created_by`: Foreign Key to `users.id` (The Admin owner).
- **Model `OrganizationRole`**:
  - `id`: Internal PK.
  - `student_id`: FK to `students.id`.
  - `org_id`: FK to `organizations.id`.
  - `role`: Enum `OrgRole` (`PRESIDENT`, `VICE_PRESIDENT`, `MEMBER`).
  - `is_active`: Boolean flag allowing revocation without destroying historical auditing.

### Dependency Injection (Security)
The core of the RBAC system lives in `app/api/dependencies/auth.py`:
- `require_admin`: Requires `UserType.ADMIN`.
- `get_org_for_admin`: Chains on `require_admin` to fetch an organization and strictly asserts `org.created_by == current_user.id`.
- `require_president`: Verifies a student is a president of *at least one* organization.
- `require_president_of_org(org_id)`: Narrowly verifies the student holds an active `PRESIDENT` role for the specific `org_id` requested in the path URL.

## Future Considerations
- **Multiple Admins per Org**: Migrating from the strict `created_by` ownership model to an admin group model to prevent locked organizations if an admin leaves the university.
- **Vice Presidents / Event Managers**: Expanding the `OrgRole` usage to allow Presidents to delegate specific event creation to lower-tier managers.
