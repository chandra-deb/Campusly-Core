# Registration API

## Overview
Endpoints for student registration and waitlist management. These endpoints use a high-concurrency atomic logic to ensure fairness and speed.

---

## Endpoints

### POST /api/activities/{id}/register
**Summary:** Register for an activity (Atomic)

**Auth:** Student only 🟢

**Description:** 
Performs an atomic spot allocation using Redis Lua. Returns the final status (REGISTERED or WAITLIST) immediately.

**Response:** `201 Created`
```json
{
  "status": "REGISTERED",
  "ticket_number": 105,
  "registered_at": "2025-12-26T13:00:00.123456Z",
  "activity_id": 10,
  "student_id": 5,
  "message": "Successfully registered!"
}
```

**Errors:**
- `400` — Activity is full (no waitlist spots left).
- `403` — Registration closed or activity not published.
- `409` — Already registered.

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

## Data Models

### RegistrationAtomicResponse
```json
{
  "status": "string (REGISTERED | WAITLIST)",
  "ticket_number": "int",
  "registered_at": "datetime",
  "activity_id": "int",
  "student_id": "int",
  "message": "string"
}
```
