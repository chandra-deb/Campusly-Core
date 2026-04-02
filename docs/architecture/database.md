# Database Design

## Summary

CAMS uses a relational database with 13 core tables. The schema supports user management, organization hierarchy, activity lifecycle, attendance tracking, and stamp/certificate issuance.

> **Decision Record:** See [ADR-0009: Dual-Model Role-Based Access Control](../decisions/0009-dual-model-rbac-architecture.md) for details on why `User` and `OrganizationRole` are decoupled.

---

## Entity Relationship Diagram

```
┌─────────────┐       ┌──────────────────┐       ┌─────────────────┐
│    User     │───────│     Student      │───────│OrganizationRole │
│   (users)   │ 1:1   │   (students)     │  1:N  │  (org_roles)    │
└─────────────┘       └──────────────────┘       └─────────────────┘
      │                                                   │
      │ 1:N                                               │ N:1
      ▼                                                   ▼
┌─────────────────┐                              ┌─────────────────┐
│  Organization   │◄─────────────────────────────│   Activity      │
│(organizations)  │         N:1                  │  (activities)   │
└─────────────────┘                              └─────────────────┘
                                                        │
                    ┌───────────────────────────────────┼───────────────────────────────┐
                    │                    │              │              │                │
                    ▼ 1:N                ▼ 1:N          ▼ 1:N          ▼ 1:N            ▼ 1:N
           ┌────────────────┐   ┌────────────┐  ┌──────────────┐  ┌────────────┐  ┌────────────┐
           │ActivitySession │   │ StampRule  │  │Activity      │  │Registration│  │Certificate │
           │(activity_      │   │(stamp_rules│  │Registration  │  │Waitlist    │  │(certificates)
           │ sessions)      │   │            │  │              │  │            │  └────────────┘
           └────────────────┘   └────────────┘  └──────────────┘  └────────────┘
                    │                                   │
                    ▼ 1:N                               │
           ┌────────────────┐                           │
           │Attendance      │                           │
           │Window          │                           │
           │(attendance_    │                           │
           │ windows)       │                           │
           └────────────────┘                           │
                    │                                   │
                    ▼ 1:N                               │
           ┌────────────────┐                           │
           │Attendance      │◄──────────────────────────┘
           │Check           │      (student tracked)
           │(attendance_    │
           │ checks)        │
           └────────────────┘
                    │
                    ▼ (leads to)
           ┌────────────────┐
           │     Stamp      │
           │   (stamps)     │
           └────────────────┘
```

---

## Tables

### Core User Tables

#### `users`
| Column | Type | Constraints | Description |
|--------|------|-------------|-------------|
| id | VARCHAR(36) | PK | UUID for user ID |
| email | VARCHAR(255) | UNIQUE, NOT NULL | Login email |
| password_hash | VARCHAR(255) | NOT NULL | Hashed password |
| name | VARCHAR(32) | NOT NULL | Display name |
| user_type | ENUM | NOT NULL | ADMIN or STUDENT |
| is_active | BOOLEAN | DEFAULT TRUE | Account status |
| email_verified | BOOLEAN | DEFAULT FALSE | Whether the user completed email verification |
| created_at | DATETIME | NOT NULL | Account creation |
| last_login | DATETIME | NULL | Last login time |

**Migration Note**:
- migration `676a058c718f_add_email_verified_to_users.py` backfills existing rows as verified during rollout
- new student accounts default to `email_verified = false`
- admin bootstrap accounts are created as verified

#### `students`
| Column | Type | Constraints | Description |
|--------|------|-------------|-------------|
| id | INTEGER | PK, AUTO | Student record ID |
| user_id | VARCHAR(36) | FK → users, UNIQUE | Link to user account |
| student_id | VARCHAR(20) | UNIQUE, NOT NULL | University student ID |
| department | VARCHAR(100) | NULL | Department name |
| year | INTEGER | NULL | Study year (1-6) |
| phone | VARCHAR(20) | NULL | Contact phone |
| created_at | DATETIME | NOT NULL | Record creation |

### Organization Tables

#### `organizations`
| Column | Type | Constraints | Description |
|--------|------|-------------|-------------|
| id | INTEGER | PK, AUTO | Organization ID |
| name | VARCHAR(64) | UNIQUE, NOT NULL | Organization name |
| description | TEXT | NULL | Description |
| created_by | VARCHAR(36) | FK → users | Admin who created |
| is_active | BOOLEAN | DEFAULT TRUE | Active status |
| created_at | DATETIME | NOT NULL | Creation time |

#### `organization_roles`
| Column | Type | Constraints | Description |
|--------|------|-------------|-------------|
| id | INTEGER | PK, AUTO | Role assignment ID |
| student_id | INTEGER | FK → students | Student with role |
| org_id | INTEGER | FK → organizations | Organization |
| role | ENUM | NOT NULL | PRESIDENT or MEMBER |
| assigned_at | DATETIME | NOT NULL | When assigned |
| assigned_by | VARCHAR(36) | FK → users | Admin who assigned |

