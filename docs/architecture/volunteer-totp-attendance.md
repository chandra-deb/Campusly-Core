# Volunteer TOTP Attendance Architecture

## Summary

This document describes how CAMS implements volunteer-based attendance verification using short-lived HMAC tokens (TOTP-style rotation).

The scope is the real implementation in:

- `app/utils/volunteer_token.py`
- `app/services/volunteer_service.py`
- `app/services/attendance_service.py`
- `app/api/endpoints/volunteer.py`
- `app/api/endpoints/attendance.py`

## Problem

Static projector QR works for many events, but large or distributed venues need:

- Parallel verification points
- Clear accountability for who verified attendance
- Fast token rotation to reduce replay risk

## Core Architecture

### Components

| Component | Responsibility |
|-----------|----------------|
| `SessionVolunteer` | Session-scoped volunteer assignment, shift state, and secret storage |
| `VolunteerScanLog` | Audit trail for volunteer-verified attendance checks |
| `AttendanceCheck` | Final attendance record (includes verification metadata) |
| `VolunteerService` | Shift lifecycle and token validation |
| `AttendanceService.mark_attendance_volunteer` | Student scan validation pipeline and attendance write |
| `volunteer_token.py` | Secret generation, interval math, HMAC token validation, time sync checks |

### Data Relationships

```mermaid
erDiagram
    ActivitySession ||--o{ SessionVolunteer : has
    Student ||--o{ SessionVolunteer : assigned

    AttendanceWindow ||--o{ AttendanceCheck : records
    SessionVolunteer ||--o{ VolunteerScanLog : creates
    AttendanceCheck ||--o| VolunteerScanLog : links

    SessionVolunteer {
      int id PK
      int session_id FK
      int student_id FK
      string secret_key
      datetime shift_started_at
      bool is_active
    }

    AttendanceCheck {
      int id PK
      int window_id FK
      int student_id FK
      int verified_by_student_id FK
      enum verification_mode
      datetime scanned_at
    }

    VolunteerScanLog {
      int id PK
      int session_volunteer_id FK
      int attendance_check_id FK
      int window_id FK
      int scanned_student_id FK
      int token_interval
      datetime scanned_at
    }
```

## TOTP-Style Token Design

### Secret Lifecycle

1. Volunteer starts shift via `GET /api/sessions/{session_id}/volunteer/start`.
2. Backend generates a fresh secret with `secrets.token_hex(32)` (64 hex characters).
3. Secret is stored in `session_volunteers.secret_key`.
4. Shift end clears `secret_key`, `shift_started_at`, and `shift_device_info`.

### Token Algorithm

- Rotation interval: `5` seconds (`ROTATION_INTERVAL_SECONDS`)
- Grace window: `1` previous interval only (`GRACE_INTERVALS = 1`)
- Hash: HMAC-SHA256
- Output: first `16` hex chars of digest
- Payload format:

```text
"{volunteer_student_id}:{window_id}:{interval}"
```

Reference pseudocode:

```text
interval = floor(unix_time / 5)
payload = f"{volunteer_id}:{window_id}:{interval}"
token = HMAC_SHA256(secret_key, payload).hexdigest()[:16]
```

### Effective Token Lifetime

Validation accepts:

- current interval
- previous interval

So practical acceptance is about 10 seconds total (current 5s slice plus previous 5s slice).

## Identity Contract (Critical)

The QR volunteer identity must be the volunteer student ID, not assignment ID.

- QR `volunteer_id` value: `StartShiftResponse.student_id`
- Not valid for token identity: `StartShiftResponse.assignment_id`

The backend enforces this in `validate_volunteer_token` by matching:

- `SessionVolunteer.session_id == window.session_id`
- `SessionVolunteer.student_id == volunteer_id`

## End-to-End Request Flow

