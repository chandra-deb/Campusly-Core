# V3-M1a: Core Organization Members, Dynamic Power Grants & PermissionService v3

**Date:** 2026-12-26  
**Scope:** Authorized `CAMS` backend foundation for **V3-M1a**, conforming to the frozen V3-M0 contracts (`core-org-powers-v3.md`, `2026-12-25-v3-org-members-and-powers-design.md`, `v3-org-members-and-powers.md`). H5 route-wide migration (`activities`, `attendance`, `volunteer`, Leader Panel `can_manage_assistant`, `missing_powers`) is intentionally deferred to **V3-M1b**.

**Goal:** Establish the 2-tier organization role model (`PRESIDENT` + `MEMBER` with cosmetic `display_title`), dynamic `organization_power_grants`, central `POWER_CATALOG` + UX Presets, refactored `PermissionService` (`C6 v3`), real-President / org-owning-Admin CRUD + audit endpoints, and additive updates to `/api/auth/me`, `/api/messaging/assistant/personal-dm`, and `/ai-tools/v2/*` with full real-PostgreSQL and concurrency verification.

## What changed

1. **Append-only database migration & models (`a9d4e7c2f510` off `f3a9c2e4b718`):**
   - Added nullable `organization_roles.display_title VARCHAR(64)` and `OrganizationPowerGrant` (`organization_power_grants`).
   - Migrated active legacy `VICE_PRESIDENT` rows fail-closed to `MEMBER` (`display_title = COALESCE(display_title, 'Vice President')`, zero operational powers, resolving conflicts when an active `MEMBER` row already exists) while retaining the PostgreSQL `orgrole` enum value `'VICE_PRESIDENT'`.
   - Deterministically deduplicated duplicate active `(org_id, student_id, role, is_acting)` rows (`ORDER BY assigned_at DESC NULLS LAST, id DESC`) and created `uq_org_roles_active_student_role`. Intentionally omitted `uq_org_roles_single_real_president` to preserve `admin_service.assign_president` and existing multi-president regression fixtures.
   - Created `uq_org_power_grants_active`, `idx_org_power_grants_student_org_active`, and `idx_org_power_grants_org_audit`, with a non-destructive `downgrade()` guard.
   - Simplified role ranking in `app/services/messaging_service.py` (`PRESIDENT -> 1, MEMBER -> 2, ELSE -> 3`).

2. **Central `POWER_CATALOG` & `PermissionService` (`C6 v3`):**
   - Added `app/services/power_catalog.py` defining the 10 live V3-M1 operational powers, transitive implication closure (`expand_implied_powers`), alphabetically sorted serialization, and 4 UX Presets (`event_ops` with `registration.read`, `applications_reviewer`, `activity_drafter`, `event_manager`). Derived `personal_assistant.use` is never storable in `organization_power_grants`.
   - Refactored `app/services/permission_service.py`: widened `AuthorizedOrgContext.role` to `Literal["PRESIDENT", "MEMBER", "ADMIN"]`, added `display_title` and `can_manage_members`, removed the president-only `personal_assistant.use` bypass, enforced query-time `expires_at > now`, and added `can_view_org_team()` / `can_manage_org_members()`.
   - Replaced `execute_approved_proposal`'s private `_resolve_user_org_powers` pre-check in `app/services/personal_assistant_executor.py` with public `PermissionService.can(..., POWER_PERSONAL_ASSISTANT_USE, org_id=org_id)`.