**Unique Constraint**: `(org_id, role)` where `role = PRESIDENT` (one president per org)

### Activity Tables

#### `activities`
| Column | Type | Constraints | Description |
|--------|------|-------------|-------------|
| id | INTEGER | PK, AUTO | Activity ID |
| org_id | INTEGER | FK → organizations | Owning organization |
| created_by | VARCHAR(36) | FK → users | Creator (president/admin) |
| title | VARCHAR(255) | NOT NULL | Activity title |
| description | TEXT | NULL | Description |
| category | VARCHAR(100) | NULL | e.g., "Technology" |
| location | VARCHAR(500) | NULL | Event location |
| type | ENUM | NOT NULL | GENERAL or COMPETITION |
| max_participants | INTEGER | NULL | Capacity (NULL = unlimited) |
| has_waitlist | BOOLEAN | DEFAULT FALSE | Enable waitlist |
| waitlist_max | INTEGER | NULL | Max waitlist size |
| registration_open | DATETIME | NULL | Registration opens |
| registration_close | DATETIME | NULL | Registration closes |
| start_date | DATETIME | NOT NULL | Activity starts |
| end_date | DATETIME | NOT NULL | Activity ends |
| status | ENUM | NOT NULL | DRAFT, PUBLISHED, etc. |
| published_at | DATETIME | NULL | When published |
| created_at | DATETIME | NOT NULL | Creation time |
| updated_at | DATETIME | NOT NULL | Last update |

#### `activity_sessions`
| Column | Type | Constraints | Description |
|--------|------|-------------|-------------|
| id | INTEGER | PK, AUTO | Session ID |
| activity_id | INTEGER | FK → activities | Parent activity |
| session_number | INTEGER | NOT NULL | Order (1, 2, 3...) |
| date | DATE | NOT NULL | Session date |
| title | VARCHAR(255) | NULL | Optional title |
| description | TEXT | NULL | Session description |
| start_time | TIME | NULL | Start time |
| end_time | TIME | NULL | End time |
| location | VARCHAR(500) | NULL | Session-specific location |
| created_at | DATETIME | NOT NULL | Creation time |

**Unique Constraint**: `(activity_id, date)` - one session per date

### Attendance Tables

#### `attendance_windows`
| Column | Type | Constraints | Description |
|--------|------|-------------|-------------|
| id | INTEGER | PK, AUTO | Window ID |
| session_id | INTEGER | FK → activity_sessions | Parent session |
| window_number | INTEGER | NOT NULL | Order within session |
| qr_token | VARCHAR(64) | UNIQUE, NOT NULL | Unique QR code token |
| opens_at | DATETIME | NOT NULL | Window opens |
| closes_at | DATETIME | NOT NULL | Window closes |
| is_active | BOOLEAN | DEFAULT TRUE | Manually deactivated? |
| created_at | DATETIME | NOT NULL | Creation time |

#### `attendance_checks`
| Column | Type | Constraints | Description |
|--------|------|-------------|-------------|
| id | INTEGER | PK, AUTO | Check ID |
| window_id | INTEGER | FK → attendance_windows | Which window |
| student_id | INTEGER | FK → students | Who scanned |
| scanned_at | DATETIME | NOT NULL | Scan timestamp |
| device_info | VARCHAR(500) | NULL | User agent string |
| created_at | DATETIME | NOT NULL | Record creation |

**Unique Constraint**: `(window_id, student_id)` - one scan per student per window

### Registration Tables

#### `activity_registrations`
| Column | Type | Constraints | Description |
|--------|------|-------------|-------------|
| id | INTEGER | PK, AUTO | Registration ID |
| activity_id | INTEGER | FK → activities | Activity |
| student_id | INTEGER | FK → students | Registered student |
| status | ENUM | NOT NULL | REGISTERED, WITHDRAWN, etc. |
| registered_at | DATETIME | NOT NULL | Registration time |
| withdrawn_at | DATETIME | NULL | Withdrawal time |
| cancelled_at | DATETIME | NULL | Cancellation time |
| cancelled_by | VARCHAR(36) | FK → users | Who cancelled |
| cancel_reason | TEXT | NULL | Cancellation reason |
| created_at | DATETIME | NOT NULL | Record creation |

**Unique Constraint**: `(activity_id, student_id)` - one registration per student

#### `registration_waitlist`
| Column | Type | Constraints | Description |
|--------|------|-------------|-------------|
| id | INTEGER | PK, AUTO | Waitlist entry ID |
| activity_id | INTEGER | FK → activities | Activity |
| student_id | INTEGER | FK → students | Waiting student |
| position | INTEGER | NOT NULL | Queue position |
| status | ENUM | NOT NULL | WAITING, PROMOTED, etc. |
| joined_at | DATETIME | NOT NULL | When joined waitlist |
| promoted_at | DATETIME | NULL | When promoted |
| expired_at | DATETIME | NULL | When expired |
| created_at | DATETIME | NOT NULL | Record creation |

