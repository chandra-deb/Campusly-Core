# Acting President Delegation

**Date:** 2026-12-16  
**Scope:** User-authorized backend product work on branch `feat/acting-president`
(branched from `staging`). Not part of the messaging research milestone.

**Goal:** Let an organization's real president temporarily assign any student
as acting president for that organization, with full president powers, until
explicitly revoked (one active acting president per organization).

**State before change:** President authorization was checked as an active
`OrganizationRole(role=PRESIDENT)` in several places; no acting-president state
existed.

**What changed:**

- Added `OrganizationRole.is_acting` plus Alembic migration
  `7c1f2d9e4a6b`, reusing the existing `organization_roles` RBAC table instead
  of adding separate columns to `organizations`.
- An acting president is an active `OrganizationRole` with
  `role=PRESIDENT`, `is_acting=true`, and the existing `assigned_by`,
  `assigned_at`, `is_active`, and `deactivated_at` lifecycle fields. Existing
  president authorization checks in auth/activity/attendance dependencies grant
  acting presidents full org-wide authority without changes.
- Added `GET/PUT/DELETE /api/organizations/{org_id}/acting-president`; only the
  real president (`is_acting == false`) can assign or revoke, and assignment
  deactivates the previous acting row and creates a new one.
- Kept admin/CLI real-president lookups filtered to `is_acting == false` via
  `require_real_president_of_org` and admin-service/CLI queries.
- Exposed `is_acting` on `/api/auth/me` `organization_roles` entries so the
  frontend keeps its existing PRESIDENT-role check and can optionally label
  acting presidents.
- Documented the API in `docs/api/ACTING_PRESIDENT_API.md`.

**Verification:** `.venv/bin/python -m pytest -q` → 655 passed, 1 skipped.
Includes new tests in `tests/test_acting_president.py` for assignment, /me
context, event-day attendance/volunteer access, revocation, replacement,
non-president denial, and foreign-org denial.

**Known limitations / decisions:** No expiry (revoke-only as requested); any
existing student profile may be assigned; acting president cannot manage the
acting-president grant; no separate audit table beyond the `organization_roles`
rows (inactive acting rows preserve replacement/revocation history).
