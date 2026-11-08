# Related Activities — Frontend API Guide

**Audience:** Frontend developers (any framework: web, Flutter, etc.)
**Backend design:** [`designs/RELATED_ACTIVITIES_PLAN.md`](./designs/RELATED_ACTIVITIES_PLAN.md)
**Scope:** Management control panel only. Students never see or call these endpoints in V1.

This guide describes the API contract and the states your UI has to handle. It deliberately does **not** prescribe a layout, so you can decide the UI/UX approach. Section 6 lists the decisions that are yours to make.

---

## 1. The concept in 60 seconds

- An *event* (e.g. "Robotics") can consist of several **independent activities** (Participants, Audience Day 1, Audience Day 2). Each is a normal activity with its own registration, capacity, sessions, QR codes and awards.
- Presidents **link** existing activities together. Linking is **navigation/organisation only**. It never registers anyone, publishes anything, or changes any activity's behaviour.
- Linked activities form an **implicit group**. There is no "event" object, no group name, and no group screen. You only ever deal with *"the activities related to this one"*.
- Group rules to remember:
  - An activity is in **0 or 1** group.
  - All members belong to the **same organisation**.
  - There is **no main/parent activity**. Every member sees the others as its related activities.
  - Linking is **transitive**: link A–B, then B–C, and A, B and C are all mutually related.
  - Unlinking removes an activity from the **whole group**. It is not removing one pairwise connection.

```text
Group 7 (org: Robotics Club)
├── A  Participants — All days
├── B  Audience — Day 1
└── C  Audience — Day 2

Viewing A  -> related: B, C
Viewing B  -> related: A, C
Unlink B   -> B is standalone; A and C stay related
```

---

## 2. Basics

| Item | Value |
|---|---|
| Base path | `/api/activities` |
| Auth | `Authorization: Bearer <JWT>` (same token as the rest of the app) |
| Who can call | **Active president of the activity's organisation**, or **admin**. Reviewers/trainers, volunteers, ordinary students and inactive presidents get `403`. |
| Dates | ISO 8601 with timezone, e.g. `2026-11-20T09:00:00Z`; may be `null` |
| Activity `status` | `DRAFT`, `PUBLISHED`, `ACTIVE`, `COMPLETED`, `ARCHIVED`, `CANCELLED` |

Drafts **are** included in these responses, because they are management endpoints. Never reuse this data in student-facing screens.

### Error format

Business errors return JSON like:

```json
{ "error": "Conflict Error", "message": "Both activities already belong to different groups. ..." }
```

Show `message` to the user where it makes sense. Request-shape errors (bad query parameter, missing body field) use FastAPI's standard `422` with a `detail` array.

| Status | Meaning here |
|---|---|
| `400` | Self-link, or the two activities belong to different organisations |
| `401` / `403` | Not authenticated / not allowed to manage the activity (for link: not allowed on **either** activity) |
| `404` | Activity does not exist (source or selected) |
| `409` | Both activities are already in **different** groups (groups never merge) |
| `422` | Invalid query/body (e.g. `limit=101`) |

**Per endpoint, which errors can occur:**

| Endpoint | `400` | `401`/`403` | `404` | `409` | `422` |
|---|---|---|---|---|---|
| `GET related-activities` | no | yes | yes | no | yes (paging) |
| `GET link-candidates` | no | yes | yes | no | yes (paging/`q`) |
| `POST related-activities` | yes | yes | yes | **yes (only here)** | yes (body) |
| `DELETE activity-group` | no | yes | yes | **never** | no |

**Unlink never returns `409` or `400`.** It is idempotent and only ever clears this one activity's membership, so concurrent changes can't make it conflict. Whatever the group's state, the result is "this activity is ungrouped". The only failures are auth (`401`/`403`) and a missing activity (`404`). Only link can conflict, because it has to decide between two possibly-different groups.

Concurrent edits by other users can make a **later** read differ from what the user saw, so always refresh after a mutation. But a mutation response is never ambiguous.

---

## 3. Endpoints

`{id}` is the activity ID of the control panel the user is currently viewing.

### 3.1 List related activities

`GET /api/activities/{id}/related-activities?skip=0&limit=20`

- `limit`: 1–100 (default 20). `skip` ≥ 0.
- Excludes the current activity.
- Sorted by `start_date` ascending, **activities without a date last**, then by ID. The order is stable across pages.

```json
{
  "activity_id": 101,
  "group_id": 7,
  "total": 2,
  "related_activities": [
    {
      "id": 102,
      "title": "Robotics competition — Audience — Day 1",
      "status": "PUBLISHED",
      "start_date": "2026-11-20T09:00:00Z",
      "end_date": "2026-11-20T16:00:00Z"
    }
  ]
}
```

Three states to render. Tell them apart by `group_id` and `total`:

