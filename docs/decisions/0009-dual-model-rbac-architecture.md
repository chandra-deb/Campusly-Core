# ADR-0009: Dual-Model Role-Based Access Control (RBAC)

## Status
Accepted

## Context
Our system must support users natively acting as both regular students (attending classes, registering for events) and presidents of organizations (managing events, marking attendance). 

If we simply added a `role` column to the `User` or `Student` table (e.g., `role = PRESIDENT`), we would grant that student global administrative power over *all* organizations, which is a massive security flaw. We need a way to scope a student's administrative privileges strictly to the organizations they actually govern.

## Decision
We decided against using an external heavy authorization framework (like Casbin or Oso). Instead, we designed a custom dual-model RBAC:

1. **Global Access (`User.user_type`)**: 
   - Defines system-wide authority.
   - Values: `ADMIN` or `STUDENT`.
   - Used for broad API access (e.g., logging into the admin portal vs. the student mobile app).

2. **Scoped Access (`OrganizationRole.role`)**:
   - Defines local authority within a specific domain.
   - Links a `Student` to an `Organization`.
   - Values: `PRESIDENT`, `VICE_PRESIDENT`, `MEMBER`.
   - Checked dynamically via FastAPI dependency injection (`require_president_of_org(org_id)`).

## Consequences

**Positive:**
- Perfect resource isolation: A president of "Chess Club" remains a regular student when interacting with "Tech Club".
- Historical auditing: Because roles are stored as records (`OrganizationRole`), we can softly deactivate them (`is_active = False`) and track who was president during a specific year.
- Easy schema evolution: We can easily add `VICE_PRESIDENT` or `EVENT_MANAGER` scopes without altering the core `users` table.

**Negative:**
- Slightly higher database overhead: Verifying a president requires joining `users` -> `students` -> `organization_roles`.
- Complexity in dependency injection: We must ensure developers use the correct dependency (`require_president_of_org(org_id)`) rather than just checking if a user has *any* active presidency (`require_president`).