```mermaid
sequenceDiagram
    participant V as Volunteer App
    participant Student as Student App
    participant API as FastAPI
    participant VS as VolunteerService
    participant AS as AttendanceService
    participant DB as Database

    V->>API: GET /sessions/{id}/volunteer/start
    API->>VS: start_shift(session_id, student_id)
    VS->>DB: save new secret_key + shift_started_at
    VS-->>V: secret_key + server_time + active_windows

    Student->>API: POST /attendance/mark (type=volunteer)
    API->>AS: mark_attendance_volunteer(window_id, volunteer_id, token)

    AS->>DB: load window + early duplicate check
    AS->>VS: validate_volunteer_token(window_id, volunteer_id, token)
    VS->>DB: verify assignment + on-shift + active
    VS-->>AS: volunteer assignment

    AS->>DB: verify mode VOLUNTEER + registration + window open
    AS->>DB: insert AttendanceCheck(verification_mode=VOLUNTEER_VERIFIED)
    AS->>DB: insert VolunteerScanLog
    AS-->>Student: success + verified_by volunteer name
```

## Validation Pipeline in Mark Attendance

Current validation order in `AttendanceService.mark_attendance_volunteer`:

1. Window exists.
2. Early duplicate check on `(window_id, student_id)`.
3. Volunteer token validation (window + assignment + shift + token).
4. Session resolves from window.
5. Window attendance mode must be `VOLUNTEER`.
6. Student must be registered for the parent activity.
7. Window must be active.
8. Current time must be within `opens_at` and `closes_at`.
9. Insert `AttendanceCheck` with `verified_by_student_id` and `VOLUNTEER_VERIFIED`.
10. Insert `VolunteerScanLog` in the same transaction.

## Time Sync Design

Endpoint: `POST /api/sessions/{session_id}/volunteer/time-check`

Utility: `check_time_sync(client_timestamp)`

Thresholds:

- Warning when absolute drift is greater than 15 seconds
- Error hint when absolute drift is greater than 30 seconds

Returned data includes server time, drift, and user-facing warning/hint fields.

## Storage Constraints and Safety

| Table | Constraint or Index | Purpose |
|-------|---------------------|---------|
| `session_volunteers` | UNIQUE(`session_id`, `student_id`) | Prevent duplicate assignment per session |
| `session_volunteers` | INDEX(`session_id`, `is_active`) | Fast active volunteer lookup |
| `attendance_checks` | UNIQUE(`window_id`, `student_id`) | Prevent duplicate attendance marks |
| `volunteer_scan_logs` | UNIQUE(`attendance_check_id`) | One volunteer log per attendance record |

Race safety:

- Service does early duplicate check for better UX.
- DB uniqueness still enforces idempotency during concurrent requests.
- `IntegrityError` is mapped to conflict response.

## Error Semantics (Volunteer Mode)

Common business errors include:

- `WINDOW_NOT_FOUND`
- `ALREADY_MARKED`
- `VOLUNTEER_NOT_FOUND`
- `VOLUNTEER_OFF_SHIFT`
- `TOKEN_INVALID`
- `WRONG_ATTENDANCE_MODE`
- `NOT_REGISTERED`
- `WINDOW_CLOSED`
- `WINDOW_NOT_OPEN`
- `WINDOW_EXPIRED`

These are returned through custom exception mapping with human-readable hints.

## Security Notes

- Token validation uses timing-safe comparison (`hmac.compare_digest`).
- Volunteer must be both active and on-shift (`secret_key` + `shift_started_at`).
- Token replay window is intentionally short due to 5-second interval rotation.
- Attendance mode gate prevents volunteer payload use against static-QR windows.

Current implementation note:

- `VolunteerScanLog.token_interval` exists in schema for debugging, but is not currently populated during attendance write.

## Operational Guidance

- Frontend should regenerate volunteer QR every 5 seconds.
- Call time-check at shift start and when repeated token failures happen.
- If token validation fails often, verify device clock auto-sync and QR refresh cadence.

## Related Documentation

- [Volunteer System Architecture](./volunteer-system.md)
- [Attendance Architecture](./attendance.md)
- [Volunteer API](../api/volunteer.md)
- [Attendance API](../api/attendance.md)
- [Volunteer TOTP Frontend Update](../features/VOLUNTEER_TOTP_UPDATE.md)