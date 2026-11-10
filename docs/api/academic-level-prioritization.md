# Frontend integration: academic-level priority

Scope: backend/API implementation and this integration guide. No H5 code is
changed in this delivery, as requested. Existing Major UI/behavior is retained.

## President form

Add a selector labelled **Prioritization**: **None**, **Major**, **Academic
Level**. Only show the relevant multi-select. Academic choices are Bachelor's
(`BACHELOR`), Master's (`MASTER`), PhD (`PHD`); require at least one. Display:
“Selected levels receive equal preference. All students may apply. Results
become final after registration closes.” Send empty lists for inactive modes.

Create using existing `POST /api/activities`, for example:

```json
{
  "org_id": 1,
  "title": "Graduate workshop",
  "type": "WORKSHOP",
  "registration_open": "2026-12-01T00:00:00+08:00",
  "registration_close": "2026-12-07T18:00:00+08:00",
  "max_participants": 100,
  "has_waitlist": true,
  "waitlist_max": 20,
  "prioritization_mode": "ACADEMIC_LEVEL",
  "priority_departments": [],
  "priority_academic_levels": ["MASTER", "PHD"]
}
```

Edit a draft via `PATCH /api/activities/{id}/prioritization` with just the last
three settings. For None send `NONE` and both lists empty. For Major send
`MAJOR`, existing departments and an empty level list. Legacy department-only
create payloads still work. Responses always expose `prioritization_mode`,
`priority_academic_levels` and nullable `academic_priority_finalized_at`.

Disable priority edits after publication. Require a registration open and close
time for academic mode; close must be at least one hour before first-session
start. Do not offer manual questionnaire approval or member invite boosting in
academic mode; the backend rejects these combinations. Keep existing controls
for None/Major. Handle validation errors from create, draft edit and publish.

## Student submission and status

Use existing `POST /api/activities/{id}/register`. Academic submission returns
`status: "PENDING_PRIORITY"`, a stable `ticket_number` (application ID),
`is_priority_activity: true`, `is_student_priority`, `final_position_at`, and a
plain-language `message`. `registered_at` is the submission timestamp in this
legacy response shape; **it does not mean a seat is confirmed**. There is no
Redis worker receipt to await. Do not turn success/HTTP 201 into “Registered”.

Use `GET /api/activities/{id}/for-student` as the source for display/actions:

| `registration_status.user_state` | Student label and meaning |
| --- | --- |
| `NOT_REGISTERED` | Apply; all levels may apply, including unknown levels |
| `PENDING_PRIORITY` | Pending priority allocation; no confirmed seat |
| `REGISTERED` | Registered; confirmed seat |
| `WAITLISTED` | Waitlisted; position from `waitlist_position`, no confirmed seat |
| `NOT_SELECTED` | Not allocated; no seat or waitlist place available |
| `EXPIRED` | Waitlist expired |
| `PREVIOUSLY_WITHDRAWN` | Withdrawn/cancelled; resubmission unavailable |

Show the returned `status_message` and localized `final_position_at`. At close,
continue showing Pending until committed results arrive; a delayed job never
implies confirmation. `allocation_finalized` indicates committed allocation.
`is_pending` retains its existing Redis-persistence meaning and stays false for
academic applications; do not use it to detect priority allocation.

Respect action booleans. `can_register` means **Apply** in academic mode;
`can_withdraw` covers pending/confirmed applications, using existing
`POST /{id}/withdraw`. Pending withdrawal returns `registration_id: 0` because
there was no confirmed registration. Waitlist leave uses existing
`POST /{id}/waitlist/leave`. Academic queues cannot be joined directly after
close or after declining a place. Unknown `academic_level: null` should read
“Academic level unavailable”; don't infer it from department/year or ask for a
self-selected degree level. `/api/me` includes the inferred student profile
value for display.

## My registrations and president lists

Existing registrations and waiting entries continue to contain only their
actual records. Both my-registrations and president registration-list responses
add `priority_applications`, an audit list containing application ID,
activity/student ID, `academic_level`, `is_priority`, `status`, `submitted_at`,
nullable `allocation_rank`, student name and university ID. Applications in
REGISTERED/WAITLISTED states also have their normal record in the existing
lists: merge by activity/student key to avoid duplicate cards. Never include
pending or NOT_SELECTED applications in confirmed totals or attendance rosters.
President lists add `pending_priority_count`; show a separate Pending tab/list.
`status` filtering applies to the legacy registration rows, not this audit list.

Use live waitlist positions from normal waitlist entries; allocation rank is
an immutable audit value and can have gaps. A new post-allocation withdrawal
can move the queue forward while confirmed students keep their seats. No new
student action or manual “finalize” endpoint is required.