| `group_id` | `total` | Meaning | Suggested handling |
|---|---|---|---|
| `null` | `0` | Standalone activity | Empty state, offer "Link existing activity" |
| number | `0` | In a group, but nobody else is in it (singleton) | Empty state, **still offer "Leave group"** |
| number | `> 0` | Has related activities | List them |

`total` is the count **before** pagination. It can be larger than `related_activities.length`.

### 3.2 Link candidates (the picker)

`GET /api/activities/{id}/link-candidates?q=robotics&skip=0&limit=20`

- `q` is an optional case-insensitive title search (max 255 chars). Wildcard characters are treated literally.
- Only activities of the **same organisation**, **including drafts**.
- Excludes the current activity and its current group members.
- Same ordering and pagination rules as 3.1.

```json
{
  "activity_id": 101,
  "group_id": null,
  "total": 3,
  "candidates": [
    {
      "id": 205,
      "title": "Chess — Audience",
      "status": "DRAFT",
      "start_date": null,
      "end_date": null,
      "group_id": 12
    }
  ]
}
```

How candidates depend on the current activity (`group_id` at the top level):

| Current activity | Candidates returned |
|---|---|
| **Ungrouped** (`group_id: null`) | Ungrouped activities **and** grouped ones. A grouped candidate has `group_id` set. |
| **Grouped** | **Only ungrouped** activities. Other groups are never offered, because merging isn't supported. |

> **Important UX consequence:** if the current activity is ungrouped and the user picks a candidate with a non-null `group_id`, they are joining that candidate's *entire* group. They are **not** creating an isolated A↔B link. Warn them before confirming (see 6.3).

The picker is advisory. The server rechecks everything on link, so another user may have changed things in the meantime.

### 3.3 Link

`POST /api/activities/{id}/related-activities`

```json
{ "related_activity_id": 102 }
```

Response `200`:

```json
{ "activity_id": 101, "related_activity_id": 102, "group_id": 7 }
```

Outcomes (the server applies these atomically):

| Current | Selected | Result |
|---|---|---|
| Ungrouped | Ungrouped | New group created; both join |
| Grouped | Ungrouped | Selected joins the current group |
| Ungrouped | Grouped | Current activity joins the selected one's group |
| Same group | Same group | `200`, nothing changes (safe to retry) |
| Group A | Group B | `409`, nothing changes |
| Same activity | — | `400` |
| Different organisations | — | `400` (even for admins) |

The user must be allowed to manage **both** activities. A president trying to link an activity from an organisation they don't preside over gets `403`.

After a successful link, **re-fetch the related list** (3.1). The response doesn't contain the list.

### 3.4 Unlink / leave group

`DELETE /api/activities/{id}/activity-group`

- Response `204`, **no body**.
- Removes **this** activity (`{id}`) from its whole group. Other members stay related to each other.
- Idempotent: calling it on an already-ungrouped activity also returns `204`.
- Doesn't affect registrations, attendance, awards, or the activity itself.

Two UI actions both use this one endpoint, and the only difference is which ID you pass:

| UI action | `{id}` to use |
|---|---|
| "Leave group" (from the current activity's panel) | The **current** activity's ID |
| "Unlink from group" on a row in the related list | **That row's** activity ID |

After a row-level unlink, the removed activity disappears from the list. Refresh it.

> Do not label this "Delete". It never deletes an activity.

---

## 4. Navigating between related activities

The API gives you IDs and summaries. **"Open control panel" is purely a frontend navigation** to the existing control-panel route for that activity ID.

- Treat each switch as a fresh load. Reload sessions, rosters, permissions and settings for the destination, and don't carry over the previous activity's state.
- Being related grants nothing. The destination panel enforces its own authorisation, so a `403` there is possible. For example, an admin or president of that org is fine, but a president of a different org won't be in the same group anyway.
- The existing `GET /api/activities/{id}` response does **not** include `group_id` or any related-activity data. Call `related-activities` separately when the panel opens.
- **Fetch it in parallel with the activity detail, not after it.** Both calls need only the activity ID from the route, so the panel's load time is one round trip, not two. The related list is not on the critical path for the rest of the panel, so render the rest and show the Related section with its own loading state.
- **Why `group_id` / a count isn't on the shared activity response (V1 decision, open to revisiting):** `GET /api/activities/{id}` and the activity list/create/publish responses share one schema and are readable by students. A related *count* would include **drafts**, which would leak unpublished activity info to students. Even a bare `group_id` widens a student-visible contract for a feature that is management-only in V1. If you need a cheap badge (for example "related: 3" on a manager's activity list), the backend options are a count on a **management-only** response or a batch endpoint. Raise a concrete screen and we'll scope it. Until then, call `related-activities?limit=1` and read `total` (the rows are small and `total` is the full count), and don't build badge-style UIs that need it for many activities at once.

---

## 5. Suggested call flow

