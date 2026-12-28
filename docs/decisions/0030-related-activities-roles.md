# ADR-0030: Related Activities & Multi-Role Participation

**Status:** Accepted  
**Date:** 2026-12-26  
**Target Repos:** `CAMS` (FastAPI + PostgreSQL + Redis), `cams-h5` (UniApp H5 / Android)  
**Supersedes:** Unmerged `feature/related-activities` (`activity_groups`) experiment branch (which introduced an `activity_groups` grouping table without Host-owned shared sessions, per-session role eligibility, or unified walk-in/registered attendance).  
**Base Migration Head:** `b4c8e1f3a920_add_v3_scheduled_actions.py`

---

## 1. Context & Design Goals

Campus events routinely involve distinct participation roles with different registration rules, capacities, and schedules — for example, a hackathon or competition with **Team Participants** (pre-registered, capped, questionnaire/approval), **Audience** (walk-in or open individual registration), and **Volunteers / Performers / Judges** (custom org-defined roles).

Previously, [`app/models/activity.py`](../../app/models/activity.py) coupled an event's schedule and attendance to a single registration pool (`max_participants` / `max_teams`, `entry_mode`, `registration_mode`, `requires_approval`, `questionnaire_schema`, `priority_*`).

### Goals
1. **Arbitrary org-defined roles** (*Participant*, *Audience*, *Volunteer*, *Performer*, *MC*, etc.) with **full per-role registration flexibility** — mixing `INDIVIDUAL`, `TEAM`, `WALK_IN`, approval/questionnaires, priority rules, waitlists, and registration windows within one event.
2. **One unified attendance pipeline per event:** A Host activity owns the event's sessions, volunteer shifts, and check-in windows (rotating Volunteer QR, big-screen volunteer QR, volunteer manual check-in, and future group-chat photo check-in). Checking in on a Host window automatically resolves registrations across all eligible related activities — including auto-enrolling walk-in Audience.
3. **Per-session role eligibility:** Organizers can restrict specific sessions to specific roles (e.g., Session 1 Rehearsal = *Participants only*; Session 2 Main Show = *Participants + Audience*), while defaulting to *all roles* for zero-config simple events.
4. **Strict 1 active role per student per cluster:** No student can hold active registrations in two roles of the same event simultaneously (role switching is allowed after withdrawal).
5. **Zero blast radius on standalone activities:** Existing single-role activities, team constraints ([`app/models/team_constraints.py`](../../app/models/team_constraints.py)), Redis Lua registration ([`app/core/lua_scripts.py`](../../app/core/lua_scripts.py)), and messaging group links ([`app/models/messaging.py`](../../app/models/messaging.py)) remain intact.

### Explicit Non-Goals (Out of Scope)
- **Stamp rules & Certificates:** Legacy standalone behavior untouched; clustered children create no stamp rules and return empty/no-op `stamp_status` on progress responses.
- **Static QR attendance:** Explicitly rejected on clustered activities (`400 VOLUNTEER_VERIFICATION_REQUIRED`) so legacy static/signed-token paths cannot bypass cluster resolution.
- **Hidden / invite-only roles:** All published roles in a cluster are publicly visible in the event's role switcher.
- **Multiple simultaneous roles per student:** Strictly disallowed (no `allow_multiple_roles` attribute).
- **Cross-organization linking:** All activities in a cluster must belong to the same `org_id`.

---

## 2. Core Mental Model

- **Activities own Registration:** Every role is a full `Activity` row (`parent_activity_id` links child role activities to a single **Host** activity; flat max depth = 1). Each activity independently uses Campusly's existing `INDIVIDUAL`, `TEAM`, `WALK_IN`, waitlist, questionnaire/approval, priority, and competition platform mechanics.
- **Host owns Schedule & Attendance:** `ActivitySession`, `AttendanceWindow`, and `SessionVolunteer` belong **only** to the Host activity.
- **Sessions own Role Eligibility:** Each Host `ActivitySession` specifies which cluster activities may attend it (`applies_to_all_roles = TRUE` by default; explicit subset in `activity_session_roles` when customized).

