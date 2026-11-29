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
  The first successful rotating QR check-in creates it with source `WALK_IN`. PostgreSQL
  commits the registration, window mark, and volunteer log together. The
  existing uniqueness constraints arbitrate concurrent requests.
- Validate the rotating volunteer QR and open window at check-in. Existing
  organization blocks apply to first check-in. Manual marking uses the existing
  registered-student workflow.
- Advance registration, capacity, waitlists, applications, team enrollment,
  member invites, and the three-hour reminder are unavailable in walk-in mode.
  The general publication announcement still applies. A verified mark records
  attendance. Existing configured stamp rules evaluate completed sessions.
- Use the existing progress, history, and reporting logic. A session shows as
  complete as soon as a student has attendance marks for every current window.

Reusing the activity registration lets walk-in students appear in the existing
attendance, participation history, and stamp eligibility flows.

## Frontend API contract

| Task | Endpoint and fields |
|---|---|
| Create the activity | `POST /api/activities` with `entry_mode: "WALK_IN"` and regular activity details |
| Identify the mode | Activity list and detail responses include `entry_mode`; student advance registration actions are false |
| Open a window | `POST /api/attendance/sessions/{session_id}/windows` with `attendance_mode: "VOLUNTEER"` and scheduled or live timing |
| Check in using QR | Use the existing `POST /api/attendance/mark` with `type: "volunteer"`, `token`, `window_id`, and `volunteer_id` |

## Migration

Revision `4d9ba5fe3c17` adds the two discriminators with defaults for existing
rows. The downgrade refuses to remove them once walk-in activities exist.
Deploy the schema before running the backend image containing the new models.
