# User & Student API

## Overview
This API group handles student-specific endpoints allowing the current authenticated student to interact with their own profile and connected resources.

Currently, all student actions are mapped exclusively through the `/me` namespace. This prevents profile-sniffing and enforces strict resource isolation — users cannot query parameters for other students unless they hold administrative or presidency roles.

## Endpoints

### GET /me/registrations
**Summary:** Get the current student's registrations and waitlist entries.

**Auth:** `student` (Requires a valid JWT linked to a `User` with `user_type = STUDENT`)

**Query Parameters:**
| Field | Type | Required | Description |
|-------|------|----------|-------------|
| include_withdrawn | boolean | No | Include withdrawn and cancelled registrations (default: `False`) |

**Response:** `200 OK`
```json
{
  "registrations": [
    {
      "activity_id": 1,
      "title": "Annual Hackathon",
      "status": "REGISTERED",
      "registered_at": "2026-04-01T10:00:00Z"
    }
  ],
  "waitlist_entries": [
    {
      "activity_id": 2,
      "title": "Machine Learning Workshop",
      "position": 3,
      "waitlist_at": "2026-04-02T14:30:00Z"
    }
  ],
  "total_registered": 1,
  "total_waitlisted": 1
}
```

**Errors:**
- `401 Unauthorized` — Invalid or missing authentication token.
- `403 Forbidden` — Access denied (User is an ADMIN, not a STUDENT).

---

### GET /me/participation-history
**Summary:** Get a lightweight summary of all activities the student has registered for, including attendance completion stats.

**Auth:** `student`

**Response:** `200 OK`
```json
{
  "history": [
    {
      "activity_id": 1,
      "title": "Annual Hackathon",
      "status": "COMPLETED",
      "registration_status": "REGISTERED",
      "dates": ["2026-03-10", "2026-03-11"],
      "sessions_total": 4,
      "sessions_attended": 4,
      "completion_percentage": 100.0
    }
  ]
}
```

**Errors:**
- `401 Unauthorized` — Invalid token.
- `403 Forbidden` — Access denied.

---

### GET /me/volunteer-window
**Summary:** Get the current live or upcoming volunteer window for the home quick action dashboard. Used to immediately jump to scanning mode if the student is assigned as a volunteer.

**Auth:** `student`

**Response:** `200 OK`
```json
{
  "has_active_window": true,
  "windowDetails": {
    "activity_id": 1,
    "title": "Registration Booth",
    "role": "SCANNER",
    "start_time": "2026-04-02T08:00:00Z",
    "end_time": "2026-04-02T12:00:00Z"
  }
}
```

**Errors:**
- `401 Unauthorized` — Invalid token.
- `403 Forbidden` — Access denied.