```mermaid
erDiagram
    ACTIVITIES ||--o{ ACTIVITIES : "parent_activity_id (depth <= 1)"
    ACTIVITIES ||--o{ ACTIVITY_SESSIONS : "Host owns sessions"
    ACTIVITY_SESSIONS ||--o{ ACTIVITY_SESSION_ROLES : "when applies_to_all_roles = false"
    ACTIVITIES ||--o{ ACTIVITY_SESSION_ROLES : "eligible role activity"
    ACTIVITY_SESSIONS ||--o{ ATTENDANCE_WINDOWS : "Host owns windows"
    ATTENDANCE_WINDOWS ||--o{ ATTENDANCE_CHECKS : "records check-in"
    ACTIVITIES ||--o{ ATTENDANCE_CHECKS : "matched_activity_id NOT NULL"
    ACTIVITIES ||--o{ ACTIVITY_REGISTRATIONS : "per-role registrations"
    ACTIVITIES ||--o{ REGISTRATION_WAITLIST : "per-role waitlist"
    ACTIVITIES ||--o{ ACTIVITY_TEAMS : "per-role teams"
```

---

## 3. Data Model & PostgreSQL Invariants

### 3.1 Schema Changes (Same-Release Additive Migration)

#### 1. `activities` ([`app/models/activity.py`](../../app/models/activity.py))
| Column | Type | Null | Default | Purpose |
|---|---|---|---|---|
| `parent_activity_id` | `INTEGER FK -> activities(id) ON DELETE RESTRICT` | Yes | `NULL` | `NULL` for standalone/Host; Host ID for linked role child. |
| `role_label` | `VARCHAR(60)` | Yes | `NULL` | Human label shown in role switcher & check-in badges (e.g., `"Participant"`, `"Audience"`). |

**Indexes & Check Constraints:**
- `idx_activities_parent_id` on `(parent_activity_id)` where `parent_activity_id IS NOT NULL`
- `ck_activity_not_self_parent`: `parent_activity_id IS NULL OR parent_activity_id <> id`
- `ck_activity_role_label_nonblank`: `role_label IS NULL OR char_length(btrim(role_label)) BETWEEN 1 AND 60`
- `ck_activity_child_has_role_label`: `parent_activity_id IS NULL OR role_label IS NOT NULL`

#### 2. `activity_sessions` ([`app/models/activity_session.py`](../../app/models/activity_session.py))
| Column | Type | Null | Default | Purpose |
|---|---|---|---|---|
| `applies_to_all_roles` | `BOOLEAN` | No | `TRUE` | When `TRUE`, every activity in the cluster may attend this session. When `FALSE`, only rows in `activity_session_roles` may attend. |

#### 3. New Table: `activity_session_roles`
| Column | Type | Constraints |
|---|---|---|
| `session_id` | `INTEGER` | `PK, FK -> activity_sessions(id) ON DELETE CASCADE` |
| `activity_id` | `INTEGER` | `PK, FK -> activities(id) ON DELETE CASCADE` |
| `created_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT now()` |

- Index `idx_asr_activity_id` on `(activity_id)` for student progress, schedule, and batch eligibility queries.

#### 4. `attendance_checks` ([`app/models/attendance_check.py`](../../app/models/attendance_check.py))
| Column | Type | Null | Default | Purpose |
|---|---|---|---|---|
| `matched_activity_id` | `INTEGER FK -> activities(id) ON DELETE RESTRICT` | **No** (same-release backfill then `ALTER ... SET NOT NULL`) | — | Immutable snapshot of which cluster activity authorized this check-in. |

- Index `idx_attendance_checks_matched_activity_student` on `(matched_activity_id, student_id)`.
- Same-release Alembic migration sequence:
  1. Add nullable `matched_activity_id` column.
  2. Backfill: `UPDATE attendance_checks ac SET matched_activity_id = s.activity_id FROM attendance_windows w JOIN activity_sessions s ON s.id = w.session_id WHERE ac.window_id = w.id AND ac.matched_activity_id IS NULL;`
  3. Set `NOT NULL` and attach FK + trigger backstop.
