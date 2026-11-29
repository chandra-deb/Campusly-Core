# Attendance System Architecture

## Data Model

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                           ATTENDANCE DATA MODEL                              │
└─────────────────────────────────────────────────────────────────────────────┘

┌──────────────┐       ┌──────────────────┐       ┌───────────────────┐
│   Activity   │ 1───* │  ActivitySession │ 1───* │ AttendanceWindow  │
│──────────────│       │──────────────────│       │───────────────────│
│ id           │       │ id               │       │ id                │
│ title        │       │ activity_id (FK) │       │ session_id (FK)   │
│ org_id       │       │ session_number   │       │ window_number     │
│ status       │       │ session_date     │       │ qr_token (unique) │
│ ...          │       │ location         │       │ opens_at          │
└──────────────┘       │ start_time       │       │ closes_at         │
       │               │ end_time         │       │ is_active         │
       │               │ status           │       │ created_at        │
       │               └──────────────────┘       │                   │
       │                                          └───────────────────┘
       │                                                   │
       │                                                   │ 1
       │                                                   │
       │                                                   ▼ *
       │               ┌──────────────────┐       ┌───────────────────┐
       │               │     Student      │ 1───* │  AttendanceCheck  │
       │               │──────────────────│       │───────────────────│
       │               │ id               │       │ id                │
       │               │ user_id (FK)     │       │ window_id (FK)    │
       │               │ student_code     │       │ student_id (FK)   │
       │               │ ...              │       │ scanned_at        │
       │               └──────────────────┘       │ device_info       │
       │                        │                 │ is_valid          │
       │                        │                 └───────────────────┘
       ▼ *                      │
┌──────────────────────┐        │
│ ActivityRegistration │ *──────┘
│──────────────────────│
│ id                   │
│ activity_id (FK)     │
│ student_id (FK)      │
│ status               │
│ registered_at        │
└──────────────────────┘
```

## Constraints

| Table | Constraint | Purpose |
|-------|------------|---------|
| `attendance_checks` | UNIQUE(window_id, student_id) | One scan per student per window |
| `attendance_windows` | UNIQUE(qr_token) | Each QR code is globally unique |
| `activity_registrations` | UNIQUE(activity_id, student_id) | One registration per student |

## Indexes

### attendance_windows
- `idx_windows_session_number` — (session_id, window_number)
- `idx_windows_qr_token` — (qr_token) UNIQUE

### attendance_checks
- `idx_attendance_checks_unique_window_student` — (window_id, student_id) UNIQUE
- `idx_attendance_checks_student_scanned` — (student_id, scanned_at)
- `idx_attendance_checks_window_scanned` — (window_id, scanned_at)

---

## Sequence Diagrams

### First and later walk-in check-ins

```mermaid
sequenceDiagram
    participant V as Student or assigned volunteer
    participant A as FastAPI attendance service
    participant P as PostgreSQL
    V->>A: Submit the rotating QR or verify the student manually
    A->>A: Validate student, verifier, window, and activity
    A->>P: Begin transaction and read walk-in participation
    opt First accepted check-in
        A->>P: Insert WALK_IN registration if absent
    end
    A->>P: Insert window mark and volunteer scan log
    A->>P: Commit
    A-->>V: Attendance recorded
```

The registration is unique by activity and student. A mark is unique by window
and student. When a mark cannot be saved, PostgreSQL rolls back any registration
created in the same transaction. See [ADR-0027](../decisions/0027-walk-in-attendance.md).

### Geofenced check-in

A president first selects a saved venue or captures the current phone location.
The center and radius are copied onto the session; the `venues` table itself is
only a preset catalog. Every check-in path evaluates the device location on the
server before the attendance mark is inserted.

```mermaid
sequenceDiagram
    participant O as Organizer (cams-h5)
    participant S as FastAPI sessions API
    participant V as Participant device
    participant A as FastAPI attendance service
    participant P as PostgreSQL
    O->>S: PATCH session geofence (venue_id or coords)
    S->>P: Copy venue center/radius onto session
    V->>A: Check-in token + WGS-84 location + accuracy
    A->>P: Read session geofence
    A->>A: Haversine distance; apply accuracy/staleness policy
    alt ENFORCED and failed
        A-->>V: 400 with OUTSIDE_GEOFENCE / LOCATION_* code
    else ADVISORY or passed
        A->>P: Insert attendance check with distance and result
        A-->>V: Attendance recorded
    end
