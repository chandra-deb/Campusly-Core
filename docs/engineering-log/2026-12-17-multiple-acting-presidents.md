# Multiple Acting Presidents per Organization

**Date:** 2026-12-17  
**Scope:** User-authorized backend product work on the acting-president
delegation feature, building on commit `b39bfe2` (PR #106) on `staging`. Not
part of the messaging research milestone.

**Goal:** Support multiple simultaneous acting presidents per organization while
preserving existing president-authorization semantics and the real-president-only
management restriction.

**State before change:** Acting-president delegation stored one active
`OrganizationRole(role=PRESIDENT, is_acting=true)` per organization; assigning a
new student deactivated the previous acting row. `GET/PUT/DELETE
/api/organizations/{org_id}/acting-president` returned a single
`acting_president` object or `null`.

**What changed:**

- Updated `ActingPresidentResponse` to return
  `{"org_id": int, "acting_presidents": [...]}`, sorted by
  `(assigned_at, id)` ascending.
- `PUT /api/organizations/{org_id}/acting-president` now adds an acting
  president without replacing existing ones. Re-assigning an already active
  acting president is idempotent; assigning the real president stays `400` and
  an unknown student stays `404`.
- Added `DELETE /api/organizations/{org_id}/acting-president/{student_id}` to
  revoke one acting president idempotently while leaving the others active.
- `DELETE /api/organizations/{org_id}/acting-president` remains revoke-all and
  returns the list shape.
- Kept `GET` available to real and acting presidents and `PUT`/`DELETE`
  restricted to the real president (`is_acting == false`) through the existing
  `require_real_president_of_org` dependency.
- No database migration was needed: `organization_roles` has no uniqueness
  constraint on `(org_id, role)` or `(org_id, student_id, role)`, and multiple
  distinct acting rows already appear as active `PRESIDENT` roles in
  `/api/auth/me` and pass existing president authorization checks.
- Updated `docs/api/ACTING_PRESIDENT_API.md` and `docs/api/README.md`.

**Verification:** `/home/chandra/Projects/CAMS/.venv/bin/python -m pytest tests/test_acting_president.py -q`
→ 5 passed. `tests/test_acting_president.py` covers two acting presidents with
full president powers, sorted GET listing, per-person revoke leaving the other
active, idempotent duplicate assignment, revoke-all, and permission/error cases.

**Known limitations / decisions:** No expiry (revoke-only); any existing student
profile may be assigned; acting presidents cannot manage delegations; no
separate audit table beyond the `organization_roles` rows. The `PUT` idempotency
check is application-level rather than a database constraint.
