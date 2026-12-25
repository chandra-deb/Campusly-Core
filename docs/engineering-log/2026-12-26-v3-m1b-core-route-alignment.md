# V3-M1b: Core H5 REST Route Alignment, Core-Authoritative Group Assistant, Revocation Overlay & Context Widening

**Date:** 2026-12-26  
**Scope:** Authorized `CAMS` backend work for **V3-M1b** (zero DB migration), conforming strictly to the frozen V3-M0 contracts (`core-org-powers-v3.md` §§5.3, 5.4, 6, 7, 8 #9–#14; `2026-12-25-v3-org-members-and-powers-design.md`; `v3-org-members-and-powers.md`).

**Goal:** Align V2-covered H5 organizer REST routes onto `PermissionService` (preserving additive-union `reviewer_emails` and keeping out-of-scope President-only routes untouched), make Core the live source of truth for V1 Group Assistant access with zero Messaging role mirroring, add mid-flight proposal revocation overlay (`missing_powers`, `"publish"`-strip) and `revert_to_pending=True`, tighten H5/V2 student search, and widen `/ai-tools/v2/users/{user_id}/context` for `MEMBER` + `display_title`.

## What changed

1. **H5 REST route alignment (`app/api/dependencies/activities.py`, `attendance.py`; `app/api/endpoints/activities.py`, `attendance.py`, `volunteer.py`, `student.py`):**
   - `GET /api/activities` & `GET /api/activities/{activity_id}`: kept public statuses (`PUBLISHED`, `ACTIVE`, `COMPLETED`) open to authenticated users while redacting `reviewer_emails` (`[]`) unless caller holds `activity.read_internal`, `registration.read`, or is listed in `reviewer_emails`; gated non-public statuses (`DRAFT`, `CANCELLED`, `ARCHIVED`) on `org_id` (unless `ADMIN`) + `activity.read_internal`.
   - Aligned `POST /api/activities` (`activity.create`), `POST/PATCH/DELETE /sessions*`, `PATCH /reviewers`, `/registration-close`, `/registration-settings` (`activity.edit`), `PATCH /publish` (`activity.publish`), `GET /registrations` (`registration.read` OR `reviewer_emails`), `POST /registrations/{rid}/review` (`registration.review` OR `reviewer_emails`), `GET /students/{sid}/progress` (`attendance.read_stats`), `GET /organizations/{org_id}/students/{sid}/activities` (`attendance.read_stats`), attendance window routes (`attendance.manage` OR `reviewer_emails`, with reads also accepting `attendance.read_stats`), window/session stats (`attendance.read_stats`), volunteer routes (`volunteer.manage` OR `reviewer_emails`, with reads also accepting `attendance.read_stats`), and `GET /activities/{id}/volunteers/summary` (`volunteer.manage` OR `attendance.read_stats`).
   - Closed the `POST /api/activities/{id}/check-eligibility` `REGISTERED` auth bypass so both `REGISTERED` and `WALK_IN` entry modes require `attendance.read_stats` OR `activity.edit`.
   - Tightened `GET /api/students/search` from auth-only to require `volunteer.manage`, `registration.review`, or `can_manage_org_members` in at least one active org (or `ADMIN`).
   - Kept out-of-scope President-only routes (`blocks.py`, `special_checks.py`, `PUT/DELETE /acting-president`, `member-invite`, `cancel_registration`, `stamp-rules`, `competition.py`, team mode) untouched.

2. **Core-authoritative V1 Group Assistant access (`app/schemas/messaging.py`, `app/services/messaging_service.py`, `app/services/ai_assistant_service.py`):**
   - Added `can_manage_assistant: bool` on `GroupDetailResponse` (`GET /api/messaging/groups/{cid}`), keeping `caller_role` and `active_invite` strictly on Messaging `manager` administration while exposing linked draft activities when caller holds internal read/assistant access.
   - Updated `resolve_and_authorize_org_activities` (`POST /api/messaging/groups`, `enable`, `link`) to authorize `group_assistant.manage` on active `org_id` OR activity creator (fixing missing `Organization.is_active` filtering and `ADMIN` consistency), while blocking non-managers from binding unbound casual groups (`group.org_id is None`).
   - Updated `GET /assistant/eligible-activities`, `GET /activities/{id}/groups`, `POST /groups/{cid}/assistant/enable`, `POST/DELETE /groups/{cid}/activities*`, all 8 manager-gated Leader Panel proxy routes (`_resolve_proxy_group`), and `GET /assistant/led-groups` + `POST /assistant/draft-reply` (`_load_led_groups`) onto live Messaging membership AND (`caller_role == "manager"` OR Core `group_assistant.manage` on `group.org_id`).

3. **Mid-flight revocation overlay, `revert_to_pending`, and `/ai-tools/v2/*` updates (`app/schemas/ai_tools_v2.py`, `app/services/personal_assistant_service.py`, `app/services/ai_tools_v2_service.py`):**
   - Added `missing_powers: list[str]` on `ProposalDetailOut` and implemented `_overlay_revocation_on_proposal` for `pending_approval` proposals (including stripping `"publish"`, setting `preferred_variant="draft"`, and deduping `"Missing activity.publish permission."` on `create_activity_bundle` when `activity.create` remains held).
   - Updated `decide_proposal` to call AI Engine `finalize-decision` with `revert_to_pending=True` on pre-TX `403 permission_denied` (`exc.receipt is None`) so proposals revert cleanly to `pending_approval` instead of terminal `failed`.
   - Widened `OrganizerOrgContextOut` (`role: Literal["PRESIDENT", "MEMBER", "ADMIN"]`, `display_title: Optional[str] = None`) and emitted `MEMBER` orgs + `display_title` in `get_user_context` (paired with `campusly-ai-engine` V3-M1b deploying first).

## Observed bug fixed during verification

- **Broken return call in `PATCH /api/activities/{activity_id}/reviewers`:** Exercising `PATCH /api/activities/{id}/reviewers` as an Activity Drafter surfaced a pre-existing `AttributeError` where `app/api/endpoints/activities.py` called nonexistent `ActivityService.get_activity(...)` instead of `ActivityService.get_activity_with_details(...)`. Fixed to call `ActivityService.get_activity_with_details`.

## Verification

- `/home/chandra/Projects/CAMS/.venv/bin/pytest tests/test_v3_m1b_core_route_alignment.py -vv` -> **5 passed, 0 failed**.
- `/home/chandra/Projects/CAMS/.venv/bin/pytest tests/test_v3_org_members_and_powers.py tests/test_activity_org_name.py tests/test_acting_president.py tests/test_ai/ tests/test_messaging/ tests/test_registration/ -q` -> **153 passed, 0 failed**.
- `/home/chandra/Projects/CAMS/.venv/bin/pytest tests/test_walk_in_attendance.py tests/test_volunteer_current_assignment.py tests/test_teams/ tests/test_special_checks/ tests/test_auth/ tests/test_competition/ tests/test_smoke.py -q` -> **231 passed, 0 failed**.

## Deployment coordination caveat

- `OrganizerOrgContextOut` now emits `role="MEMBER"` and `display_title` on `GET /ai-tools/v2/users/{user_id}/context`. Per `core-org-powers-v3.md`, `campusly-ai-engine` V3-M1b (which widens its strict `extra="forbid"` `OrganizerOrgContext` DTO) MUST be deployed ahead of this `CAMS` revision.