- Downgrade policy (matching [`0027-walk-in-attendance.md`](./0027-walk-in-attendance.md)): refuses to run if any row has `parent_activity_id IS NOT NULL` or any `attendance_checks.matched_activity_id <> session.activity_id`.

### 3.2 PostgreSQL Trigger Backstops (`app/models/related_activity_constraints.py`)

Following Campusly's existing pattern in [`app/models/team_constraints.py`](../../app/models/team_constraints.py) (both Alembic migration and SQLAlchemy `after_create` listeners for disposable test schemas), enforce hard cluster invariants at the DB boundary:

1. **Cluster structural invariants (`DEFERRABLE INITIALLY DEFERRED` on `activities`, locking Host row `FOR UPDATE`):**
   - **Flat hierarchy (depth ≤ 1):** If `parent_activity_id IS NOT NULL`, the parent row MUST have `parent_activity_id IS NULL`; an activity with children cannot acquire a `parent_activity_id`.
   - **Same organization:** `child.org_id = host.org_id`.
   - **Role labels required & unique in cluster:** If a Host has ≥1 child, `host.role_label IS NOT NULL`; `lower(btrim(role_label))` is unique across `{Host} ∪ {Children}`.
   - **At most one `WALK_IN` activity per cluster:** `COUNT(*) FILTER (WHERE entry_mode = 'WALK_IN') <= 1` across `{Host} ∪ {Children}`.
   - **Status ordering invariant:** No child may be more advanced than its Host (specifically: Host `DRAFT` forbids non-`DRAFT`/`CANCELLED` children; Host `CANCELLED`/`COMPLETED`/`ARCHIVED` forbids `PUBLISHED`/`ACTIVE` children).
2. **No sessions on child activities (`BEFORE INSERT OR UPDATE` on `activity_sessions`):**
   - Reject if `activities.parent_activity_id IS NOT NULL` (`ERRCODE '23514'`, `CONSTRAINT 'ck_child_no_sessions'`).
3. **Valid session role membership (`BEFORE INSERT OR UPDATE` on `activity_session_roles`):**
   - `activity_id` MUST equal `session.activity_id` OR have `activities.parent_activity_id = session.activity_id`.
4. **Valid check-in attribution (`BEFORE INSERT OR UPDATE` on `attendance_checks`):**
   - `matched_activity_id` MUST belong to `window.session`'s cluster **and** be eligible for `window.session` (`applies_to_all_roles = TRUE` OR `(window.session_id, matched_activity_id) IN activity_session_roles`).
   - Also enforced in `BEFORE DELETE` on `activity_session_roles` / `UPDATE` of `applies_to_all_roles`: cannot remove eligibility if any `attendance_checks` row (valid or invalid) exists for `(session_id, matched_activity_id)`.
5. **Strict single active role per student per cluster (`DEFERRABLE INITIALLY DEFERRED` on `activity_registrations`, `registration_waitlist`, `activity_team_memberships`):**
   - **Fast-path skip for standalone activities (zero hot-path cost):** Inspect `target = activities(NEW.activity_id)`. If `target.parent_activity_id IS NULL AND NOT EXISTS (SELECT 1 FROM activities c WHERE c.parent_activity_id = target.id)` → `RETURN NULL` immediately.
   - Otherwise, acquire `PERFORM 1 FROM activities WHERE id = host_id FOR UPDATE` (already held by well-behaved callers; acts as safety net) and count distinct `activity_id`s in `{host_id} ∪ {children}` where `student_id` holds an active participation across:
     - `activity_registrations`: `status IN ('REGISTERED', 'PENDING_APPROVAL', 'PENDING_PRIORITY')`
     - `registration_waitlist`: `status = 'WAITING'`
     - `activity_team_memberships m JOIN activity_teams t ON t.id = m.team_id`: `m.left_at IS NULL AND t.status IN ('CONFIRMED', 'GRACE', 'WAITLISTED')`
   - If distinct active `activity_id` count `> 1`, raise `ERRCODE '23514'`, `CONSTRAINT = 'ck_cluster_single_active_role'`.
   - Service/exception layer maps `ck_cluster_single_active_role` deterministically to HTTP `409 Conflict` with `{ "error_code": "ALREADY_IN_OTHER_ROLE" }`.

