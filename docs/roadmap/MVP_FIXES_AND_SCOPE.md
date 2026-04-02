# MVP Fixes & Scope Lock — Attendance & Student Participation

> **Created**: 2026-02-07  
> **Status**: Planning  
> **Priority**: Lock MVP scope, defer non-critical hardening

---

## Table of Contents

1. [Review Summary](#review-summary)
2. [Fix #1: Attendance Mode Cross-Check](#fix-1-attendance-mode-cross-check-deferred)
3. [Fix #2: Student Participation History Endpoint](#fix-2-student-participation-history-endpoint-mvp)
4. [Model Verification Results](#model-verification-results)
5. [MVP Scope Lock](#mvp-scope-lock)
6. [Implementation Plan](#implementation-plan)

---

## Review Summary

| Issue | Severity | MVP? | Status |
|-------|----------|------|--------|
| Mode cross-check (STATIC_QR vs VOLUNTEER) | Low | ❌ Deferred | Not blocking |
| Student participation history endpoint | Medium | ✅ MVP | Needs implementation |
| N+1 query in participation history | High | ✅ Must avoid | Design correctly from start |
| `start_date`/`end_date` on Activity | N/A | N/A | ✅ Verified — fields EXIST |
| Stamp rule display in history | Low | ❌ Deferred | Skip for MVP |

---

## Fix #1: Attendance Mode Cross-Check (DEFERRED)

### What's Missing

In `app/services/attendance_service.py`:

- **`mark_attendance_with_token()` (line 554)**: Does NOT verify `window.attendance_mode == STATIC_QR`
- **`mark_attendance_volunteer()` (line 668)**: Does NOT verify `window.attendance_mode == VOLUNTEER`

The routing is based purely on `request.type` from the client (`app/api/endpoints/attendance.py` line 336), not validated against the actual window configuration.

### Risk Assessment

**Low risk for MVP** because:

1. Static QR produces a **JWT token** — completely different format from volunteer HMAC tokens
2. Volunteer QR payload contains `window_id`, `volunteer_id`, and HMAC token — the validation via `VolunteerService.validate_volunteer_token()` would fail if mismatched
3. Exploiting this requires deliberate manipulation, not accidental misuse
4. Token format mismatch provides implicit protection

### Fix (Post-MVP)

Add a 2-line guard in each method:

```python
# In mark_attendance_with_token():
if window.attendance_mode != AttendanceMode.STATIC_QR:
    raise ValidationError("This window uses volunteer mode. Use volunteer scanning.")

# In mark_attendance_volunteer():
if window.attendance_mode != AttendanceMode.VOLUNTEER:
    raise ValidationError("This window uses static QR mode. Scan the projected QR code.")
```

### Decision: ⏭️ DEFERRED to post-MVP hardening sprint

---

## Fix #2: Student Participation History Endpoint (MVP)

### What Exists Today

| What | Where | Does What |
|------|-------|-----------|
| `GET /me/registrations` | `app/api/endpoints/student.py` | Returns list of registrations with basic activity info (title, status, dates). **No attendance progress.** |
| `get_student_attendance_progress()` | `app/services/attendance_service.py` (line 1044) | Returns **full attendance breakdown for ONE activity** (per-session, per-window, stamp eligibility). Already avoids N+1 via bulk query. |
| `AttendanceProgressResponse` | `app/schemas/attendance.py` | Schema for single-activity progress. Includes `stamp_status` (optional). |

### What's Missing

**No endpoint** to get a cross-activity overview — a student can't see "I attended 3/5 sessions of Activity A, 1/2 sessions of Activity B" in one call.

### MVP Design Decision: **Option B — Two-Tier Approach**

**Why Option B?**

- Reuses the existing `get_student_attendance_progress()` which is already battle-tested and optimized
- Avoids a massive response payload when a student has many registrations
- Follows existing patterns in the codebase
- Each endpoint stays focused and simple

#### Tier 1: Participation Summary List (NEW)

**Endpoint**: `GET /me/participation-history`  
**Purpose**: Lightweight list of all activities with attendance summary  
**Returns**: Activity title, dates, session count, attended count, completion percentage

#### Tier 2: Activity Detail Drill-down (EXISTS)

**Endpoint**: `GET /activities/{activity_id}/attendance/progress` (already exists)  
**Purpose**: Full per-session, per-window breakdown for one activity  
**Returns**: `AttendanceProgressResponse` (already defined)

### Tier 1 Schema Design

```
ParticipationSummary:
  activity_id: int
  activity_title: str
  activity_status: str              # PUBLISHED, COMPLETED, CANCELLED
  registration_status: str          # REGISTERED
  start_date: datetime              # From Activity.start_date
  end_date: datetime                # From Activity.end_date
  total_sessions: int               # Count of ActivitySessions
  attended_sessions: int            # Sessions where ALL windows scanned
  completion_percentage: float      # attended_sessions / total_sessions * 100

ParticipationHistoryResponse:
  total_activities: int
  activities: list[ParticipationSummary]
```

### Query Strategy (Avoid N+1)

**Single-pass approach** — NOT calling `check_session_completion()` per session per activity:

```
1. Get all registrations for student (with activity eager-loaded)
2. Get ALL activity IDs from registrations
3. Single bulk query: all sessions + windows for those activities
4. Single bulk query: all attendance checks for this student across all those windows
5. In-memory: group by activity → session → window, compute completion
```

This is **2-3 DB queries total**, regardless of how many activities/sessions exist.

### Files to Create/Modify

| File | Action | What |
|------|--------|------|
| `app/schemas/student.py` | Modify | Add `ParticipationSummary` + `ParticipationHistoryResponse` |
| `app/services/student_service.py` | Create or Modify | Add `get_participation_history()` method |
| `app/api/endpoints/student.py` | Modify | Add `GET /me/participation-history` endpoint |

---

## Model Verification Results

These were flagged in the review. Here's what actually exists:

### ✅ `Activity.start_date` / `Activity.end_date` — EXIST

Both fields exist as `datetime` (TZ-aware, optional) on the `Activity` model in `app/models/activity.py`.

### ✅ `ActivityRegistration.activity` — EXISTS

Relationship defined in `app/models/activity_registration.py` (line 108). Can be eager-loaded with `selectinload(ActivityRegistration.activity)`.

### ✅ `Activity.sessions` — EXISTS

Relationship defined on `Activity` model. Points to `ActivitySession`.

### ✅ `ActivitySession.attendance_windows` — EXISTS

Relationship defined in `app/models/activity_session.py` (line 57). Points to `AttendanceWindow`.

### ✅ `ActivitySession.session_date` — EXISTS

Field of type `date`, indexed, on `ActivitySession` model.

### ✅ `AttendanceWindow.attendance_mode` — EXISTS

Field on `AttendanceWindow` model (line 72). Enum: `STATIC_QR` | `VOLUNTEER`. Default: `STATIC_QR`.

### ✅ `AttendanceCheck` unique constraint — EXISTS

Composite unique index on `(window_id, student_id)` — prevents double-scanning.

---

## MVP Scope Lock

### ✅ IN SCOPE (MVP)

| Feature | Notes |
|---------|-------|
| `GET /me/participation-history` | New endpoint — lightweight summary list |
| Attendance progress per activity | Already exists via `GET /activities/{id}/attendance/progress` |
| Session completion = all windows scanned | Existing logic in `_is_session_complete()` |
| Bulk query approach | 2-3 queries regardless of data size |

### ❌ OUT OF SCOPE (Post-MVP)

| Feature | Reason |
|---------|--------|
| Stamp eligibility in history list | Stamps deferred entirely for MVP |
| Stamp rule evaluation | Complex, deferred |
| Attendance mode cross-check hardening | Low risk, implicit protection exists |
| Certificate display in history | Certificates not MVP |
| Filtering/pagination on history | Can add later, unlikely students have 100+ activities |
| Competition results in history | Competition features deferred |

---

## Implementation Plan

### Step 1: Schema (15 min)

Add to `app/schemas/student.py`:

- `ParticipationSummary` — per-activity summary
- `ParticipationHistoryResponse` — wrapper with total count

Keep it simple. No stamps, no certificates, no competition data.

### Step 2: Service Layer (45 min)

Create `get_participation_history()` in student service or attendance service:

1. Query all registrations (REGISTERED only)
2. Bulk-fetch sessions + windows for all relevant activities
3. Bulk-fetch attendance checks for student across all windows
4. In-memory computation of completion stats
5. Return list of `ParticipationSummary`

### Step 3: Endpoint (10 min)

Add `GET /me/participation-history` to `app/api/endpoints/student.py`:

- Auth: `require_student` dependency
- Response: `ParticipationHistoryResponse`
- Thin endpoint — just calls service and returns

### Step 4: Test (20 min)

- Student with 0 registrations → empty list
- Student with multiple activities, partial attendance
- Student with completed activity (all sessions attended)

---

## Decisions (Locked)

| # | Question | Decision |
|---|----------|----------|
| 1 | Include WAITLISTED registrations in history? | ❌ **No** — history is REGISTERED-only |
| 2 | Include CANCELLED registrations? | ✅ **No** — filter out. Student chose to leave. |
| 3 | Where to put the service method? | ✅ **`student_service.py`** — it's a student-facing feature, not attendance logic |
| 4 | Should completion_percentage be 0 for WAITLISTED? | ✅ **Yes** — waitlisted students can't attend, so 0% is accurate |
| 5 | Sort order? | ✅ **By `Activity.start_date` descending** (most recent first) |

> All decisions locked on 2026-02-07. Ready for implementation.
