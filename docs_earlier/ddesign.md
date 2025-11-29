```mermaid
erDiagram

    USERS ||--o| STUDENTS : "is"
    USERS ||--o{ ORGANIZATION_ROLES : "assigned"

    STUDENTS ||--o{ ORGANIZATION_ROLES : "has"
    STUDENTS ||--o{ ACTIVITY_REGISTRATIONS : registers
    STUDENTS ||--o{ ATTENDANCE_CHECKS : checks
    STUDENTS ||--o{ STAMPS : earns
    STUDENTS ||--o{ CERTIFICATES : receives

    ORGANIZATIONS ||--o{ ORGANIZATION_ROLES : "has"
    ORGANIZATIONS ||--o{ ACTIVITIES : has

    ACTIVITIES ||--o{ ACTIVITY_SESSIONS : includes
    ACTIVITIES ||--o{ ACTIVITY_REGISTRATIONS : has
    ACTIVITIES ||--o| ACTIVITY_CAPACITY : "has_limit"
    ACTIVITIES ||--o{ STAMP_RULES : defines
    ACTIVITIES ||--o{ CERTIFICATES : generates

    STAMP_RULES ||--o{ STAMPS : produces

    ACTIVITY_CAPACITY ||--o{ REGISTRATION_WAITLIST : "manages"

    ACTIVITY_SESSIONS ||--o{ ATTENDANCE_WINDOWS : has

    ATTENDANCE_WINDOWS ||--o{ ATTENDANCE_CHECKS : recorded_in

    USERS {
        string id PK
        string email UK
        string password_hash
        string name
        string user_type
        datetime created_at
        datetime last_login
        boolean is_active
    }

    STUDENTS {
        string id PK
        string user_id FK
        string student_id UK
        string department
        int year
        string phone
    }

    ORGANIZATIONS {
        string id PK
        string name
        string description
        string created_by FK
    }

    ORGANIZATION_ROLES {
        string id PK
        string student_id FK
        string org_id FK
        string role
        datetime assigned_at
        string assigned_by FK
        boolean is_active
    }

    ACTIVITIES {
        string id PK
        string org_id FK
        string title
        string description
        string category
        string type
        date registration_open
        date registration_close
        date start_date
        date end_date
        string status
    }

    ACTIVITY_SESSIONS {
        string id PK
        string activity_id FK
        int session_number
        date session_date
        int total_windows
    }

    STAMP_RULES {
        string id PK
        string activity_id FK
        string rule_type
        int required_sessions
        int from_session_number
        int to_session_number
        string name
        int order
    }

    ACTIVITY_CAPACITY {
        string id PK
        string activity_id FK
        int max_participants
        int current_count
        boolean has_waitlist
        int waitlist_max
    }

    REGISTRATION_WAITLIST {
        string id PK
        string activity_id FK
        string student_id FK
        int position
        datetime joined_at
        string status
    }

    ATTENDANCE_WINDOWS {
        string id PK
        string session_id FK
        datetime opens_at
        datetime closes_at
        string qr_code_url
    }

    ATTENDANCE_CHECKS {
        string id PK
        string window_id FK
        string student_id FK
        datetime timestamp
        boolean is_valid
    }

    ACTIVITY_REGISTRATIONS {
        string id PK
        string activity_id FK
        string student_id FK
        datetime registered_at
        string status
    }

    STAMPS {
        string id PK
        string student_id FK
        string activity_id FK
        string stamp_rule_id FK
        datetime earned_on
        string issued_by
    }

    CERTIFICATES {
        string id PK
        string activity_id FK
        string student_id FK
        string type
        datetime issued_on
        string verification_code
    }
```

### Publish-Time Constraint Rules

- **Stamp rules lock at publish:** once an activity transitions to `PUBLISHED`, its `STAMP_RULES` records become immutable. Presidents must delete/recreate the activity (while in `DRAFT`) if they need different stamp logic.
- **Sessions stay flexible:** `ACTIVITY_SESSIONS` (dates, ordering, total windows) remain editable while the parent activity is `DRAFT`, `PUBLISHED`, or `ACTIVE`. Changes are blocked only after a session is marked completed (e.g., all windows closed and attendance processed).
- **Attendance windows stay flexible:** presidents can add/remove/update `ATTENDANCE_WINDOWS` any time before or during the session's live window. Once a window's closing timestamp has passed, that window is locked to preserve attendance integrity.

These rules balance integrity (stamps) with operational flexibility (sessions & windows) for real events.