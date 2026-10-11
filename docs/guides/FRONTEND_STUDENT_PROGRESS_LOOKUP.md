# Frontend Guide: President — Look Up a Student's Attendance Progress

**Created**: October 11, 2026
**Endpoints**: `GET /api/activities/{activity_id}/registrations` (search list) + `GET /api/activities/{activity_id}/students/{student_id}/progress` (progress detail)
**Audience**: Any frontend (web/mobile). Framework-agnostic; pseudocode only.

---

## 1. Feature Overview

The president (or an admin) of an activity can look up **any registered student's attendance progress** — the exact same data the student sees on their own `/progress` screen.

The UI is two steps:

1. **Search** — a text box. As the president types a name or university ID, filter a locally cached list of the activity's registered students.
2. **Detail** — tapping a student fetches their full attendance progress from the new route.

```
┌─────────────────────────┐        ┌──────────────────────────────┐
│  President opens screen │───────▶│ GET /activities/{id}/        │
│                         │  once  │   registrations?status=      │
│                         │        │   REGISTERED                 │
└───────────┬─────────────┘        └──────────────┬───────────────┘
            │                                     │
            ▼                                     ▼
┌─────────────────────────┐        ┌──────────────────────────────┐
│  Search box             │◀───────│ registrations[] kept in      │
│  (filter in-memory,     │  use   │ memory as the search pool    │
│   no network per keystroke)      └──────────────────────────────┘
│  "ahm" → 2 matches                        │
└───────────┬─────────────┘                 │ tap "Ahmed"
            │                               ▼
            │                 ┌──────────────────────────────┐
            └────────────────▶│ GET /activities/{id}/        │
                              │   students/{student_id}/     │
                              │   progress                   │
                              └──────────────┬───────────────┘
                                             ▼
                              ┌──────────────────────────────┐
                              │ Progress detail screen       │
                              │ (summary + per-session list) │
                              └──────────────────────────────┘
```

**Key design decision**: there is no server-side search endpoint. The roster of an activity is small (tens of students), so the frontend fetches the registration list **once** and filters it locally as the user types. Zero network requests per keystroke, zero debounce logic.

---

## 2. Permissions

| Endpoint | Required role |
|---|---|
| `GET /activities/{id}/registrations` | Activity owner (president/admin) **or an assigned reviewer** |
| `GET /activities/{id}/students/{student_id}/progress` | Activity owner (president/admin) **only** |

Consequence: a *reviewer* can see the student list but will get a **403** when tapping a student. Either hide the search UI from reviewers or handle the 403 with a "You don't have permission to view attendance detail" message. Don't let it surface as a generic error.

---

## 3. Step 1 — Load the search pool

```
GET /api/activities/{activity_id}/registrations?status=REGISTERED
Authorization: Bearer <access_token>
```

The `status=REGISTERED` query param is pushed into the database query — withdrawn and cancelled students never reach the client. **Do not filter by status again in the frontend**; the array is already clean.

### Response (relevant fields)

```json
{
  "activity_id": 1,
  "activity_title": "Workshop Series",
  "registrations": [
    {
      "id": 101,
      "student_id": 42,
      "student_name": "Ahmed Rahman",
      "student_university_id": "20210345",
      "student_department": "CSE",
      "status": "REGISTERED",
      "registered_at": "2026-09-01T10:00:00Z"
    }
  ],
  "waitlist_entries": [ ... ],
  "registered_count": 35,
  "withdrawn_count": 0,
  "cancelled_count": 0
}
```

Keep only what the search box needs — `student_id`, `student_name`, `student_university_id`, `student_department`. Drop the rest.

### ⚠️ Quirks of this response (do not be surprised)

- **Ignore `waitlist_entries`.** It's returned unconditionally (the `status` param doesn't apply to it). The search list is active participants only.
- **Ignore the counts** (`withdrawn_count`, `cancelled_count`, `waitlist_count`, `available_spots`) on this call. They're computed *after* the status filter, so they read `0` — not because there are none, but because they were filtered out. If a screen ever needs real counts, make a second unfiltered call.
- The list is ordered by `registered_at` ascending. Sort client-side if you want alphabetical.

### Caching

Fetch once when the president opens the attendance screen; keep it in memory for the screen's lifetime. No refresh-per-open loop needed. If the screen stays open for a long time, refetch on pull-to-refresh.

---

## 4. Step 2 — Search (client-side)

Filter the in-memory array as the user types. Match against name **or** university ID:

```
query = input.trim().toLowerCase()
matches = registrations.filter(r ->
    r.student_name.toLowerCase().includes(query) ||
    r.student_university_id.toLowerCase().includes(query)
)
```

- Substring match on either field; no fuzzy matching needed.
- For a roster of tens of students, this is instant — no debounce, no `useMemo`-style optimization required. At most, debounce 150–200ms if the platform's rebuild cost demands it.
- Show `student_name`, `student_university_id`, and `student_department` per row. The internal `student_id` is what gets used on tap — never show it as the primary identifier.

### Zero-result handling