---

## 4. Canonical Session Resolution & Codebase Caller Audit

Because child role activities own **zero** `ActivitySession` rows, **every** reader/writer that previously queried `ActivitySession.activity_id == activity.id` or `activity.sessions` goes through one canonical helper module: `app/services/activity_cluster_service.py`.

### 4.1 Canonical Helpers
- `resolve_host_id(activity) -> int`: returns `activity.parent_activity_id or activity.id`.
- `get_cluster_activity_ids(session, activity_id, *, statuses=None) -> tuple[int, list[int]]`: returns `(host_id, [host_id, *child_ids])`.
- `get_eligible_sessions(session, activity_id, *, include_cancelled=False, with_windows=False) -> list[ActivitySession]`: returns Host's sessions where `applies_to_all_roles = TRUE` OR `(session.id, activity_id) IN activity_session_roles`, ordered by `session_number ASC, id ASC`.
- `get_eligible_sessions_batch(session, activity_ids, *, include_cancelled=False, with_windows=False) -> dict[int, list[ActivitySession]]`: single batched query avoiding N+1 across lists/histories.
- `get_session_eligible_activity_ids(session, activity_session, *, statuses=None) -> list[int]`: returns cluster activities eligible for a specific Host session.

### 4.2 Audited `ActivitySession` / `.sessions` Callers

