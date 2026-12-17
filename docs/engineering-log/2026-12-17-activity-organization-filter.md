# Activity Organization Names and Student Filter

**Date:** 2026-12-17  
**Scope:** User-authorized product work across the CAMS backend and `cams-h5`.
Not part of the messaging research milestone.

**Goal:** Show each activity's organization on the student activity list and
home activity strip, and let students filter the activity list by organization.

**State before change:** `GET /api/activities` returned `org_id` only; students
had no way to resolve organization names. The H5 activity list filtered only by
date bucket and type.

**What changed:**

- `ActivityResponse` now includes `org_name`. `Activity.org_name` reads the
  eager-loaded `organization` relationship and returns `null` if it was not
  loaded, so existing endpoints keep working.
- `ActivityService.list_activities`, `get_activity_with_details`, and
  `warm_activity_cache` eager-load `Activity.organization`; cached details for
  `/activities/{id}/for-student` include `org_name`.
- H5 `ActivitySummary` maps `org_name`; the strict discovery mapper requires it.
- H5 activity browse page adds a horizontally scrollable organization chip row
  (`All organizations` + organizations present in the loaded activities) and
  shows the organization name on every activity card. Selection resets to `All`
  if the selected organization disappears after a refresh.
- H5 home activity strip shows `org_name` on each preview card.
- No schema migration: `Organization.name` already exists.

**Verification:**

- Backend: `.venv/bin/python -m pytest tests/test_activity_org_name.py tests/test_walk_in_attendance.py tests/test_acting_president.py -q`
  → 10 passed.
- H5: `npm test` → 432 passed; `npm run type-check` → passed.

**Known limitations / decisions:** Filtering remains client-side over the
existing discovery data. Activity detail pages intentionally do not display the
organization. Orgs with no published/completed activities do not appear in the
filter row.
