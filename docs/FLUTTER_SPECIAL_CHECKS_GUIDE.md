# Frontend Guide: Special Student Checks (Activity-Wide)

## Overview

A new feature lets volunteers mark students as **SPECIAL** for an *entire
activity* (not per session/day). The direction of scanning is **reversed**
compared to the existing volunteer attendance flow:

| Existing volunteer flow | New special check flow |
|---|---|
| Volunteer shows rotating QR, students scan it | **Student shows rotating QR, volunteer scans it** |
| Session/window-scoped | **Activity-wide** |
| Creates an AttendanceCheck | Creates a SpecialCheck (flag only, never affects stamps) |

### Who does what

- **President** — opens/closes the activity's "special check window" (manual
  open/close, no fixed times), and sees the live list of marked students.
- **Student** — must be REGISTERED for the activity. Opens "My Special QR"
  and shows a rotating QR (30-second rotation) on their phone.
- **Volunteer** — any **on-shift** session volunteer of the activity (no new
  assignment needed) scans the student's QR, or marks manually by university
  student ID / name.

Being marked special is a **flag only** — it does not affect attendance,
stamps, or certificates.

---

## API Endpoints

All activity-scoped routes are under `/api/activities/{activity_id}/special-checks`.

### President (requires president of the owning organization)

| Method | Path | Description |
|---|---|---|
| POST | `/activities/{id}/special-checks/window/open` | Open the window (409 if already open) |
| POST | `/activities/{id}/special-checks/window/close` | Close the window (clears all student QR secrets) |
| GET  | `/activities/{id}/special-checks/window` | Window status + `total_marked` |
| GET  | `/activities/{id}/special-checks` | List all marked students (newest first) |

### Student (requires registered student login)

| Method | Path | Description |
|---|---|---|
| POST | `/activities/{id}/special-checks/my-qr` | Activate/refresh your rotating QR |
| GET  | `/me/special-checks` | Your "Marked Special" history |

### Volunteer (requires being ON SHIFT for any session of the activity)

| Method | Path | Description |
|---|---|---|
| GET  | `/activities/{id}/special-checks/volunteer/status` | Is the window open? (poll ~10s) |
| POST | `/activities/{id}/special-checks/scan` | Scan the student's QR payload |
| POST | `/activities/{id}/special-checks/mark-manual` | Mark by university student ID |
| GET  | `/activities/{id}/special-checks/volunteer/registered-students?q=` | Search registered students |

---

## Student Side: Rendering the Rotating QR (30s)

Call `POST /activities/{id}/special-checks/my-qr` when the student opens the
page. Response:

```json
{
  "student_id": 456,
  "activity_id": 789,
  "activity_title": "Annual Hackathon",
  "secret_key": "8f14b2...64 hex chars...",
  "rotation_interval_seconds": 30,
  "server_time": 1731790000,
  "window_opened_at": "2026-11-16T14:00:00Z"
}
```

Keep `secret_key` **in memory only** (never persist it). Then render the QR
exactly like the volunteer QR flow, with these differences:

- Payload for HMAC = `"{student_id}:{activity_id}:{interval}"` (NOT
  `student:window:interval`), `interval = floor(unix_time / 30)`
- token = first **16 hex chars** of `HMAC-SHA256(secret_key, payload)`
- **QR image encodes**: `"{student_id}:{activity_id}:{token}"`
  (e.g. `"456:789:a50fedd42690fede"`)

Dart sketch:

```dart
import 'dart:convert';
import 'package:crypto/crypto.dart';

String token(String secretKey, int studentId, int activityId, int interval) {
  final payload = utf8.encode('$studentId:$activityId:$interval');
  final digest = Hmac(sha256, utf8.encode(secretKey)).convert(payload);
  return digest.toString().substring(0, 16); // 16 hex chars
}

String qrPayload(int studentId, int activityId, int interval) =>
    '$studentId:$activityId:${token(secretKey, studentId, activityId, interval)}';
```

UI behavior:

- Re-render the QR every 30 seconds. Use `server_time` to compute the phase so
  rotation aligns with the server (same technique as the volunteer QR).
- Show a countdown ring (30 → 0).
- If the API returns 400 ("window not open" / "not registered"), show the
  message instead of a QR.
- Re-calling `my-qr` issues a **fresh secret** — fine to call again (e.g.
  phone switch); it invalidates the previously displayed QR.

Clock drift matters: call the time-sync endpoint when opening the page —
reuse the existing volunteer pattern (`POST /sessions/{id}/volunteer/time-check`),
or just trust `server_time` from the activation response.

---

## Volunteer Side: Scanning

1. Pick the activity (from your assigned sessions).
2. Poll `GET .../volunteer/status` — only scan while `window_open == true`.
3. Scan the student's QR → you get the raw payload string
   `"{student_id}:{activity_id}:{token}"`.
4. `POST .../scan` with `{"qr_payload": "<the string>"}`.

Success (new mark):

```json
{
  "status": "MARKED",
  "message": "John Doe is now marked special for this activity.",
  "student": { "student_id": 456, "university_id": "STU-2023-0042", "name": "John Doe", "department": "CS", "year": 3 },
  "method": "QR_SCAN",
  "marked_at": "2026-11-16T15:02:11Z",
  "marked_by_name": "Alice"
}
```

Duplicate (not an error):

```json
{ "status": "ALREADY_MARKED", "message": "John Doe was already marked special...", "marked_at": "...", "marked_by_name": "Bob" }
```

400 errors (show the message verbatim to the volunteer):

- window not open
- QR expired / invalid (ask the student to refresh — rotates every 30s)
- QR is for a different activity
- student not registered

### Manual mark (dead phone / broken camera)

1. `GET .../volunteer/registered-students?q=<student number or name>` — results
   are restricted to students **registered for the activity**.
2. `POST .../mark-manual` with `{"student_number": "STU-2023-0042"}`.
   Same `MARKED` / `ALREADY_MARKED` response shape as scanning.

---

## President Side

- Open: `POST .../window/open` → do this at the venue desk when special
  checking starts. 409 means it's already open.
- Close: `POST .../window/close` → every student QR shown right now becomes
  invalid instantly; marks are kept.
- Live view: poll `GET .../special-checks` for the marked list (name,
  university ID, time, method, marking volunteer).

---

## Backend Behavior Notes (for future maintenance)

- Models: `SpecialCheckWindow`, `SpecialQrKey`, `SpecialCheck`
  (`app/models/special_check*.py`); service in
  `app/services/special_check_service.py`; token math in
  `app/utils/special_qr_token.py` (30s rotation, ±1 grace interval,
  timing-safe compare).
- Uniqueness: one open window per activity (partial unique index); one mark
  per (activity, student). Duplicates return `ALREADY_MARKED`, never 409.
- Closing the window clears `special_qr_keys.secret_key` for the activity —
  the mirror of `end_shift` in the volunteer flow.
- Activation and marking hold a shared PostgreSQL window lock until commit;
  closing takes an exclusive lock before clearing keys. Scanning also requires
  the key to belong to the currently open window, so keys left active by an
  older backend cannot be reused after reopening.
- Concurrent marks use an atomic insert and return the original mark to the
  losing request. QR activation uses an atomic upsert; reopening reports the
  existing activity-wide mark count.
- Special marks are intentionally **not** connected to the stamp engine.
