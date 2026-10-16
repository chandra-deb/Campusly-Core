# Frontend Guide: Volunteer Manual Attendance Entry

## 📋 Overview

This guide explains how to implement **manual attendance entry** for volunteers in the
CAMS frontend (mobile or web). It is framework-agnostic — the API contracts, flows, and
state handling described here apply to any client.

**Use case:** A student is physically present and registered for the activity, but
cannot scan the QR code themselves (dead phone, broken camera, no network, app
issues). A **volunteer assigned to that session** searches for the student by their
university student number and marks the attendance window on their behalf.

**Key properties:**

- Volunteers can only mark students who are **registered for the activity**.
- The marked record is stored exactly like a volunteer QR scan
  (`VOLUNTEER_VERIFIED`) and is fully auditable.
- Attendance can only be marked while the **window is active and within its time
  range** — there is no grace period.
- No new backend permissions or setup are required; these endpoints work with the
  volunteer's existing session authorization.

---

## 🔐 Prerequisites & Authorization

All endpoints below require:

```http
Authorization: Bearer {access_token}
Content-Type: application/json
```

**Permission:** the authenticated user must be an **assigned, active volunteer** for
the session in the path (`{session_id}`). This is the same requirement as the existing
volunteer shift endpoints (`/start`, `/end`, `/scans`, `/status`).

