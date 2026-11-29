# ADR-0027 Walk-in attendance

**Status** — Backend implemented for owner review. Frontend acceptance is pending.

Presidents can create student-only open-entry activities, initially for
spectators at sports events. They can schedule or open multiple volunteer
attendance windows during one session. Each QR rotation belongs to the same
window. A separate window represents the next attendance check.

## Decision

- Select `entry_mode: WALK_IN` at activity creation. Existing activities
  default to `REGISTERED`. Entry mode is fixed on creation to keep advance
  registrations and walk-in attendance distinct.
- Use the existing activity registration as the durable participation record.
  The first successful check-in creates it with source `WALK_IN`. PostgreSQL
  commits the registration, window mark, and volunteer log together. The
  existing uniqueness constraints arbitrate concurrent requests.
- Accept the rotating volunteer QR and assigned-volunteer manual marking during
  open windows. Manual lookup requires an exact university student number.
  Existing organization blocks apply to first check-in. Check-in eligibility
  can be read independently of the write.
- Advance registration, capacity, waitlists, applications, team enrollment,
  member invites, and the three-hour reminder are unavailable in walk-in mode.
  The general publication announcement still applies. A verified mark records
  attendance. Existing configured stamp rules evaluate completed sessions.
- Completion becomes final when the session ends. To preserve recorded
  participation, presidents can remove an unmarked walk-in window before the
  session ends. Recorded windows and finalized windows are retained.
- The organizer can see unique attendees in a session, their window counts,
  and each window's verified roster. Activity-wide attendee names stay in
  organizer reports. The signed-in participant view exposes the aggregate count.

An attendance-only model would eliminate the activity-level registration row.
It would also require redesigning participant history and existing stamp
eligibility. Reusing the registration keeps those paths on the same record and
requires explicit mode-aware reporting so that a registration created at a
check-in is never counted as an expected arrival.

## Frontend API contract

| Task | Endpoint and fields |
|---|---|
| Create the activity | `POST /api/activities` with `entry_mode: "WALK_IN"` and regular activity details |
| Identify the mode | Activity list and detail responses include `entry_mode`; student advance registration actions are false |
| Open a window | `POST /api/attendance/sessions/{session_id}/windows` with `attendance_mode: "VOLUNTEER"` and scheduled or live timing |
| Check QR eligibility | `GET /api/attendance/check` with `token`, `window_id`, and `volunteer_id` |
| Check in using QR | `POST /api/attendance/mark` with `type: "volunteer"` and the same QR fields |
| Look up and mark manually | `GET /api/sessions/{session_id}/volunteer/registered-students?q={student_number}`, then `POST /api/sessions/{session_id}/volunteer/windows/{window_id}/mark-manual` with `student_number` |
| Show student progress | `GET /api/activities/{activity_id}/progress` returns attended and total windows by session |
| Identify walk-in history | `GET /api/me/registrations` returns `source: "WALK_IN"` for records created by check-in |
| Show organizer progress | Session stats return `unique_checked_in`, `attendees` with IDs and window counts, and window-level `total_scanned` |
| Show organizer completion | Walk-in `completion_stats` and attendee `is_complete` remain null while the session runs; past sessions report full and partial attendance |

Walk-in attendance statistics use null for `total_registered`,
`scan_percentage`, and `completed_none`. A count of verified students
describes Campusly check-ins. The venue's audience size is a separate measure.
Student history, organizer history, and attendance eligibility also use the
session end before counting a walk-in session as complete.

## Migration

Revision `4d9ba5fe3c17` adds the two discriminators with defaults for existing
rows. The downgrade refuses to remove them once walk-in activities exist.
Deploy the schema before running the backend image containing the new models.