### Stamp & Certificate Tables

#### `stamp_rules`
| Column | Type | Constraints | Description |
|--------|------|-------------|-------------|
| id | INTEGER | PK, AUTO | Rule ID |
| activity_id | INTEGER | FK → activities | Activity |
| name | VARCHAR(100) | NOT NULL | Rule name |
| type | ENUM | NOT NULL | Rule type |
| description | TEXT | NULL | Rule description |
| from_session | INTEGER | NULL | Range start |
| to_session | INTEGER | NULL | Range end |
| required_sessions | INTEGER | NULL | Sessions needed |
| is_active | BOOLEAN | DEFAULT TRUE | Rule active |
| created_at | DATETIME | NOT NULL | Creation time |

**Stamp Rule Types**:
- `SESSION_RANGE`: Attend X sessions within range [from, to]
- `ALL_SESSIONS`: Attend all sessions
- `PER_SESSION`: One stamp per session attended
- `MANUAL`: President manually awards

#### `stamps`
| Column | Type | Constraints | Description |
|--------|------|-------------|-------------|
| id | INTEGER | PK, AUTO | Stamp ID |
| student_id | INTEGER | FK → students | Student |
| activity_id | INTEGER | FK → activities | Activity |
| stamp_rule_id | INTEGER | FK → stamp_rules | Which rule |
| issued_at | DATETIME | NOT NULL | Issue time |
| issued_by | VARCHAR(36) | FK → users | NULL = auto |
| notes | TEXT | NULL | Optional notes |
| created_at | DATETIME | NOT NULL | Record creation |

#### `certificates`
| Column | Type | Constraints | Description |
|--------|------|-------------|-------------|
| id | INTEGER | PK, AUTO | Certificate ID |
| student_id | INTEGER | FK → students | Student |
| activity_id | INTEGER | FK → activities | Activity |
| type | ENUM | NOT NULL | PARTICIPATION, WINNER, etc. |
| certificate_code | VARCHAR(50) | UNIQUE | Verification code |
| details | TEXT | NULL | Additional details |
| issued_at | DATETIME | NOT NULL | Issue time |
| issued_by | VARCHAR(36) | FK → users | Issuer |
| created_at | DATETIME | NOT NULL | Record creation |

---

## Key Relationships

### User → Student (1:1)
Every STUDENT user has exactly one Student record with academic info.

### Student → OrganizationRole (1:N)
A student can have roles in multiple organizations.

### Organization → Activity (1:N)
Organizations own activities. Activities cannot exist without an org.

### Activity → ActivitySession (1:N)
Multi-day activities have multiple sessions (one per day).

### ActivitySession → AttendanceWindow (1:N)
Each session can have multiple attendance windows (anti-cheating).

### AttendanceWindow → AttendanceCheck (1:N)
Each window has one check per student who scanned.

### Activity → ActivityRegistration (1:N)
Students register for activities; one registration per student per activity.

---

## Indexes

| Table | Index | Columns | Purpose |
|-------|-------|---------|---------|
| users | idx_users_email | email (unique) | Login lookup |
| activities | idx_activities_status_start | status, start_date | List queries |
| attendance_windows | idx_windows_token | qr_token (unique) | QR validation |
| activity_registrations | idx_reg_activity_student | activity_id, student_id | Registration check |

---

## Enums

### UserType
- `ADMIN` - University administrator
- `STUDENT` - Student user

### ActivityStatus
- `DRAFT` - Being configured
- `PUBLISHED` - Open for registration
- `CANCELLED` - Cancelled
- `COMPLETED` - Finished

### ActivityType
- `GENERAL` - Standard activity
- `COMPETITION` - Competitive event

### RegistrationStatus
- `REGISTERED` - Confirmed registration
- `WITHDRAWN` - Student withdrew
- `CANCELLED` - Admin/president cancelled

### WaitlistStatus
- `WAITING` - In queue
- `PROMOTED` - Got a spot
- `EXPIRED` - Registration period ended
- `CANCELLED` - Removed from waitlist

### OrganizationRoleType
- `PRESIDENT` - Organization leader
- `MEMBER` - Regular member

### StampRuleType
- `SESSION_RANGE` - Attend X of Y sessions
- `ALL_SESSIONS` - Attend all
- `PER_SESSION` - Stamp per attendance
- `MANUAL` - President issues manually

---

## Migrations

Migrations are managed with Alembic. Migration files are in `alembic/versions/`.

```bash
# Create new migration
alembic revision --autogenerate -m "description"

# Apply migrations
alembic upgrade head

# Rollback one step
alembic downgrade -1
```

---

## Related Documentation

- [System Overview](./overview.md)
- [API Design Principles](./api-design.md)