If the user is not an assigned/active volunteer, the API returns `404 Not Found` or
`403 Forbidden` (see [Errors](#-error-handling)).

> **Base URL:** `/api`

---

## 🔄 End-to-End Flow

```
1. Volunteer opens the manual-entry screen for their session.
2. Volunteer types the student's university ID (or name).
        │
        ▼
3. GET /api/sessions/{session_id}/volunteer/registered-students?q=...
   → shows ONLY students registered for the activity.
        │
        ▼
4. Volunteer selects the correct student.
5. Volunteer selects the attendance window to mark.
        │
        ▼
6. POST /api/sessions/{session_id}/volunteer/windows/{window_id}/mark-manual
   body: { "student_number": "STU-2023-0042" }
        │
        ▼
7. On success (200): show confirmation. On 409: already marked. On others: show message.
```

**Recommended UX:** show the list of windows for the session and their open/closed
status first, so the volunteer picks an open window before searching. Window status is
available from the existing stats endpoints (see [Related Endpoints](#-related-endpoints)).

---

## 🔎 Endpoint 1 — Search Registered Students

Search for students **registered for the activity** so the volunteer can pick the
correct one.

```
GET /api/sessions/{session_id}/volunteer/registered-students?q={query}&limit={limit}
```

### Path & Query Parameters

| Parameter | In | Type | Required | Description |
|-----------|----|------|----------|-------------|
| `session_id` | path | `int` | ✅ | The volunteer's session ID |
| `q` | query | `string` | ✅ | Search text (min 2 chars). Matches university student number **or** name (case-insensitive, partial match) |
| `limit` | query | `int` | ❌ | Max results, 1–50 (default `20`) |

> The activity is derived automatically from the volunteer's session — you do **not**
> pass an activity ID. Students without an active registration for the activity are
> **never** returned.

### Success Response (200 OK)

```json
{
  "query": "STU-2023",
  "results": [
    {
      "student_id": 42,
      "university_id": "STU-2023-0042",
      "name": "John Doe",
      "department": "Computer Science",
      "year": 3
    }
  ],
  "total": 1
}
```

| Field | Type | Notes |
|-------|------|-------|
| `query` | `string` | Echo of the search query |
| `results[].student_id` | `int` | Internal Student ID (use for display/selection) |
| `results[].university_id` | `string` | University student number — **this is what you send to mark attendance** |
| `results[].name` | `string` | Student's full name |
| `results[].department` | `string` | Department name |
| `results[].year` | `int` | Current year |
| `total` | `int` | Number of results |

### Error Responses

| Status | When |
|--------|------|
| `401 Unauthorized` | Missing/invalid token |
| `404 Not Found` | Not an assigned volunteer for this session |
| `403 Forbidden` | Volunteer assignment is deactivated |
| `422 Unprocessable Entity` | `q` shorter than 2 characters |

---

## ✅ Endpoint 2 — Manually Mark Attendance

Mark the selected student for a specific attendance window.

```
POST /api/sessions/{session_id}/volunteer/windows/{window_id}/mark-manual
```

### Path Parameters

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `session_id` | `int` | ✅ | The volunteer's session ID |
| `window_id` | `int` | ✅ | Attendance window to mark (must belong to the session) |

### Request Body

```json
{
  "student_number": "STU-2023-0042"
}
```

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `student_number` | `string` | ✅ | University student number of the student to mark (from the search results) |

### Success Response (200 OK)

```json
{
  "success": true,
  "marked_at": "2026-10-14T09:15:23Z",
  "message": "Attendance marked successfully!",
  "verified_by": "Alice Volunteer"
}
```

| Field | Type | Notes |
|-------|------|-------|
| `success` | `bool` | Always `true` on success |
| `marked_at` | `datetime` | Server timestamp when attendance was recorded |
| `message` | `string` | Human-readable success message |
| `verified_by` | `string \| null` | Name of the volunteer who marked it |

---

## ⚠️ Error Handling

All errors use a consistent envelope:

```json
{
  "error": "Conflict Error",
  "message": "This student has already been marked for this window.",
  "details": {
    "error_code": "ALREADY_MARKED",
    "marked_at": "2026-10-14T09:10:00Z"
  }
}
```

`details.error_code` is the stable machine-readable key to branch on — **prefer it over
the message text**, which may change.

### Mark Attendance — Error Matrix

| Status | `error` | `details.error_code` | Meaning / Suggested UI |
|--------|---------|----------------------|------------------------|
| `400` | `Validation Error` | `WINDOW_CLOSED` | Window deactivated. Ask organizer to reopen. |
| `400` | `Validation Error` | `WINDOW_NOT_OPEN` | Window hasn't opened yet (`details.opens_at`). |
| `400` | `Validation Error` | `WINDOW_EXPIRED` | Window's time range has ended (`details.closed_at`). |
| `403` | `Authorization Error` | `NOT_A_VOLUNTEER` | Not an active volunteer for the session. |
| `403` | `Authorization Error` | `NOT_REGISTERED` | Student is not registered for the activity. |
| `404` | `Not Found` | `WINDOW_NOT_FOUND` | Window doesn't exist. Refresh window list. |
| `404` | `Not Found` | `WINDOW_SESSION_MISMATCH` | Window doesn't belong to this session. |
| `404` | `Not Found` | `STUDENT_NOT_FOUND` | No student with that student number. |
| `404` | `Not Found` | `SESSION_NOT_FOUND` | Session no longer exists. |
| `409` | `Conflict Error` | `ALREADY_MARKED` | Already marked. Show `details.marked_at`. Treat as success-ish. |
| `401` | `Authentication Error` | — | Re-authenticate. |
| `422` | — | — | Malformed body (e.g., missing `student_number`). |

### Search — Notable Errors

| Status | Meaning |
|--------|---------|
| `404` | Not an assigned volunteer for the session |
| `403` | Volunteer deactivated |
| `422` | `q` too short |

> **Tip:** A `409 ALREADY_MARKED` is not a failure the volunteer caused — the student
> was already recorded. Show a neutral info state ("Already marked at 09:10") rather
> than a red error.

---

## 🧠 Behavior & Edge Cases

- **Activity-scoped search:** results always exclude students who did not register for
  the activity. You cannot mark them either (`403 NOT_REGISTERED`).
- **Strict time window:** marking is only allowed while the window `is_active` **and**
  the current time is between `opens_at` and `closes_at`. No grace period. If a window
  closed, the organizer must extend/reopen it (president endpoints) before you can mark.
- **Duplicate protection:** one student can be marked at most once per window. The
  duplicate is enforced by the backend (unique constraint + race-safe fallback), so
  concurrent marking the same student returns `409`.
- **Manual vs QR scans:** both produce the same kind of verified attendance record.
  Manual entries are internally distinguishable for auditing (no rotating-token
  interval), but this is transparent to the frontend.
- **Idempotency:** the endpoint is **not** idempotent — re-calling after success returns
  `409`. Cache the result and disable the button while a request is in flight.
- **Student number vs student_id:** the search returns both, but the mark endpoint uses
  `student_number` (the university ID string), not the internal numeric `student_id`.

---

## 🎯 Suggested UI / UX

1. **Window selector** — list the session's windows with open/closed/expired badges.
   Disable selection of non-open windows (or allow selection but warn that marking is
   only possible while open).
2. **Debounced search** — call the search endpoint after ≥2 characters, debounce
   ~300ms. Show student number + name so the volunteer can disambiguate.
3. **Confirm step** — show "Mark {name} ({university_id}) for Window {n}?" before
   submitting, to avoid mis-taps.
4. **In-flight state** — disable the confirm button while the POST is pending.
5. **Result handling:**
   - `200` → success toast + clear search / return to list.
   - `409` → info state "Already marked at {marked_at}".
   - `403 NOT_REGISTERED` → "This student isn't registered for this activity."
   - `400` window errors → "This window is closed" + refresh window status.
6. **No results** → "No registered student found with that number."

---

## 🔗 Related Endpoints

Useful for building the screen around this feature:

| Purpose | Endpoint | Permission |
|---------|----------|------------|
| List all registered students + scan status for a window | `GET /api/attendance/activities/{activity_id}/windows/{window_id}/stats` | President |
| Session aggregate stats | `GET /api/attendance/activities/{activity_id}/sessions/{session_id}/stats` | President |
| Your shift status / active windows | `GET /api/sessions/{session_id}/volunteer/status` | Volunteer |
| Poll recent scans | `GET /api/sessions/{session_id}/volunteer/scans?window_id=...` | Volunteer |

> The volunteer's session → activity mapping is available from the volunteer shift
> status/home endpoints; you'll need `activity_id` only if you want to reuse the
> president stats endpoints for a fuller roster view.

---

## 🧪 Example Requests

### cURL

```bash
# Search registered students
curl -X GET \
  "https://<host>/api/sessions/123/volunteer/registered-students?q=STU-2023-0042" \
  -H "Authorization: Bearer $TOKEN"

# Manually mark attendance
curl -X POST \
  "https://<host>/api/sessions/123/volunteer/windows/456/mark-manual" \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"student_number": "STU-2023-0042"}'
```

### Generic Fetch (JavaScript / pseudocode)

```ts
// 1. Search
const searchRes = await fetch(
  `/api/sessions/${sessionId}/volunteer/registered-students?q=${encodeURIComponent(query)}`,
  { headers: { Authorization: `Bearer ${token}` } }
);
const { results } = await searchRes.json();

// 2. Mark
const markRes = await fetch(
  `/api/sessions/${sessionId}/volunteer/windows/${windowId}/mark-manual`,
  {
    method: "POST",
    headers: {
      Authorization: `Bearer ${token}`,
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ student_number: selected.university_id }),
  }
);

if (markRes.ok) {
  const { marked_at, verified_by } = await markRes.json();
  showSuccess(marked_at, verified_by);
} else {
  const { details, message } = await markRes.json();
  switch (details?.error_code) {
    case "ALREADY_MARKED":
      showInfo(`Already marked at ${details.marked_at}`);
      break;
    case "NOT_REGISTERED":
      showError("This student isn't registered for this activity.");
      break;
    case "WINDOW_CLOSED":
    case "WINDOW_EXPIRED":
    case "WINDOW_NOT_OPEN":
      showError("This attendance window isn't open.");
      break;
    default:
      showError(message);
  }
}
```

---

## ✅ Integration Checklist

- [ ] Manual-entry screen is only shown to users recognized as volunteers for the session.
- [ ] Search is debounced and requires ≥ 2 characters.
- [ ] Search results are rendered with `university_id` + `name`.
- [ ] Mark request sends `student_number` (from `university_id`).
- [ ] In-flight requests disable the submit button.
- [ ] `409 ALREADY_MARKED` handled as a non-error info state.
- [ ] Window open/closed status is refreshed after window-related errors.
- [ ] `details.error_code` (not message text) drives error branching.
- [ ] Bearer token attached to both calls.