| File & Location | Required Behavior for Clustered Activities |
|---|---|
| `app/api/endpoints/activities.py`, `app/services/activity_service.py` (`add_session`, `update_session`, `delete_session`) | Explicitly reject on child activities (`400 CHILD_SESSIONS_MANAGED_ON_HOST`: *"Manage sessions on the Host activity."*). On Host, cascade date sync, APScheduler/team job rescheduling, and Redis invalidation to all affected children; block deleting a session if it is the sole eligible session of any `PUBLISHED`/`ACTIVE` child. |
| `app/services/activity_service.py` (`_sync_activity_dates`) | Recompute `(start_date, end_date)` from `get_eligible_sessions(activity_id)` so `PATCH /activities/{child_id}` never wipes child dates to `None`. When called on Host, also sync all children. |
| `app/services/activity_service.py` (`publish_activity`) | Validate `get_eligible_sessions(activity_id)` non-empty and Host is `PUBLISHED`/`ACTIVE`; use `min(eligible_session.start_time)` for team/priority/waitlist checks. |
| `app/services/activity_service.py` (`warm_activity_cache`, `get_activity_with_details`) | Populate `sessions` from `get_eligible_sessions(activity_id)`; include `parent_activity_id`, `role_label`, `parent_summary`, and `related_roles[]`. |
| `app/services/activity_service.py` (`apply_activity_update_in_tx`) | Compute earliest session via `get_eligible_sessions(activity.id)`. |
| `app/services/team_activity_commands.py` (`schedule_correction`, `cancel_activity`) | Reject `schedule_correction` on child team activities (`400 CHILD_SESSIONS_MANAGED_ON_HOST`). On Host, `schedule_correction` propagates date sync + `GRACE` boundary reconciliation + team rescheduling to any `TEAM` children; Host `cancel_activity` cascades to ALL children (`TEAM` and `INDIVIDUAL`) under the Host root lock. |
| `app/services/student_service.py` (`get_participation_history`, `get_organization_participation_history`) | Use `get_eligible_sessions_batch`, compute session completion via `_is_session_complete` (**ALL windows** in each eligible session scanned with `is_valid = True` and `matched_activity_id == activity_id`), and include `parent_activity_id` + `role_label`. |
| `app/services/attendance_service.py` (`validate_and_record_scan`, `check_eligibility`, `mark_attendance_with_token`) | Reject on any clustered activity (`400 VOLUNTEER_VERIFICATION_REQUIRED`) so no legacy static-QR path bypasses cluster resolution. |
| `app/services/attendance_service.py` (`get_student_attendance_progress`) | Use `get_eligible_sessions(activity_id, with_windows=True)` and filter `AttendanceCheck.matched_activity_id == activity_id` + `is_valid = True`; keep `_is_session_complete` (ALL windows per session). Return `None`/no-op `stamp_status` for clustered children; preserve standalone behavior unchanged. |
| `app/services/attendance_service.py` (`get_window_attendance_stats`, `get_session_attendance_stats`) | Aggregate all `eligible_activity_ids` for the session, tag each student with `activity_id` + `role_label`, and add `role_breakdown[]`. Preserve `_is_session_complete`. |
| `app/services/volunteer_service.py` (`get_activity_volunteer_summary`, `search_registered_students`, `get_volunteer_scans`) | `get_activity_volunteer_summary` resolves via `get_eligible_sessions(activity_id)`. `search_registered_students` queries active `REGISTERED` students across `eligible_activity_ids` (badged with `role_label`), **plus** matching unregistered walk-in candidates whenever an open `VOLUNTEER` window exists and an eligible `PUBLISHED`/`ACTIVE` `WALK_IN` activity `W` exists in `eligible_activity_ids` (excluding students active or manually cancelled in a sibling). `get_volunteer_scans` exposes `matched_activity_id` and `role_label`. |
| `app/services/writing/attendance.py` | Match `AttendanceCheck.matched_activity_id == Activity.id` (so a student who attended as a child role like *Audience* can write reflections for that activity). |
| `app/services/eligibility_service.py` | Use `get_eligible_sessions(activity_id, with_windows=True)` and filter `AttendanceCheck.matched_activity_id == activity_id`. |
| `app/api/dependencies/special_check.py` | Resolve volunteer assignment against `resolve_host_id(activity)`. |
| `app/services/ai_tools_service.py` | Use `get_eligible_sessions(activity_id)` + expose public `parent_activity_id`, `role_label`, `related_roles[]` (strictly `PUBLIC_ACTIVITY_STATUSES`). |
| `app/services/ai_tools_v2_service.py` | Join/filter against effective Host sessions via `get_eligible_sessions` / `(ActivitySession.activity_id == COALESCE(Activity.parent_activity_id, Activity.id))` + `applies_to_all_roles / activity_session_roles` predicate. |
| `app/services/ai_assistant_service.py` | Use `get_eligible_sessions` and `AttendanceCheck.matched_activity_id`. |
| `app/services/personal_assistant_executor.py` | Read sessions via `get_eligible_sessions`; use root-first cluster locking; reject session create/update/delete proposals targeting a child activity with `CHILD_SESSIONS_MANAGED_ON_HOST`; cascade Host session edits and post-publish Redis sync to cluster members. |
| `app/services/scheduled_action_service.py` | Read sessions via `get_eligible_sessions`; lock activities root-first (`lock_cluster_activities_root_first`); reconcile child-linked scheduled actions whenever Host sessions, role eligibility, link/unlink, or Host status changes; call `sync_cluster_redis_caches` in post-publish/live-update effects. |

---

## 5. Lifecycle, Creation, Linking & Background Jobs

### 5.1 Path A (Primary): Create a New Role from a Host (`POST /api/activities/{host_id}/roles`)
- **Permission:** `activity.create` + `activity.edit` on `host.org_id`.
- **Allowed Host statuses:** `DRAFT`, `PUBLISHED`, `ACTIVE`. (Blocked on `COMPLETED`, `ARCHIVED`, `CANCELLED`.)
- **Behavior:**
  - Locks `host_id` `FOR UPDATE`, then existing children `ORDER BY id ASC FOR UPDATE`.
  - Sets `host.role_label = request.host_role_label or "Participant"` if currently `NULL`.
  - Rejects `409 DUPLICATE_ROLE_LABEL` if `lower(btrim(request.role_label))` matches `lower(btrim(effective_host_role_label))` or any existing child's `role_label`.
  - Rejects `409 WALK_IN_ROLE_ALREADY_EXISTS` if `request.entry_mode == WALK_IN` and any cluster member already has `entry_mode == WALK_IN`.
  - Creates child in `DRAFT` with `parent_activity_id = host.id`, `org_id = host.org_id`, `role_label = request.role_label`.
  - Applies `eligible_session_ids` (optional subset materializing prior cluster members when narrowing an `applies_to_all_roles = TRUE` session).
  - Derives `child.start_date` and `child.end_date` from `min(start_time)` / `max(end_time)` of the child's **eligible** Host sessions.

