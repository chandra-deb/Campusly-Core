# Attendance System Architecture

## Data Model

```mermaid
erDiagram
    Activity ||--o{ ActivitySession : has
    ActivitySession ||--o{ AttendanceWindow : has
    AttendanceWindow ||--o{ AttendanceCheck : records
    Student ||--o{ AttendanceCheck : scans
    Activity ||--o{ ActivityRegistration : includes
    Student ||--o{ ActivityRegistration : registers

    Activity {
      int id PK
      string title
      int org_id FK
      string status
    }

    ActivitySession {
      int id PK
      int activity_id FK
      int session_number
      date session_date
      string location
      time start_time
      time end_time
      string status
    }

    AttendanceWindow {
      int id PK
      int session_id FK
      int window_number
      string qr_token UK
      datetime opens_at
      datetime closes_at
      bool is_active
      datetime created_at
    }

    Student {
      int id PK
      int user_id FK
      string student_code
    }

    AttendanceCheck {
      int id PK
      int window_id FK
      int student_id FK
      datetime scanned_at
      string device_info
      bool is_valid
    }

    ActivityRegistration {
      int id PK
      int activity_id FK
      int student_id FK
      string status
      datetime registered_at
    }
```

## Constraints

| Table | Constraint | Purpose |
|-------|------------|---------|
| `attendance_checks` | UNIQUE(window_id, student_id) | One scan per student per window |
| `attendance_windows` | UNIQUE(qr_token) | Each QR code is globally unique |
| `activity_registrations` | UNIQUE(activity_id, student_id) | One registration per student |

## Indexes

### attendance_windows
- `idx_windows_session_number` - (session_id, window_number)
- `idx_windows_qr_token` - (qr_token) UNIQUE

### attendance_checks
- `idx_attendance_checks_unique_window_student` - (window_id, student_id) UNIQUE
- `idx_attendance_checks_student_scanned` - (student_id, scanned_at)
- `idx_attendance_checks_window_scanned` - (window_id, scanned_at)

---

## Sequence Diagrams

### President Creates Window

```mermaid
sequenceDiagram
    participant P as President
    participant API as Backend
    participant DB as Database

    P->>API: POST /sessions/{id}/windows\n{ is_live: true, duration_minutes: 10 }
    API->>DB: Verify president owns session
    DB-->>API: Ownership OK

    Note over API: Generate secure QR token\nsecrets.token_urlsafe(8)
    Note over API: Calculate window times\nopens_at = NOW, closes_at = NOW + 10 min

    API->>DB: Get next window_number
    DB-->>API: Next number
    API->>DB: INSERT AttendanceWindow
    DB-->>API: Inserted row

    API-->>P: Return window + QR token
    Note over P: Display QR code on screen
```

### Student Scans QR

```mermaid
sequenceDiagram
    participant S as Student
    participant API as Backend
    participant DB as Database

    S->>API: POST /attendance/scan\n{ qr_token: "abc123..." }
    Note over API: Verify JWT and resolve student_id

    API->>DB: Find window by qr_token
    DB-->>API: Window + session
    API->>DB: Resolve activity_id via session
    DB-->>API: activity_id
    API->>DB: Check student registration
    DB-->>API: Registration status

    Note over API: Validate\nwindow exists\nwindow is_active\nNOW >= opens_at\nNOW <= closes_at\nnot already scanned

    API->>DB: Check duplicate
    DB-->>API: Not found
    API->>DB: INSERT AttendanceCheck
    DB-->>API: Inserted row

    API-->>S: Return success
```

---

## Validation Flow

```mermaid
flowchart TD
    start[Receive QR token] --> q1{1. Token exists in DB?}
    q1 -->|No| invalid[Invalid QR code]
    q1 -->|Yes| q2{2. Student registered for activity?}

    q2 -->|No| notRegistered[Not registered]
    q2 -->|Yes| q3{3. Window is_active?}

    q3 -->|No| closed[Window closed]
    q3 -->|Yes| q4{4. NOW >= opens_at?}

    q4 -->|No| notYet[Not yet active]
    q4 -->|Yes| q5{5. NOW <= closes_at?}

    q5 -->|No| expired[Expired]
    q5 -->|Yes| q6{6. Not already scanned?}

    q6 -->|No| duplicate[Already scanned]
    q6 -->|Yes| success[Success: record attendance check]
```

---

## Window State Diagram

```mermaid
stateDiagram-v2
    [*] --> CREATED
    CREATED --> OPEN: NOW >= opens_at
    OPEN --> MANUALLY_CLOSED: manual close
    OPEN --> EXPIRED: NOW > closes_at

    MANUALLY_CLOSED --> CANNOT_SCAN
    EXPIRED --> CANNOT_SCAN

    state CREATED {
        [*] --> PendingOpen
        PendingOpen: is_active=true
        PendingOpen: NOW < opens_at
    }

    state OPEN {
        [*] --> Active
        Active: is_active=true
        Active: opens_at <= NOW <= closes_at
    }

    state MANUALLY_CLOSED {
        [*] --> Closed
        Closed: is_active=false
    }

    state EXPIRED {
        [*] --> TimeExpired
        TimeExpired: is_active=true
        TimeExpired: NOW > closes_at
    }

    state CANNOT_SCAN {
        [*] --> Rejected
        Rejected: scan rejected
    }
```
