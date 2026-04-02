# Registration API

## Overview
Registration is hybrid and track-aware.

- Same endpoint: `POST /api/activities/{id}/register`
- Two execution modes:
  - Atomic mode (no body): Redis + Lua high-concurrency path
  - Track mode (body with `track_id`): PostgreSQL transactional path with per-track policies
- Team-enabled tracks do not use individual registration. They use `/api/activities/{id}/teams/*` endpoints.

---

## Endpoints

### POST /api/activities/{id}/register
**Summary:** Register for an activity (Hybrid)

**Auth:** Student only 🟢

**Description:**
Uses request shape to decide flow:

- **No body** -> atomic activity-level allocation.
- **Body with `track_id`** -> track-level policy flow.

Both modes currently return `RegistrationAtomicResponse`.

#### Mode A: Atomic (no request body)

**Behavior:**
- Validates activity publication and registration window.
- Executes Redis Lua script for atomic capacity and idempotency.
- Pushes persistence event to Redis Stream worker.

**Typical statuses:** `REGISTERED`, `WAITLIST`, `PENDING_PRIORITY`.

**Example Response (`201 Created`):**
```json
{
  "status": "REGISTERED",
  "ticket_number": 105,
  "waitlist_position": null,
  "registered_at": "2026-04-03T13:00:00.123456Z",
  "activity_id": 10,
  "student_id": 5,
  "message": "Successfully registered!",
  "is_priority_activity": false,
  "is_student_priority": false,
  "final_position_at": null,
  "used_member_invite": false
}
```

#### Mode B: Track registration (body with `track_id`)

**Request Body:**
| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `track_id` | integer | Yes | Selected registration track |
| `answers` | object | No | Questionnaire answers keyed by question id |

**Behavior:**
- Validates selected track belongs to the activity and is active.
- Validates questionnaire answers against track schema.
- Applies track policy:
  - `requires_approval=true` -> create `PENDING_APPROVAL`
  - `requires_approval=false` -> direct `REGISTERED` or `WAITLIST` using per-track row lock/capacity
- Rejects individual registration for team-enabled tracks.

**Example Response (`201 Created`, approval-required track):**
```json
{
  "status": "PENDING_APPROVAL",
  "ticket_number": 501,
  "waitlist_position": null,
  "registered_at": "2026-04-03T13:00:00.123456Z",
  "activity_id": 10,
  "student_id": 5,
  "message": "Application submitted. Waiting for president approval.",
  "is_priority_activity": false,
  "is_student_priority": false,
  "final_position_at": null,
  "used_member_invite": false
}
```

**Errors:**
- `400` — Validation/state issues (track full with no waitlist, invalid questionnaire, team track via wrong endpoint)
- `403` — Registration closed or activity not published
- `404` — Activity or track not found
- `409` — Already registered/already on waitlist

---

### GET /api/activities/{id}/tracks
**Summary:** List registration tracks for an activity

**Auth:** Authenticated user (inactive tracks require owner role)

**Description:**
Returns track metadata including `requires_approval`, capacity, waitlist settings, and questionnaire schema.

---

### POST /api/activities/{id}/tracks
**Summary:** Create registration track

**Auth:** President/Admin activity owner

---

### PATCH /api/activities/{id}/tracks/{track_id}
**Summary:** Update registration track

**Auth:** President/Admin activity owner

---

### GET /api/activities/{id}/registrations/pending
**Summary:** List pending applications

**Auth:** President/Admin activity owner

---

### POST /api/activities/{id}/registrations/{registration_id}/approve
**Summary:** Approve pending application

**Auth:** President/Admin activity owner

---

### POST /api/activities/{id}/registrations/{registration_id}/reject
**Summary:** Reject pending application

**Auth:** President/Admin activity owner

---

### PATCH /api/activities/{id}/registrations/me/pending-answers
**Summary:** Update my pending questionnaire answers

**Auth:** Student only 🟢

---

### GET /api/activities/{id}/for-student
**Summary:** Get activity details with student registration status

**Auth:** Student only 🟢

**Description:**
Returns activity details plus the student's personal state. This endpoint is enhanced to check for Redis receipts (syncing state).

**Registration Status Object:**
| Field | Type | Description |
|-------|------|-------------|
| user_state | string | `REGISTERED`, `WAITLISTED`, `NOT_REGISTERED`, `PREVIOUSLY_WITHDRAWN` |
| activity_state | string | `REGISTRATION_OPEN`, `REGISTRATION_CLOSED`, `CAPACITY_FULL`, etc. |
| is_pending | boolean | `true` if record is still syncing to Postgres. Actions are locked. |
| waitlist_position | int | User's place in line (if waitlisted). |

**Example Response (Syncing State):**
```json
{
  "id": 10,
  "title": "Hackathon 2025",
  "registration_status": {
    "user_state": "REGISTERED",
    "activity_state": "REGISTRATION_OPEN",
    "is_pending": true,
    "actions": {
      "can_withdraw": false,
      "can_leave_waitlist": false,
      "can_register": false
    }
  }
}
```

---

### POST /api/activities/{id}/withdraw
**Summary:** Withdraw from an activity

**Auth:** Student only 🟢

**Description:**
Permanently withdraws the student from the activity. Allowed only after the 10-minute sync window has expired (`is_pending: false`).

**Response:** `200 OK`
```json
{
  "success": true,
  "message": "Successfully withdrawn from the activity.",
  "registration_id": 101
}
```

---

### GET /api/me/registrations
**Summary:** Get current student's registrations

**Auth:** Student only 🟢

**Response:** `200 OK`
```json
{
  "registrations": [...],
  "waitlist_entries": [...],
  "total_registered": 2,
  "total_waitlisted": 1
}
```

---

### Team-Mode Note

If a track has `team_mode_enabled=true`, use team APIs:

- `POST /api/activities/{id}/teams`
- `POST /api/activities/{id}/teams/join`
- `POST /api/activities/{id}/teams/{team_id}/submit`
- Review endpoints under `GET/POST /api/activities/{id}/teams/*`

## Data Models

### RegistrationAtomicResponse
```json
{
  "status": "string (REGISTERED | WAITLIST | PENDING_PRIORITY | PENDING_APPROVAL)",
  "ticket_number": "int",
  "waitlist_position": "int | null",
  "registered_at": "datetime",
  "activity_id": "int",
  "student_id": "int",
  "message": "string",
  "is_priority_activity": "bool",
  "is_student_priority": "bool",
  "final_position_at": "datetime | null",
  "used_member_invite": "bool"
}
```

## Related Docs

- `docs/features/activity-registration.md` (codebase-verified full architecture)
- `docs/architecture/activity-registration.md` (system-level architecture view)
- `docs/api/team-registration.md` (team-mode contract)