```mermaid
sequenceDiagram
    participant UI
    participant API
    UI->>API: GET /activities/101/related-activities
    API-->>UI: group_id, total, list
    UI->>API: GET /activities/101/link-candidates?q=...
    API-->>UI: candidates (with group_id)
    Note over UI: User picks one, UI confirms<br/>(extra warning if candidate.group_id != null)
    UI->>API: POST /activities/101/related-activities {related_activity_id}
    alt 200
        UI->>API: GET /activities/101/related-activities (refresh)
    else 409 / 404 / 403 / 400
        Note over UI: Show message, refresh picker + list
    end
    UI->>API: DELETE /activities/102/activity-group
    API-->>UI: 204
    UI->>API: GET /activities/101/related-activities (refresh)
```

---

## 6. UI/UX decisions that are yours

The backend is neutral on these. Here are the facts that should inform them.

### 6.1 Where it lives
Plan assumes a "Related activities" section inside the activity control panel. Whether that's a tab, a card, a drawer or a modal is up to you. Remember it's only for managers, so hide it for reviewer-only users (they'd get `403`).

### 6.2 Picker design
- Search is server-side (`q`) and paginated, so use debounced search with load-more or pages rather than loading everything.
- Show enough per row to tell activities apart, because audience/participant activities often have near-identical titles: **title, status, dates**. Consider also showing a "Already in a group" badge when `group_id != null`.
- Drafts appear, and you may want to style them differently.
- There is **no** participation-role field in V1 (participant vs audience). Distinguishing them relies on clear titles/descriptions. Don't try to infer roles by parsing titles.

### 6.3 Confirmations
- **Joining an existing group** (current activity ungrouped, candidate has `group_id`): explain that the activity will join the candidate's whole group and become related to all of its members. Ideally show who those members are (you can fetch them via `GET /activities/{candidate.id}/related-activities`).
- **Leave group / unlink**: say clearly that only the grouping changes, not registrations or the activity itself.
- A plain A↔B link between two ungrouped activities needs only a light confirmation.

### 6.4 Conflicts and stale data
Two managers (or two tabs) can change membership concurrently. Handle:
- `409`: the selected activity has since joined a different group. Show the message and refresh the picker and the list.
- `404`: an activity was removed. Refresh.
- `403`: permissions changed (for example the president was replaced). Refresh or send the user back.
- Repeating a link or unlink is harmless, so retry buttons are safe.

### 6.5 Empty and edge states
- Standalone: empty state plus "Link existing activity".
- Singleton group (`group_id` set, `total: 0`): empty state plus **"Leave group"**. This arises after the other members left, and the API keeps the group record around.
- No candidates: say so, and suggest creating another activity first.
- Related activities can have `null` start/end dates. Plan a "No date" display.
- Pagination: use `total` for page counts, not the length of the current page.

### 6.6 What the UI should not imply
Because each member is a fully separate activity, avoid copy or visuals suggesting that:
- registering for one registers for the others, or shares capacity or waitlists
- QR codes, attendance, stamps or certificates are shared
- publishing, cancelling or editing one affects the others
- a student can't register for several related activities. They can, including overlapping ones.

If you want to surface group-level numbers (total registrations across the event), that is **not** available in V1.

**Is it planned?** There's no committed plan. The design notes only that future event reporting would need to distinguish total registrations, distinct registered students and actual attendees (one student may register for several members), and that an optional group/event title could be added later. Because of that:
- Don't expect any placeholder fields (`group_title`, `stats`, etc.) in today's responses. The backend isn't reserving speculative fields.
- If these arrive they would be **additive** (new fields or new endpoints). Make your response parsing **tolerant of unknown fields** so that adding them doesn't break the client.
- Don't compute event-wide totals client-side by summing members. Registrations overlap across members, so the sums would be wrong.

---

## 7. Quick reference

```text
GET    /api/activities/{id}/related-activities?skip&limit     -> 200 RelatedActivitiesResponse
GET    /api/activities/{id}/link-candidates?q&skip&limit      -> 200 LinkCandidatesResponse
POST   /api/activities/{id}/related-activities  {related_activity_id} -> 200 {activity_id, related_activity_id, group_id}
DELETE /api/activities/{id}/activity-group                    -> 204 (idempotent)
```

Interactive schema: the running backend exposes the same contract in its OpenAPI docs (`/docs`) under the **Activities** tag.

### Frontend checklist
- [ ] Related section visible to presidents/admins only
- [ ] Three list states handled: standalone, singleton group, populated
- [ ] Picker uses server-side search and pagination
- [ ] Extra warning when joining an existing group
- [ ] "Leave group" and per-row "Unlink from group" use the correct activity ID
- [ ] Refresh the list after link and unlink
- [ ] `400`, `403`, `404` and `409` show a message and refresh state
- [ ] Switching to a related activity fully reloads that panel's data
- [ ] No wording implies shared registration, capacity, attendance or awards