### 5.2 Path B (Retroactive): Link an Existing Standalone Activity (`POST /api/activities/{host_id}/roles/link`)
- **Permission:** `activity.edit` on `host.org_id`.
- **Deadlock-free locking:** Locks `{host_id, child_activity_id}` in **ascending `id` order** `FOR UPDATE`, re-verifies neither has a parent, then locks existing children of `host_id` in ascending `id` order `FOR UPDATE`.
- **All 8 Guardrails (atomic inside transaction):**
  1. `host_id != child_activity_id` and `host.org_id == child.org_id`.
  2. `host.parent_activity_id IS NULL`, `child.parent_activity_id IS NULL`, and `child` has 0 children.
  3. `host.status IN ('DRAFT', 'PUBLISHED', 'ACTIVE')` and `child.status IN ('DRAFT', 'PUBLISHED')`; if `child.status == 'PUBLISHED'`, `host.status` MUST be `'PUBLISHED'` or `'ACTIVE'`.
  4. **Zero attendance history on `child`:** `child` has 0 `AttendanceCheck` rows (valid or invalid), 0 `AttendanceWindow` rows, and 0 `VolunteerScanLog` rows across its sessions.
  5. **At most one `WALK_IN` activity** across the merged cluster.
  6. **Unique case-insensitive `role_label`** across the merged cluster.
  7. **Zero active student overlap** between `{Host} ∪ {existing children}` and `{child}` across PostgreSQL active registrations, active waitlists, active team memberships, **and** any in-flight Redis `activity:{id}:participants` receipts not yet persisted.
  8. **Session migration & job sync:** Delete `child`'s unused `ActivitySession` rows (and their `SessionVolunteer` assignments), set `child.parent_activity_id = host.id`, apply `eligible_session_ids`, derive `child.start_date`/`end_date` from its eligible Host sessions, and reschedule `child`'s APScheduler/team jobs if `child.status == 'PUBLISHED'` (plus reconcile `GRACE` cutoffs if `child` is `TEAM` and its earliest eligible session moved earlier).

### 5.3 Unlinking (`DELETE /api/activities/{host_id}/roles/{child_id}/link`)
- Allowed **only** while `child.status == 'DRAFT'`, `child` has 0 `AttendanceCheck` rows (valid or invalid), and 0 registration/waitlist/team rows.
- Removes `child` from `activity_session_roles`, sets `parent_activity_id = NULL`, clears mirrored `start_date`/`end_date`, and refreshes Redis cluster caches.

### 5.4 Status Lifecycle, Schedule Propagation & APScheduler / Team Job Sync
- **Publishing a Child:** Host MUST already be `PUBLISHED` or `ACTIVE`. Validates ≥1 non-cancelled eligible Host session and derives `first_session_start = min(eligible_sessions.start_time)`. Does not broadcast a duplicate university-wide publish push unless `notify_students=True`. Host publish supports optional `publish_children: bool = False`.
- **Host Status Cascades:** `PUBLISHED -> ACTIVE`, `ACTIVE -> COMPLETED`, `COMPLETED -> ARCHIVED` cascade to non-terminal children (leaving `CANCELLED` children `CANCELLED`). `-> CANCELLED` cascades to ALL non-terminal children (`INDIVIDUAL` and `TEAM`), cancelling active registrations/waitlists/teams and cancelling scheduled jobs.
- **Host Session & Role Eligibility Edits:** Recompute `start_date`/`end_date` for every affected child from its eligible Host sessions, reschedule all time-dependent jobs (including `TEAM` child `GRACE` reconciliation and `schedule_team_activity`), and reject removing a role/session if it has any `AttendanceCheck` row for that role or leaves a `PUBLISHED`/`ACTIVE` child with 0 eligible sessions.

