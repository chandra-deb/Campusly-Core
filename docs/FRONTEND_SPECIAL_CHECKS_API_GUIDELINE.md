# Frontend API Guideline: Special Student Checks (Activity-Wide)

> **Audience:** Web / mobile frontend teams (framework-agnostic). This document
> describes the HTTP contracts, client-side responsibilities, and state/edge-case
> handling for the Special Student Check feature. It is derived from the
> authoritative backend code (`app/api/endpoints/special_checks.py`,
> `app/schemas/special_check.py`, `app/services/special_check_service.py`, and
> `app/utils/special_qr_token.py`). For a Flutter/Dart-specific implementation,
> see `docs/FLUTTER_SPECIAL_CHECKS_GUIDE.md`.

---

## 1. Overview

A Special Check lets a volunteer flag a student as **SPECIAL for an entire
activity** (not per session/day). The scanning direction is the **reverse** of the
normal volunteer attendance flow:

| Normal volunteer attendance | Special check |
|---|---|
| Volunteer shows a rotating QR; students scan it | **Student shows a rotating QR; volunteer scans it** |
| Session / window scoped | **Activity-wide** |
| Creates an AttendanceCheck (affects stamps) | Creates a SpecialCheck — **flag only, never affects stamps/attendance/certificates** |

**Three roles drive the flow:**

- **President** — opens/closes the activity's "special check window" manually
  (no fixed times) and watches the live list of marked students.
- **Student** — must be **registered** for the activity; activates a rotating QR
  (30-second rotation) on their phone and shows it to a volunteer.
- **Volunteer** — any **on-shift session volunteer** of the activity (uses their
  existing assignment; no new assignment needed) scans the student's QR or marks
  them manually by university student ID.

> A "mark" is a flag. Do **not** present it to users as attendance, a stamp, or a
> certificate requirement.

---

## 2. Conventions

- **Base URL:** `/api`
- **Authentication:** every endpoint requires `Authorization: Bearer {access_token}`
- **Content type:** `application/json` on request bodies
- **Activity ID** is always the internal numeric `activity_id` in the path.
- **Timestamps** are UTC ISO-8601 strings (e.g. `2026-11-16T15:02:11Z`), except
  `server_time`, which is a Unix timestamp in **seconds**.
- `student_id` is always the **internal numeric ID**. The university-issued ID is
  called `university_id` (in responses) / `student_number` (in request bodies).

### Permission matrix

| Endpoint | President | Student | Volunteer |
|---|:---:|:---:|:---:|
| Window open / close / status / marks list | ✅ | — | — |
| Activate my QR / my history | — | ✅ | — |
| Volunteer status / preview / scan / manual mark / student search | — | — | ✅ |

- President = active president of the activity's owning organization.
- Student endpoints require the student to be **registered** for the activity
  (for QR activation) — `my-qr` returns `400` otherwise.
- Volunteer endpoints require an **on-shift** session volunteer for the activity:
  not assigned → `404`, deactivated assignment → `403`, assigned but not on
  shift → `400`.

---

## 3. Endpoint Reference

All activity-scoped routes are under
`/api/activities/{activity_id}/special-checks`. The student history route is
under `/api/me`.

### 3.1 President — window lifecycle

#### `POST /api/activities/{id}/special-checks/window/open` — `201 Created`

Opens the window. While open, students can activate QRs and volunteers can scan.

```json
{
  "message": "Special check window opened. Students can now show their QR codes.",
  "window": { "...SpecialCheckWindowResponse...": "" }
}
```

`409 Conflict` if a window is already open.

#### `POST /api/activities/{id}/special-checks/window/close` — `200 OK`

Closes the window and **immediately invalidates every student QR** (server clears
all QR secrets). Marks are kept.

```json
{
  "message": "Special check window closed. All student QR codes were invalidated.",
  "window": { "...SpecialCheckWindowResponse...": "" },
  "total_marked": 2
}
```

`400` if there is no open window.

#### `GET /api/activities/{id}/special-checks/window` — `200 OK`

Returns the open window, or the most recent closed one. If a window was never
created, a synthetic "never opened" state is returned (`id: 0`, `is_open: false`,
`total_marked: 0`) — **treat `id: 0` as "no real window yet"**.

`SpecialCheckWindowResponse`:

| Field | Type | Notes |
|---|---|---|
| `id` | `int` | Window ID (`0` = never opened) |
| `activity_id` | `int` | Activity ID |
| `is_open` | `bool` | `true` while scanning is allowed |
| `opened_at` | `datetime` | When opened |
| `closed_at` | `datetime \| null` | When closed |
| `opened_by_user_id` | `string \| null` | President who opened it |
| `total_marked` | `int` | Students marked so far (all marks for the activity) |

#### `GET /api/activities/{id}/special-checks` — `200 OK`

Returns all marks, **newest first**, with who marked them and how.

`SpecialChecksListResponse`:

```json
{
  "activity_id": 789,
  "activity_title": "Annual Hackathon",
  "window_open": true,
  "total": 2,
  "checks": [
    {
      "special_check_id": 12,
      "student_id": 456,
      "university_id": "STU-2023-0042",
      "name": "John Doe",
      "department": "CS",
      "year": 3,
      "method": "QR_SCAN",
      "marked_at": "2026-11-16T15:02:11Z",
      "marked_by_name": "Alice",
      "is_valid": true
    }
  ]
}
```

| Field | Type | Notes |
|---|---|---|
| `window_open` | `bool` | Whether a window is currently open |
| `total` | `int` | Number of marks in `checks` |
| `checks[].method` | `string` | `"QR_SCAN"` or `"MANUAL"` |
| `checks[].marked_by_name` | `string \| null` | Marking volunteer's name (if resolved) |
| `checks[].is_valid` | `bool` | `false` if the mark was invalidated |

---

### 3.2 Student — rotating QR and history

#### `POST /api/activities/{id}/special-checks/my-qr` — `200 OK`

Activates (or refreshes) the student's rotating QR. Requirements: window open +
student registered for the activity.

`ActivateSpecialQrResponse`:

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

| Field | Type | Notes |
|---|---|---|
| `secret_key` | `string` | 64-char HMAC secret — **keep in memory only; never persist or log** |
| `rotation_interval_seconds` | `int` | Always `30` |
| `server_time` | `int` | Current server Unix time (seconds) — use to sync rotation phase |

**`400`** if the window is not open or the student is not registered; **`404`** if
the activity does not exist. Re-calling issues a **fresh secret** — any QR shown
from a previous call stops working (safe when switching phones).

#### `GET /api/me/special-checks` — `200 OK`

The student's "Marked Special" history across all activities, newest first.

```json
{
  "total": 1,
  "checks": [
    {
      "activity_id": 789,
      "activity_title": "Annual Hackathon",
      "method": "QR_SCAN",
      "marked_at": "2026-11-16T15:02:11Z",
      "marked_by_name": "Alice"
    }
  ]
}
```

---

### 3.3 Volunteer — status, scanning, manual mark

#### `GET /api/activities/{id}/special-checks/volunteer/status` — `200 OK`

Poll this (e.g. every ~10s) to learn whether the president has opened the window
and whether you are on shift. `VolunteerSpecialStatusResponse`:

```json
{
  "is_on_shift": true,
  "window_open": true,
  "activity_id": 789,
  "activity_title": "Annual Hackathon",
  "server_time": 1731790000,
  "total_marked": 2
}
```

`404` if not assigned as a volunteer for the activity; `403` if the assignment
was deactivated. (The dependency guarantees `is_on_shift: true` on success.)

#### `POST /api/activities/{id}/special-checks/preview` — `200 OK`

**Optional confirmation step before scanning.** Resolve the student's QR into
their details *without creating any mark*, so the volunteer can show a confirm
popup before calling `.../scan`. This endpoint **validates the QR exactly like
`.../scan`** (same dependency, same payload, same 400 errors) but is a **pure
read** — it never inserts a `SpecialCheck`.

Request body — `ScanSpecialQrRequest` (reused verbatim from the scan endpoint):

```json
{ "qr_payload": "456:789:a50fedd42690fede" }
```

| Field | Type | Constraints |
|---|---|---|
| `qr_payload` | `string` | Raw `"{student_id}:{activity_id}:{token}"`; length 10–100; send the scanned text **verbatim** |

Response — `PreviewSpecialQrResponse`. `ELIGIBLE`:

```json
{
  "status": "ELIGIBLE",
  "message": "Jane Doe can be marked special for this activity.",
  "student": {
    "student_id": 456,
    "university_id": "STU-2023-0042",
    "name": "Jane Doe",
    "department": "CS",
    "year": 3
  },
  "marked_at": null,
  "marked_by_name": null
}
```