```

The geofence result is stored on `attendance_checks` as audit metadata; raw
student coordinates are not retained. See
[ADR-0028](../decisions/0028-venue-geofence.md).

### President Creates Window

```
┌──────────────┐                    ┌──────────────┐                    ┌──────────────┐
│   PRESIDENT  │                    │   BACKEND    │                    │   DATABASE   │
└──────┬───────┘                    └──────┬───────┘                    └──────┬───────┘
       │                                   │                                   │
       │  POST /sessions/{id}/windows      │                                   │
       │  { is_live: true,                 │                                   │
       │    duration_minutes: 10 }         │                                   │
       │ ─────────────────────────────────>│                                   │
       │                                   │                                   │
       │                                   │  1. Verify president owns session │
       │                                   │ ─────────────────────────────────>│
       │                                   │<─────────────────────────────────│
       │                                   │                                   │
       │                                   │  2. Generate secure QR token      │
       │                                   │     secrets.token_urlsafe(8)      │
       │                                   │                                   │
       │                                   │  3. Calculate window times:       │
       │                                   │     opens_at = NOW                │
       │                                   │     closes_at = NOW + 10 min      │
       │                                   │                                   │
       │                                   │  4. Get next window_number        │
       │                                   │ ─────────────────────────────────>│
       │                                   │<─────────────────────────────────│
       │                                   │                                   │
       │                                   │  5. INSERT AttendanceWindow       │
       │                                   │ ─────────────────────────────────>│
       │                                   │<─────────────────────────────────│
       │                                   │                                   │
       │  6. Return window + QR token      │                                   │
       │<─────────────────────────────────│                                   │
       │                                   │                                   │
       │  7. Display QR code on screen     │                                   │
       ▼                                   ▼                                   ▼
```

### Student Scans QR

```
┌──────────────┐                    ┌──────────────┐                    ┌──────────────┐
│   STUDENT    │                    │   BACKEND    │                    │   DATABASE   │
└──────┬───────┘                    └──────┬───────┘                    └──────┬───────┘
       │                                   │                                   │
       │  POST /attendance/scan            │                                   │
       │  { qr_token: "abc123..." }        │                                   │
       │ ─────────────────────────────────>│                                   │
       │                                   │                                   │
       │                                   │  1. Verify JWT → student_id       │
       │                                   │                                   │
       │                                   │  2. Find window by qr_token       │
       │                                   │ ─────────────────────────────────>│
       │                                   │<─────────────────────────────────│
       │                                   │                                   │
       │                                   │  3. Get activity_id via session   │
       │                                   │ ─────────────────────────────────>│
       │                                   │<─────────────────────────────────│
       │                                   │                                   │
       │                                   │  4. CHECK REGISTRATION            │
       │                                   │ ─────────────────────────────────>│
       │                                   │<─────────────────────────────────│
       │                                   │                                   │
       │                                   │  5. VALIDATE:                     │
       │                                   │     ├─ Window exists? ✓           │
       │                                   │     ├─ Student registered? ✓      │
       │                                   │     ├─ Window is_active? ✓        │
       │                                   │     ├─ NOW >= opens_at? ✓         │
       │                                   │     ├─ NOW <= closes_at? ✓        │
       │                                   │     └─ Not already scanned? ✓     │
       │                                   │                                   │
       │                                   │  6. Check duplicate               │
       │                                   │ ─────────────────────────────────>│
       │                                   │<─────────────────────────────────│
       │                                   │                                   │
       │                                   │  7. INSERT AttendanceCheck        │
       │                                   │ ─────────────────────────────────>│
       │                                   │<─────────────────────────────────│
       │                                   │                                   │
       │  8. Return success                │                                   │
       │<─────────────────────────────────│                                   │
       ▼                                   ▼                                   ▼