---

## 6. Single-Role Exclusivity, Locking & Redis Protocol

### 6.1 Role Switching Rules
| Prior State in Sibling Activity S | Can Student Join Activity T in Same Cluster? |
|---|---|
| `REGISTERED`, `PENDING_APPROVAL`, `PENDING_PRIORITY` | **NO** (`409 ALREADY_IN_OTHER_ROLE`) |
| Waitlist `WAITING` | **NO** (`409 ALREADY_IN_OTHER_ROLE`) |
| Active Team Member (`left_at IS NULL` in `CONFIRMED`/`GRACE`/`WAITLISTED`) | **NO** (`409 ALREADY_IN_OTHER_ROLE`) |
| `WITHDRAWN`, `REJECTED`, `NOT_SELECTED` | **YES** |
| `CANCELLED` (system/team expiry: `cancelled_by IS NULL`) | **YES** |
| `CANCELLED` (manual organizer removal: `cancelled_by IS NOT NULL`) | **NO** (`403 CANCELLED_FROM_EVENT`) |
| Waitlist `CANCELLED` / `EXPIRED`; Team `WITHDRAWN` / `CANCELLED` / `EXPIRED` | **YES** |
| Organization Block (`BlockService`) | **NO** |

### 6.2 Unified Deadlock-Free & TOCTOU-Free Locking Protocol
All 13 participation and cluster writers acquire the Host root lock first via `lock_cluster_activity(session, target_activity_id)` (looping with TOCTOU re-verification if `parent_activity_id` changed concurrently before locking, then locking `target` if `target != host`), and cross-cluster linking locks `{host_id, child_id}` in ascending ID order.

### 6.3 Redis Cache Strategy, Lua Script & `for-student` Fast Path
- `cluster:{host_id}:members`: Redis SET of `PUBLISHED`/`ACTIVE` activity IDs in the cluster.
- `activity:{id}:config`: adds `cluster_host_id`, `has_db_siblings`, `role_label`.
- `sync_cluster_redis_caches(session, redis_client, host_id)` refreshes cluster membership, configs, and invalidates details/warmed keys across every cluster member.
- `ATOMIC_REGISTRATION_SCRIPT`: checks sibling `KEYS[5..#KEYS]` for active receipts (`REGISTERED`, `WAITLIST`, `PENDING_PRIORITY`) and returns `ALREADY_IN_OTHER_ROLE` without incrementing capacity.
- `registration_worker.py` + `save_atomic_registration`: tri-state outcome (`SAVED`, `OTHER_ROLE_CONFLICT`, `PERMANENT_REJECT`). On `OTHER_ROLE_CONFLICT`, removes the receipt cleanly (`HDEL` + `DECR`, no permanent tombstone) so role switching stays unblocked.
- `GET /api/activities/{id}/for-student`: standalone `INDIVIDUAL` activities stay on the zero-DB Redis fast path; clustered activities route through authoritative DB Phase 2.

---

## 7. Unified Attendance & Walk-In Resolution

All live check-in paths (Volunteer Rotating QR, Volunteer Manual Mark) call `AttendanceService._resolve_cluster_check_in(session, window, student_id)`.