3. **Org Members, Power Grants & Audit HTTP API (`/api/organizations/*`):**
   - Added `require_org_team_viewer` and `require_org_team_manager` built on `get_current_user` (not `require_student`).
   - Added `GET /power-catalog`, `GET/POST /{org_id}/members`, `PATCH/DELETE /{org_id}/members/{student_id}`, `PUT /{org_id}/members/{student_id}/powers`, `GET /{org_id}/power-audit`.
   - Updated `GET /{org_id}/acting-president` to `require_org_team_viewer` and hardened `PUT/DELETE /{org_id}/acting-president*` alongside all member/power writes using transaction-scoped `pg_advisory_xact_lock` per `(org_id, student_id)` + `SELECT ... FOR UPDATE OF organization_roles` (with `noload(OrganizationRole.assigned_by_user)` to avoid PostgreSQL outer-join `FOR UPDATE` errors).
   - Added `Cache-Control: no-store` coverage in `app/main.py` for `/api/organizations/power-catalog`, `/api/organizations/*/members*`, and `/api/organizations/*/power-audit` (including `4xx`/`5xx`).

4. **Additive existing endpoint updates & coordinated V3-M1a/V3-M1b rollout:**
   - `GET /api/auth/me`: filters `Organization.is_active == True`, deduplicates dual `MEMBER` + `Acting President`, exposes `display_title`, sorted `powers`, and `can_manage_members`.
   - `POST /api/messaging/assistant/personal-dm`: widened `PersonalDmOrgOut.role` to `Literal["PRESIDENT", "MEMBER", "ADMIN"]` and added `display_title` and `powers`.
   - `GET /ai-tools/v2/users/{user_id}/context`: enforces mandatory `X-Campusly-Actor-Id == user_id` (`400 actor_required` / `403 permission_denied`). Verified `campusly-ai-engine`'s V2 `OrganizerOrgContext` (`core/v2_models.py:607-614`) currently enforces `extra="forbid"` and `role: Literal["PRESIDENT", "ADMIN"]`, so V3-M1a keeps this wire payload V2-compatible (omitting `display_title` and not emitting `role="MEMBER"`) until V3-M1b deploys AI Engine's DTO widening first.
   - `GET /ai-tools/v2/students/search`: tightened to require `volunteer.manage` or `registration.review` alongside `personal_assistant.use` (or `ADMIN`).

## Observed failures fixed during verification

1. **SQLModel `from __future__ import annotations` double-stringified relationship target:** `OrganizationPowerGrant` initially used `from __future__ import annotations` with quoted `"Student"`, producing SQLAlchemy mapper error `expression "'Student'" failed to locate a name`. Fixed by removing `from __future__ import annotations` from `app/models/organization_power_grant.py`, matching `OrganizationRole`.
2. **PostgreSQL `FOR UPDATE` on outer join (`FeatureNotSupportedError`):** `OrganizationRole.assigned_by_user` defaults to `lazy="joined"`, causing `select(OrganizationRole).with_for_update()` to generate `LEFT OUTER JOIN users ... FOR UPDATE`. Fixed by adding `.options(noload(OrganizationRole.assigned_by_user))` and `.with_for_update(of=OrganizationRole)` on all role-locking queries.

## Verification

- `/home/chandra/Projects/CAMS/.venv/bin/python -m app.migrations graph` -> `Migration graph valid: 23 revisions, head a9d4e7c2f510`.
- `/home/chandra/Projects/CAMS/.venv/bin/pytest tests/test_v3_org_members_and_powers.py tests/test_acting_president.py tests/test_ai/ tests/test_messaging/ tests/test_auth/ tests/test_migration_history.py tests/test_migration_safety.py tests/test_deployment_migrations.py tests/test_registration/ tests/test_smoke.py tests/test_activity_org_name.py -q` -> **214 passed, 0 failed**.

## Known limitations / next milestone (V3-M1b)

- `/ai-tools/v2/users/{user_id}/context` intentionally stays V2-wire-compatible (omitting `display_title` and `role="MEMBER"`) until `campusly-ai-engine` V3-M1b widens `OrganizerOrgContext`.
- Existing organizer H5 REST routes (`activities`, `attendance`, `volunteer`, Leader Panel `can_manage_assistant`, `missing_powers`) remain on their existing auth checks until V3-M1b.
