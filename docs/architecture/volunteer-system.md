# Volunteer and Shift Management System Architecture

## Summary

The volunteer subsystem enables president-assigned students to verify attendance during session windows that use volunteer mode. It is designed around four guarantees:

- Volunteer authority is scoped per session assignment, not global.
- QR tokens are short-lived and rotate frequently.
- Attendance writes remain idempotent and race-safe.
- Every volunteer-verified attendance record is auditable.

This document describes the architecture as currently implemented.

## Why This Architecture Exists

Static projector QR is useful, but some events need distributed scanning by trusted volunteers. Volunteer mode adds:

- Parallel scanning capacity in large venues.
- More controlled identity for who facilitated a scan.
- Stronger traceability from scan event to volunteer assignment.

## Scope and Boundaries

In scope:

- Session-level volunteer assignment lifecycle.
- Shift start and end behavior.
- Rotating HMAC token generation and validation.
- Volunteer-mode attendance marking and audit logging.
- Volunteer polling and analytics endpoints.

Out of scope:

- Attendance window creation rules (documented in attendance architecture).
- General RBAC model details (documented in RBAC and identity architecture).

## Core Components

| Layer | Component | Purpose |
|------|-----------|---------|
| Model | `session_volunteers` | Session-scoped volunteer assignment and shift state |
| Model | `volunteer_scan_logs` | Audit log for volunteer-verified attendance checks |
| Model | `attendance_windows` | Window timing and attendance mode (`STATIC_QR` vs `VOLUNTEER`) |
| Model | `attendance_checks` | Final attendance record with verification mode metadata |
| Service | `VolunteerService` | Assignment, shift lifecycle, token validation, volunteer analytics |
| Service | `AttendanceService.mark_attendance_volunteer` | Main student scan path for volunteer mode |
| Utility | `volunteer_token.py` | Secret generation, HMAC token generation/validation, time sync checks |
| API | `app/api/endpoints/volunteer.py` | President and volunteer endpoints |
| API | `app/api/endpoints/attendance.py` | Student attendance mark endpoint with volunteer branch |

## Data Model

```mermaid
erDiagram
    ActivitySession ||--o{ SessionVolunteer : has
    Student ||--o{ SessionVolunteer : assigned

    AttendanceWindow ||--o{ AttendanceCheck : records
    Student ||--o{ AttendanceCheck : scans
    Student ||--o{ AttendanceCheck : verifies

    SessionVolunteer ||--o{ VolunteerScanLog : produces
    AttendanceCheck ||--o| VolunteerScanLog : maps
    AttendanceWindow ||--o{ VolunteerScanLog : in_window
    Student ||--o{ VolunteerScanLog : scanned_student

    SessionVolunteer {
      int id PK
      int session_id FK
      int student_id FK
      string assigned_by_user_id FK
      string secret_key
      datetime shift_started_at
      string shift_device_info
      bool is_active
    }

    VolunteerScanLog {
      int id PK
      int session_volunteer_id FK
      int attendance_check_id FK
      int window_id FK
      int scanned_student_id FK
      datetime scanned_at
      int token_interval
    }

    AttendanceCheck {
      int id PK
      int window_id FK
      int student_id FK
      datetime scanned_at
      string device_info
      bool is_valid
      int verified_by_student_id FK
      enum verification_mode
    }
```

## Constraints and Indexes

| Table | Constraint or Index | Purpose |
|------|----------------------|---------|
| `session_volunteers` | UNIQUE(`session_id`, `student_id`) | One volunteer assignment per student per session |
| `session_volunteers` | INDEX(`session_id`, `is_active`) | Fast filtering for active assignments |
| `volunteer_scan_logs` | UNIQUE(`attendance_check_id`) | One volunteer log per attendance check |
| `volunteer_scan_logs` | INDEX(`session_volunteer_id`) | Fast per-volunteer analytics |
| `attendance_checks` | UNIQUE(`window_id`, `student_id`) | Duplicate scan prevention |
| `attendance_windows` | UNIQUE(`qr_token`) | Fast QR lookup and uniqueness |

## Identity Contract

Volunteer token payloads use the volunteer student primary key, not the assignment row key.

- Correct ID in QR volunteer field: `Student.id`
- Not used for token payload identity: `SessionVolunteer.id`

This distinction is enforced in service-level validation hints and response schema guidance.

## Token and Shift Design

### Secret lifecycle

- Shift start generates a new 64-char hex secret (`secrets.token_hex(32)`).
- Secret is stored on `session_volunteers.secret_key`.
- Shift end clears `secret_key`, `shift_started_at`, and `shift_device_info`.
- Removing volunteer assignment deletes the assignment row and invalidates future checks.

### Token generation

Current implementation in `volunteer_token.py`:

- Rotation interval: 5 seconds.
- Grace: 1 previous interval (backward drift tolerance only).
- Token algorithm: HMAC-SHA256.
- Token size: first 16 hex chars of digest.
- Payload format: `"{volunteer_student_id}:{window_id}:{interval}"`.

Approximate effective lifetime per token:

$$\text{lifetime} \approx \text{current interval} + \text{1 previous interval} \approx 10\ \text{seconds}$$

Validation uses timing-safe comparison (`hmac.compare_digest`).

### Time sync checks

`POST /api/sessions/{session_id}/volunteer/time-check` helps volunteers detect clock drift:

- Warning threshold: absolute drift > 15 seconds.
- Error hint threshold: absolute drift > 30 seconds.

## End-to-End Flows

### 1. Assignment flow (President)