`ALREADY_MARKED` (already on the list — note the original mark's details):

```json
{
  "status": "ALREADY_MARKED",
  "message": "Jane Doe was already marked special for this activity.",
  "student": {
    "student_id": 456,
    "university_id": "STU-2023-0042",
    "name": "Jane Doe",
    "department": "CS",
    "year": 3
  },
  "marked_at": "2026-11-16T15:02:11Z",
  "marked_by_name": "Alice"
}
```

| Field | Type | Notes |
|---|---|---|
| `status` | `"ELIGIBLE" \| "ALREADY_MARKED"` | Unlike scan, there is no `MARKED` status and no `method` field |
| `message` | `string` | Volunteer-friendly text |
| `student` | `SpecialStudentInfo` | Internal `student_id` plus `university_id`, `name`, `department`, `year` |
| `marked_at` | `datetime \| null` | `null` when `ELIGIBLE`; the **original** mark time when `ALREADY_MARKED` |
| `marked_by_name` | `string \| null` | `null` when `ELIGIBLE`; the **original** volunteer when `ALREADY_MARKED` |

**Client flow:** call `POST .../preview` on QR decode → show the confirm popup
with `student` (and, for `ALREADY_MARKED`, the original `marked_at` /
`marked_by_name`) → on confirm, call `POST .../scan` with the **same raw
`qr_payload`** (do not re-encode or modify it). If the user cancels, nothing has
been created. Because the QR rotates every 30s, the token may expire between
preview and scan — handle a `400` from scan by asking the student to refresh
their QR. Non-volunteer / off-shift callers are rejected by the shared
dependency (`404` / `403` / `400`) with **no student detail leaked**.

`400` for: window closed, malformed payload, wrong activity, invalid/expired QR,
student not registered — identical messages to `.../scan`. See §7.

#### `POST /api/activities/{id}/special-checks/scan` — `200 OK`

Submit the raw string decoded from the student's QR. The web frontend uses
[`html5-qrcode`](https://github.com/mebjas/html5-qrcode) for scanning — see
[§3.4](#34-volunteer-qr-scanner-html5-qrcode). Its decoded text is sent verbatim
as `qr_payload`; no client-side parsing is required.

Request body — `ScanSpecialQrRequest`:

```json
{ "qr_payload": "456:789:a50fedd42690fede" }
```

| Field | Type | Constraints |
|---|---|---|
| `qr_payload` | `string` | Raw `"{student_id}:{activity_id}:{token}"`; length 10–100 |

Response — `ScanSpecialQrResponse` (same shape for both outcomes):

```json
{
  "status": "MARKED",
  "message": "John Doe is now marked special for this activity.",
  "student": {
    "student_id": 456,
    "university_id": "STU-2023-0042",
    "name": "John Doe",
    "department": "CS",
    "year": 3
  },
  "method": "QR_SCAN",
  "marked_at": "2026-11-16T15:02:11Z",
  "marked_by_name": "Alice"
}
```

- `status: "MARKED"` — a new mark was created.
- `status: "ALREADY_MARKED"` — **not an error** (HTTP `200`). The response contains
  the *original* mark details (`marked_at`/`marked_by_name` may be from an earlier
  time/volunteer). Show a neutral info state, not a red error.

`400` for: window closed, malformed payload, wrong activity, invalid/expired QR,
student not registered. See §7.

#### `POST /api/activities/{id}/special-checks/mark-manual` — `200 OK`

Fallback when the student cannot show a QR (dead phone / broken camera). Only
**registered** students can be marked. Request:

```json
{ "student_number": "STU-2023-0042" }
```

`student_number` is the **university ID string** (1–50 chars), not the internal
numeric `student_id`. Response is the same `ScanSpecialQrResponse` shape with
`method: "MANUAL"`. `404` if no student has that ID; `400` if the window is closed
or the student is not registered.

#### `GET /api/activities/{id}/special-checks/volunteer/registered-students` — `200 OK`

Search students **registered for the activity** to support manual marking.

| Parameter | In | Type | Notes |
|---|---|---|---|
| `q` | query | `string` | Required, **min 2 chars**; matches university ID or name |
| `limit` | query | `int` | 1–50, default `20` |

`StudentSearchResponse`:

```json
{
  "query": "STU-2023",
  "results": [
    { "student_id": 42, "university_id": "STU-2023-0042", "name": "John Doe", "department": "CS", "year": 3 }
  ],
  "total": 1
}
```

Debounce input (~300ms); unregistered students are never returned. `422` if
`q` is shorter than 2 characters.

### 3.4 Volunteer QR scanner (`html5-qrcode`)

**Decision:** the web frontend uses
[`html5-qrcode`](https://github.com/mebjas/html5-qrcode) for the volunteer
scanning side (`npm install html5-qrcode`). It decodes the student's on-screen QR
in the browser and hands back the raw text.

Key points for this integration:

- The library is used **only for scanning** (volunteer side). The student side
  *generates* its QR locally from the `secret_key` (see §4) — use a QR-image
  library for that, not `html5-qrcode`.
- `decodedText` is exactly `"{student_id}:{activity_id}:{token}"`. Pass it
  **unchanged** as the `qr_payload` of `POST .../scan`. Do not parse, trim into
  parts, or re-encode it.
- Scanning is continuous: guard against duplicate callbacks (a lock flag or
  stop-on-first-success) so one scan doesn't fire multiple POSTs. The backend is
  race-safe, but duplicates surface as `ALREADY_MARKED`.
- Camera access requires **HTTPS** (or `localhost`) and user permission. Handle
  permission-denied / no-camera by showing the manual-mark fallback
  (§3.3) instead of a broken scanner.
- Always stop and clear the scanner when leaving the screen / on unmount to
  release the camera stream. Avoid creating multiple concurrent instances.
- `html5-qrcode` v2 and v3 differ slightly in API — follow the version actually
  installed; the pseudocode below is v2-style.

Typical flow (framework-agnostic pseudocode):

```js
import { Html5Qrcode } from "html5-qrcode";

const scanner = new Html5Qrcode("qr-reader"); // id of container <div>
let busy = false;

await scanner.start(
  { facingMode: "environment" }, // rear camera
  { fps: 10, qrbox: 250 },
  async (decodedText) => {
    if (busy) return;                    // ignore frames while request is in flight
    busy = true;
    try {
      // decodedText is the QR text verbatim: "{student_id}:{activity_id}:{token}"
      const result = await postScan(decodedText); // POST .../scan
      showResult(result.status, result.message);  // MARKED / ALREADY_MARKED
    } finally {
      busy = false;
    }
  },
  () => {} // per-frame "not found" callback — intentionally ignored
);

// when leaving the screen:
// await scanner.stop();
// await scanner.clear();
```

---

## 4. Student QR generation (client responsibility)

The backend never sends a QR image — **the client generates it locally** from the
`secret_key` returned by `my-qr`. It is a TOTP-style code with a fixed 30-second
rotation.

### Algorithm (language-agnostic)

```
interval = floor(server_unix_time / 30)
message  = "{student_id}:{activity_id}:{interval}"
digest   = HMAC_SHA256(key = secret_key_bytes, message = message_bytes)
token    = first 16 characters of digest as lowercase hex
qr_text  = "{student_id}:{activity_id}:{token}"
```

- Encode `qr_text` (e.g. `456:789:a50fedd42690fede`) into the QR image.
- Use `server_time` from the activation response (plus elapsed local time) as the
  clock source so the rotation phase matches the server; avoid relying solely on
  the device clock.
- Re-render every `rotation_interval_seconds` (30s) with a countdown indicator.
- The server accepts the **current interval and the previous one** (≈60s total
  lifetime) to tolerate clock drift — but the UI should still refresh on time.

### Security rules

- Keep `secret_key` **in memory only** — never persist to disk/storage, never log,
  never send it anywhere except local HMAC computation.
- Treat `my-qr` as the source of the secret; re-activating invalidates prior QRs.
- Closing the window invalidates all secrets server-side — a QR that was valid
  moments ago will start returning `400`.

> **Do not hard-code the algorithm if a shared crypto helper already exists in
> your client** — reuse it. The important invariants are: 30s interval, HMAC-SHA256,
> `{student_id}:{activity_id}:{interval}` message, 16-hex-char token,
> `{student_id}:{activity_id}:{token}` QR payload.

---

## 5. End-to-End Flows

**President:** open window (`POST .../window/open`) → tell students/volunteers →
optionally poll `GET .../special-checks` for the live list → close window
(`POST .../window/close`, all QRs instantly invalid; marks kept).

**Student:** confirm activity is open for special checks → call
`POST .../my-qr` → render rotating QR from the secret → show phone to volunteer.
On `400` (window closed / not registered) show the server message instead of a QR.

**Volunteer:** pick one of your assigned activities → poll
`GET .../volunteer/status` while `window_open == true` → scan student QR and
(optionally) `POST .../preview` with the raw payload to show a confirmation
popup, then `POST .../scan` with the **same** raw payload on confirm; or, for
manual fallback, search `.../registered-students?q=` and `POST .../mark-manual`
with the chosen `university_id`. Handle `MARKED` vs `ALREADY_MARKED` as described
above.

---

## 6. State & Polling Guidance

- Maintain a small per-activity view model: `{ window_open, total_marked,
  is_on_shift, server_time }` fed by the volunteer status endpoint.
- Poll volunteer status only while the scanning screen is visible (e.g. 10s);
  stop when the screen closes or the window closes.
- Disable scan/mark actions while a request is in flight to avoid duplicate
  submissions (the backend is race-safe, but a double-tap yields
  `ALREADY_MARKED`).
- After closing a window, refresh status; after reopening, students **must**
  call `my-qr` again — old QRs are bound to the previous window and are rejected.

---

## 7. Error Handling

All errors use the CAMS error envelope:

```json
{ "error": "Validation Error", "message": "The special check window is not open for this activity. Ask the president to open it." }
```

`error` is the category (`Validation Error`, `Not Found`, `Authorization Error`,
`Authentication Error`, `Conflict Error`). `message` is a human-readable string
intended to be shown to the user.

> **Important:** unlike the attendance manual-entry endpoints, the special-check
> service currently does **not** attach a machine-readable `details.error_code`.
> Branch on **HTTP status** and, for scan/manual responses, the `status` field
> (`MARKED` / `ALREADY_MARKED`), or for preview responses
> (`ELIGIBLE` / `ALREADY_MARKED`); show `message` verbatim. Do not rely on parsing
> message text for logic. (Adding a stable `error_code` to these errors is a
> recommended backend follow-up.)

### Status → meaning

| Status | `error` | Typical cause | Suggested UI |
|---|---|---|---|
| `201` | — | `window/open` succeeded | Confirmation |
| `200` | — | Success, including duplicate scan/manual/preview | See `status` field (`MARKED`/`ALREADY_MARKED` for scan/manual; `ELIGIBLE`/`ALREADY_MARKED` for preview) |
| `400` | `Validation Error` | Window not open, not registered, invalid/expired QR, wrong activity, volunteer off shift | Show `message`; refresh window status |
| `401` | `Authentication Error` | Missing/invalid/expired token | Re-authenticate |
| `403` | `Authorization Error` | Volunteer assignment deactivated / non-president action | Show "no permission" |
| `404` | `Not Found` | Not a volunteer for the activity; activity/student not found | Show `message`; refresh context |
| `409` | `Conflict Error` | Window already open | Show "already open" |
| `422` | — | Malformed body/query (e.g. `q` < 2 chars, missing field) | Validate input locally |

### Exact messages you may display (from the backend)

| Situation | Status | Message |
|---|---|---|
| Window not open (activate / scan / manual) | `400` | "The special check window is not open for this activity. Ask the president to open it." |
| Student not registered | `400` | "Student is not registered for this activity" |
| Malformed QR payload | `400` | "Invalid QR payload format. Expected 'student_id:activity_id:token'." |
| QR for a different activity | `400` | "This QR code is for a different activity. Make sure you selected the correct activity before scanning." |
| No active secret / closed window | `400` | "Invalid or expired QR code. Ask the student to refresh it on their phone." |
| Rotated/tampered token | `400` | "QR code has expired (rotates every 30 seconds). Ask the student to show the refreshed code." |
| Preview: eligible (not yet marked) | `200` | "{name} can be marked special for this activity." |
| Preview / scan: already marked | `200` | "{name} was already marked special for this activity." |
| No window to close | `400` | "There is no open special check window for this activity" |
| Volunteer assigned but off shift | `400` | "Start your shift for one of this activity's sessions before scanning special QR codes" |
| Window already open | `409` | "A special check window is already open for this activity" |
| Not a volunteer for the activity | `404` | "You are not assigned as a volunteer for this activity" |
| Volunteer assignment deactivated | `403` | "Your volunteer status has been deactivated" |
| Manual: no such student ID | `404` | "No student found with student ID '{id}'" |
| Activity not found | `404` | "Activity with id {id} not found" |

---

## 8. Behavior & Edge Cases

- **Activity-wide uniqueness:** one mark per `(activity, student)`. A duplicate
  scan/manual mark returns `200 ALREADY_MARKED` — never a 409 — with the original
  mark's details (which may be from an earlier time/volunteer).
- **One open window per activity.** Closing clears all student QR secrets; marks
  remain. Reopening preserves the mark count but requires fresh QRs (old QRs are
  bound to the previous window and are rejected).
- **Presidents are the only openers/closers.** Students/volunteers cannot change
  window state; they only read `window_open` from their own endpoints.
- **On-shift requirement is per-activity:** any active session shift of that
  activity grants scanning rights; a stale/deactivated shift does not.
- **Manual marking uses `university_id` → `student_number`.** The search and scan
  responses expose both IDs; the mark request takes the *university ID string*.
- **`total_marked` counts all marks for the activity**, not just the current window
  (there is only one logical window at a time).
- **Flag only:** marks never feed the stamp/attendance/certificate engine.

---

## 9. Quick Reference (cURL)

```bash
BASE="https://<host>/api"
TOKEN="<bearer token>"
AUTH="Authorization: Bearer $TOKEN"

# President: open / status / list / close
curl -X POST "$BASE/activities/789/special-checks/window/open" -H "$AUTH"
curl      "$BASE/activities/789/special-checks/window" -H "$AUTH"
curl      "$BASE/activities/789/special-checks" -H "$AUTH"
curl -X POST "$BASE/activities/789/special-checks/window/close" -H "$AUTH"

# Student: activate QR / history
curl -X POST "$BASE/activities/789/special-checks/my-qr" -H "$AUTH"
curl      "$BASE/me/special-checks" -H "$AUTH"

# Volunteer: status / scan / search / manual mark
curl      "$BASE/activities/789/special-checks/volunteer/status" -H "$AUTH"
curl -X POST "$BASE/activities/789/special-checks/preview" -H "$AUTH" \
     -H "Content-Type: application/json" -d '{"qr_payload":"456:789:a50fedd42690fede"}'
curl -X POST "$BASE/activities/789/special-checks/scan" -H "$AUTH" \
     -H "Content-Type: application/json" -d '{"qr_payload":"456:789:a50fedd42690fede"}'
curl      "$BASE/activities/789/special-checks/volunteer/registered-students?q=STU-2023" -H "$AUTH"
curl -X POST "$BASE/activities/789/special-checks/mark-manual" -H "$AUTH" \
     -H "Content-Type: application/json" -d '{"student_number":"STU-2023-0042"}'
```

---

## 10. Integration Checklist

- [ ] Bearer token attached to every call.
- [ ] President screens: open (`201`), close (`200`), status/list polling; handle `409` (already open) and `400` (nothing to close).
- [ ] Student screen calls `my-qr` on open; `secret_key` held in memory only.
- [ ] QR generated with the documented HMAC algorithm; rotates every 30s using `server_time`; countdown shown.
- [ ] Student screen shows the server `message` on `400` instead of a broken QR.
- [ ] Volunteer screen polls `volunteer/status` while visible; scanning disabled when `window_open` is false.
- [ ] `html5-qrcode` used for scanning; decoded text posted verbatim as `qr_payload`; duplicate callbacks guarded.
- [ ] Camera permission / HTTPS and no-camera cases handled with the manual-mark fallback; scanner stopped and cleared on unmount.
- [ ] Optional: preview posts the raw `qr_payload` on decode, shows a confirm popup with `student` (and original `marked_at`/`marked_by_name` when `ALREADY_MARKED`), and only calls `.../scan` with the **same** payload on confirm; a `400` from scan after a delay means the QR rotated — ask the student to refresh.
- [ ] Scan posts the raw `qr_payload`; `MARKED` vs `ALREADY_MARKED` handled with distinct (non-error for duplicate) UI states.
- [ ] Manual fallback debounces search (≥2 chars) and sends `student_number` (university ID).
- [ ] In-flight actions disabled to avoid duplicate submissions.
- [ ] Errors branch on HTTP status / `status` field and display `message`; no dependency on message-text parsing.
- [ ] After window reopen, students are prompted to refresh their QR.
- [ ] Special marks are never presented as attendance/stamps/certificates.