```

---

## Validation Flow

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                         QR SCAN VALIDATION ORDER                             │
└─────────────────────────────────────────────────────────────────────────────┘

                    ┌─────────────────────────┐
                    │   Receive QR Token      │
                    └───────────┬─────────────┘
                                │
                                ▼
                    ┌─────────────────────────┐
                    │ 1. Token exists in DB?  │
                    └───────────┬─────────────┘
                           ╱    │    ╲
                       NO ╱     │     ╲ YES
                         ╱      │      ╲
                        ▼       │       ▼
            ┌─────────────┐     │    ┌─────────────────────────┐
            │ "Invalid    │     │    │ 2. Student registered   │
            │  QR code"   │     │    │    for activity?        │
            └─────────────┘     │    └───────────┬─────────────┘
                                │           ╱    │    ╲
                                │       NO ╱     │     ╲ YES
                                │         ╱      │      ╲
                                │        ▼       │       ▼
                                │  ┌─────────────┐    ┌─────────────────────────┐
                                │  │ "Not        │    │ 3. Window is_active?    │
                                │  │ registered" │    └───────────┬─────────────┘
                                │  └─────────────┘           ╱    │    ╲
                                │                        NO ╱     │     ╲ YES
                                │                          ╱      │      ╲
                                │                         ▼       │       ▼
                                │              ┌─────────────┐    │  ┌─────────────────────────┐
                                │              │ "Window     │    │  │ 4. NOW >= opens_at?     │
                                │              │  closed"    │    │  └───────────┬─────────────┘
                                │              └─────────────┘    │         ╱    │    ╲
                                │                                 │     NO ╱     │     ╲ YES
                                │                                 │       ╱      │      ╲
                                │                                 │      ▼       │       ▼
                                │                      ┌─────────────┐   │  ┌─────────────────────────┐
                                │                      │ "Not yet    │   │  │ 5. NOW <= closes_at?    │
                                │                      │  active"    │   │  └───────────┬─────────────┘
                                │                      └─────────────┘   │         ╱    │    ╲
                                │                                        │     NO ╱     │     ╲ YES
                                │                                        │       ╱      │      ╲
                                │                                        │      ▼       │       ▼
                                │                             ┌─────────────┐   │  ┌─────────────────────────┐
                                │                             │ "Expired"   │   │  │ 6. Not already scanned? │
                                │                             └─────────────┘   │  └───────────┬─────────────┘
                                │                                               │         ╱    │    ╲
                                │                                               │     NO ╱     │     ╲ YES
                                │                                               │       ╱      │      ╲
                                │                                               │      ▼       │       ▼
                                │                                    ┌─────────────┐   │  ┌─────────────────┐
                                │                                    │ "Already    │   │  │ ✅ SUCCESS       │
                                │                                    │  scanned"   │   │  │ Record check    │
                                │                                    └─────────────┘   │  └─────────────────┘
                                │                                                      │
                                └──────────────────────────────────────────────────────┘
```

---

## Window State Diagram

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                      ATTENDANCE WINDOW STATES                                │
└─────────────────────────────────────────────────────────────────────────────┘

                         ┌─────────────────┐
                         │    CREATED      │
                         │  is_active=true │
                         │  NOW < opens_at │
                         └────────┬────────┘
                                  │
                                  │ Time passes...
                                  │ NOW >= opens_at
                                  ▼
                         ┌─────────────────┐
                         │     OPEN        │◄──────────────────┐
                         │  is_active=true │                   │
                         │  opens <= NOW   │                   │
                         │  NOW <= closes  │                   │
                         └────────┬────────┘                   │
                                  │                            │
                    ┌─────────────┼─────────────┐              │
                    │             │             │              │
                    ▼             ▼             │              │
         ┌─────────────────┐    Time           │              │
         │ MANUALLY CLOSED │    passes...      │              │
         │ is_active=false │    NOW > closes   │              │
         └─────────────────┘      │            │              │
                    │             ▼            │              │
                    │    ┌─────────────────┐   │              │
                    │    │    EXPIRED      │   │              │
                    │    │  is_active=true │   │              │
                    │    │  NOW > closes   │   │              │
                    │    └─────────────────┘   │              │
                    │             │            │              │
                    └─────────────┼────────────┘              │
                                  │                           │
                                  ▼                           │
                         ┌─────────────────┐                  │
                         │  CANNOT SCAN    │──────────────────┘
                         │                 │    (unless reopened
                         │  Scan rejected  │     - future feature)
                         └─────────────────┘
```