```mermaid
sequenceDiagram
    participant P as President/Admin
    participant API as Volunteer API
    participant VS as VolunteerService
    participant DB as Database

    P->>API: POST /api/sessions/{id}/volunteers
    API->>API: get_session_for_president (admin override allowed)
    API->>VS: assign_volunteers(session_id, student_ids)
    VS->>DB: Validate session and students
    VS->>DB: Check existing assignments (session_id, student_ids)
    VS->>DB: Insert session_volunteers rows
    VS-->>API: AssignVolunteersResponse
    API-->>P: 201 Created
```

### 2. Shift start and secret issuance (Volunteer)

```mermaid
sequenceDiagram
    participant V as Volunteer Student
    participant API as Volunteer API
    participant VS as VolunteerService
    participant DB as Database

    V->>API: GET /api/sessions/{id}/volunteer/start
    API->>VS: start_shift(session_id, student_id, user_agent)
    VS->>DB: Load assignment + session + windows
    VS->>VS: Validate active assignment
    VS->>VS: Generate fresh secret key
    VS->>DB: Save secret_key + shift_started_at + device_info
    VS-->>API: StartShiftResponse(secret_key, active_windows, server_time)
    API-->>V: 200 OK
```

### 3. Student marks attendance using volunteer QR

```mermaid
sequenceDiagram
    participant S as Student
    participant API as Attendance API
    participant AS as AttendanceService
    participant VS as VolunteerService
    participant DB as Database

    S->>API: POST /api/attendance/mark (type=volunteer)
    API->>AS: mark_attendance_volunteer(window_id, volunteer_id, token)

    AS->>DB: Load window
    AS->>DB: Early duplicate check on attendance_checks
    AS->>VS: validate_volunteer_token(window_id, volunteer_id, token)
    VS->>DB: Load assignment by session + student volunteer_id
    VS->>VS: Validate on-shift and token interval

    AS->>DB: Verify attendance_mode == VOLUNTEER
    AS->>DB: Verify student registration for activity
    AS->>DB: Verify window active and time range

    AS->>DB: Insert attendance_checks (verification_mode=VOLUNTEER_VERIFIED)
    AS->>DB: Insert volunteer_scan_logs linked to attendance_check
    AS-->>API: AttendanceMarkResponse(verified_by)
    API-->>S: 200 OK
```

## Volunteer-Mode Validation Order

In `mark_attendance_volunteer`, validation follows this order:

1. Window exists.
2. Student has not already marked this window (early duplicate check).
3. Volunteer token is valid for this session and volunteer assignment.
4. Session and activity are resolvable from window.
5. Window attendance mode is `VOLUNTEER`.
6. Scanning student is registered for the activity.
7. Window is active.
8. Current time is within `[opens_at, closes_at]`.
9. Attendance check insert succeeds (race-safe with DB uniqueness).
10. Volunteer scan log insert succeeds in same transaction.

This order intentionally favors clear duplicate responses before token-expiration noise.

## Endpoint Surface

### President and admin operations

- `GET /api/students/search`
- `POST /api/sessions/{session_id}/volunteers`
- `GET /api/sessions/{session_id}/volunteers`
- `DELETE /api/sessions/{session_id}/volunteers/{student_id}`
- `GET /api/sessions/{session_id}/volunteers/stats`
- `GET /api/activities/{activity_id}/volunteers/summary`

### Volunteer operations

- `GET /api/sessions/{session_id}/volunteer/start`
- `POST /api/sessions/{session_id}/volunteer/end`
- `GET /api/sessions/{session_id}/volunteer/scans`
- `GET /api/sessions/{session_id}/volunteer/status`
- `POST /api/sessions/{session_id}/volunteer/time-check`
- `GET /api/me/volunteer-window`

## Security and Anti-Abuse Controls

- Session-scoped assignment check before volunteer-only operations.
- Assignment deactivation support (`is_active` guard).
- On-shift requirement (`secret_key` and `shift_started_at` must both exist).
- Short token lifetime with rotation and grace window.
- Timing-safe token comparison.
- Attendance mode gating (`VOLUNTEER` vs `STATIC_QR`).
- Duplicate protection via unique constraints and `IntegrityError` handling.
- Auditable linkage from attendance record to volunteer identity and scan log.
- Device change warning on shift start when user-agent differs from previous shift.

## Analytics Outputs

Available aggregation views:

- Session-level volunteer stats:
  - Per-volunteer scan counts.
  - First and last scan timestamps.
  - Worked window numbers.
- Activity-level volunteer summary:
  - Volunteer count per session.
  - Total volunteer scans per session.
  - Activity-wide total volunteer scans.

## Operational Notes

- Polling endpoint (`/volunteer/scans`) supports incremental fetch with `since` and `server_time`.
- If volunteer is off-shift, scan polling returns empty data instead of an error.
- `volunteer_scan_logs.token_interval` exists but is optional and not currently populated in `mark_attendance_volunteer`.
- Current runtime token interval is 5 seconds. If any older document states 10 or 20 seconds, treat code in `volunteer_token.py` as source of truth.

## Related Documents

- API details: [docs/api/volunteer.md](../api/volunteer.md)
- Attendance integration: [docs/api/attendance.md](../api/attendance.md)
- Attendance architecture: [docs/architecture/attendance.md](./attendance.md)
- RBAC architecture: [docs/architecture/rbac-and-identity.md](./rbac-and-identity.md)
- Frontend token interval update note: [docs/features/VOLUNTEER_TOTP_UPDATE.md](../features/VOLUNTEER_TOTP_UPDATE.md)