```mermaid
sequenceDiagram
    autonumber
    participant S as Student / Volunteer
    participant A as AttendanceService
    participant DB as PostgreSQL

    S->>A: Check-in on Host window_id (Volunteer QR / Manual)
    A->>DB: Load session, host, eligible_activity_ids for session
    A->>DB: Ensure TEAM siblings current; find active REGISTERED in eligible_activity_ids
    alt Student is REGISTERED in an eligible role
        A->>DB: Insert AttendanceCheck (matched_activity_id = role.id) + ScanLog
        A-->>S: 200 OK (matched_activity_id, role_label)
    else Not registered in eligible role
        A->>DB: Check active sibling role or manual admin CANCELLED in cluster
        alt Active in non-eligible sibling role
            A-->>S: 403 ROLE_NOT_ELIGIBLE_FOR_SESSION
        else Manually cancelled by organizer in sibling
            A-->>S: 403 CANCELLED_FROM_EVENT
        else Eligible for walk-in fallback
            A->>DB: Find PUBLISHED/ACTIVE WALK_IN activity W in eligible_activity_ids
            alt Walk-in role W exists
                A->>DB: Lock Host root FOR UPDATE -> lock W -> lock window (FOR SHARE)
                A->>DB: Re-check no active sibling + BlockService + W live
                A->>DB: Insert ActivityRegistration(W, WALK_IN) + AttendanceCheck(matched_activity_id = W.id)
                A-->>S: 200 OK (matched_activity_id = W.id, role_label = W.role_label)
            else No walk-in role eligible for this session
                A-->>S: 403 NOT_REGISTERED
            end
        end
    end
```

---

## 8. Frozen JSON Wire Contract

### 8.1 Shared Nested Types
- `ParentActivitySummary`: `id`, `title`, `description`, `category`, `org_id`, `org_name`, `status`
- `RelatedRoleSummary`: `id`, `role_label`, `status`, `entry_mode`, `registration_mode`, `max_participants`, `max_teams`, `current_participants`, `confirmed_team_count`, `has_waitlist`, `requires_approval`, `registration_open`, `registration_close`, `start_date`, `end_date`, `eligible_session_ids`
- `OtherActiveRoleInfo`: `activity_id`, `role_label`, `user_state`
- `RoleAttendanceBreakdown`: `activity_id`, `role_label`, `total_registered`, `total_attended`

### 8.2 Endpoints
- `POST /api/activities/{host_id}/roles` (`201 Created` -> `ActivityDetailResponse`)
- `POST /api/activities/{host_id}/roles/link` (`200 OK` -> `ActivityDetailResponse`)
- `DELETE /api/activities/{host_id}/roles/{child_id}/link` (`200 OK` -> `{ unlinked, host_activity_id, child_activity_id }`)
- `GET /api/activities/{activity_id}/roles` (`200 OK` -> `{ host_activity_id, roles }`)
- `PUT /api/activities/{host_id}/sessions/{session_id}/roles` (`200 OK` -> `ActivitySessionResponse`)

### 8.3 Canonical Error Codes (`details.error_code` / `details.code`)
- `ALREADY_IN_OTHER_ROLE` (`409`)
- `CANCELLED_FROM_EVENT` (`403`)
- `ROLE_NOT_ELIGIBLE_FOR_SESSION` (`403`)
- `CHILD_SESSIONS_MANAGED_ON_HOST` (`400`)
- `DUPLICATE_ROLE_LABEL` (`409`)
- `WALK_IN_ROLE_ALREADY_EXISTS` (`409`)
- `OVERLAPPING_REGISTRATIONS` (`409`)
- `VOLUNTEER_VERIFICATION_REQUIRED` (`400`)

---

## 9. Consequences & Trade-offs

- **Pros:** Zero blast radius on standalone activities; reuses all existing Individual, Team, Walk-in, Approval, Priority, and Competition registration mechanics per role; single Host attendance/volunteer flow eliminates duplicate check-in setups; PostgreSQL triggers backstop application-level locking and Redis fast paths.
- **Trade-offs:** Every `ActivitySession` / `.sessions` consumer must use `activity_cluster_service.py` rather than querying `ActivitySession.activity_id` directly; clustered activities bypass the unclustered Redis-only `for-student` fast path and incur one DB read to compute fresh `related_roles` and `other_active_role`; single-instance Redis multi-key Lua assumes co-located keys (if Redis Cluster is adopted later, cluster keys require `{cluster:host_id}` hash tags or DB routing).