Show "No student matches '<query>'" inline. Common cause: the president typed a name belonging to someone who withdrew (they're excluded by `status=REGISTERED`) — the message is correct, not an error.

---

## 5. Step 3 — Fetch the progress detail

On tap:

```
GET /api/activities/{activity_id}/students/{student_id}/progress
Authorization: Bearer <access_token>
```

No request body, no query params. Response is **identical in shape** to the student-facing `GET /activities/{id}/progress`.

### Response structure

```json
{
  "activity_id": 1,
  "activity_title": "Workshop Series",
  "is_competition": false,
  "required_platform": null,
  "sessions": [
    {
      "session_id": 10,
      "session_number": 1,
      "session_date": "2026-09-10",
      "start_time": "2026-09-10T09:00:00Z",
      "end_time": "2026-09-10T12:00:00Z",
      "total_windows": 2,
      "attended_windows": 2,
      "is_complete": true,
      "windows": [
        { "window_id": 50, "window_number": 1, "attended": true,  "scanned_at": "2026-09-10T09:05:12Z" },
        { "window_id": 51, "window_number": 2, "attended": true,  "scanned_at": "2026-09-10T10:31:40Z" }
      ]
    },
    {
      "session_id": 11,
      "session_number": 2,
      "session_date": "2026-09-17",
      "start_time": "2026-09-17T09:00:00Z",
      "end_time": "2026-09-17T12:00:00Z",
      "total_windows": 2,
      "attended_windows": 1,
      "is_complete": false,
      "windows": [
        { "window_id": 52, "window_number": 1, "attended": true,  "scanned_at": "2026-09-17T09:12:03Z" },
        { "window_id": 53, "window_number": 2, "attended": false, "scanned_at": null }
      ]
    }
  ],
  "summary": {
    "total_sessions": 4,
    "completed_sessions": 1,
    "total_windows": 8,
    "attended_windows": 3
  },
  "stamp_status": null
}
```

### Field notes

| Field | Notes |
|---|---|
| `summary.completed_sessions` | **The headline number.** A session counts as complete only when **ALL** its windows were attended (anti-cheating rule). Show `completed_sessions / total_sessions`. |
| `sessions[].is_complete` | Derived from the same rule — use it for the per-session badge. |
| `sessions[].attended_windows / total_windows` | Partial progress within a session, e.g. `1/2`. Use for the "partial" visual state. |
| `sessions[].session_date` | Already an ISO date **string** (`"2026-09-10"`), no timezone math needed. |
| `sessions[].start_time` / `end_time` | Full datetimes — format to the org's locale for display. |
| `sessions[].windows[]` | Per-window detail. Optional at the UI level — the summary row (`attended_windows/total_windows`) is usually enough; expand windows only on drill-down. |
| `stamp_status` | **Ignore it.** Present because the response reuses the student-facing schema, but the president progress view deliberately has no stamp logic. Don't render it. |

### States to handle

- **Loading** — skeleton for summary + session rows.
- **403** — user isn't the activity owner/admin (see §2).
- **404** — activity doesn't exist (bad/stale `activity_id`). Back out to the activity list with a message.
- **Empty sessions** — `sessions: []` means the activity has no sessions configured yet. Show "No sessions scheduled" rather than an empty table; the summary will read `0/0`.

### ⚠️ Known behavior: stale taps show a silent all-absent row

There is **no registration check** on this route (deliberate — see the API discussion). If a student withdraws between the president loading the list and tapping their name, the route still returns 200 with a plausible-looking row: every session `absent`, `completed_sessions: 0`.

The frontend can't fully prevent this, but should reduce its damage:

- On tap, if you still have the cached registration and its `status` isn't `REGISTERED`, don't fire the request.
- For long-lived screens, refetch the registration list when returning to the search step.
- If the fetched progress shows `completed_sessions: 0` **and** `attended_windows: 0` while the activity's sessions have already happened, consider a subtle "This student may have withdrawn — refresh the list" hint rather than presenting 0/10 as a confident fact.

---

## 6. UI Sketch (summary + session list)

```
┌──────────────────────────────────────────────┐
│  ← Attendance              Workshop Series   │
├──────────────────────────────────────────────┤
│  🔍 Search name or student ID...             │
├──────────────────────────────────────────────┤
│  Ahmed Rahman        20210345   CSE      ▸   │
│  Sara Al-Masri       20210788   ECE      ▸   │
└──────────────────────────────────────────────┘

        ... after tapping Ahmed ...

┌──────────────────────────────────────────────┐
│  ← Ahmed Rahman            20210345 · CSE    │
│  ┌────────────────────────────────────────┐  │
│  │  Attendance        1 / 4 sessions      │  │
│  └────────────────────────────────────────┘  │
│                                              │
│  Session 1 — Sep 10         ✓ 2/2  Complete  │
│  Session 2 — Sep 17         ● 1/2  Partial   │
│  Session 3 — Sep 24         ○ 0/2  Absent    │
│  Session 4 — Oct 01         ○ 0/2  Absent    │
└──────────────────────────────────────────────┘
```

Derive the per-session badge purely from the response:

```
if (s.is_complete)                       → "Complete"   (green)
else if (s.attended_windows > 0)         → "Partial"    (amber)
else                                     → "Absent"     (red)
```

This matches the "complete/partial/absent" vocabulary used everywhere else in the attendance UI. No backend field provides this label — compute it.

---

## 7. Checklist

- [ ] Fetch `registrations?status=REGISTERED` once per screen; filter in-memory
- [ ] Search matches on `student_name` **and** `student_university_id`
- [ ] Ignore `waitlist_entries` and all `*_count` fields on the filtered call
- [ ] Tap → `GET /activities/{id}/students/{student_id}/progress`
- [ ] Render `summary.completed_sessions / total_sessions` as the headline
- [ ] Per-session badge: Complete / Partial / Absent derived from `is_complete` + `attended_windows`
- [ ] **Do not render `stamp_status`**
- [ ] Handle 403 (reviewers) with a permission message, not a generic error
- [ ] Handle 404 (stale activity) by backing out
- [ ] Handle empty `sessions[]` ("No sessions scheduled")
- [ ] Guard against stale-tap all-absent rows (§5)
