# Database Design

## Summary

CAMS currently uses **18 relational tables** defined in `app/models/`.

This document reflects the current SQLModel schema and enum contracts in:
- `app/models/*.py`
- `app/models/enums.py`

> Decision context: see [ADR-0009: Dual-Model RBAC](../decisions/0009-dual-model-rbac-architecture.md) and [ADR-0011: Hybrid Registration Architecture](../decisions/0011-hybrid-activity-registration-architecture.md).

---

## Table Inventory

| Domain | Tables |
|---|---|
| Identity & Access | `users`, `students`, `organizations`, `organization_roles` |
| Activities | `activities`, `activity_sessions` |
| Attendance | `attendance_windows`, `attendance_checks`, `session_volunteers`, `volunteer_scan_logs` |
| Registration | `registration_tracks`, `activity_registrations`, `registration_waitlist`, `teams`, `team_members` |
| Rewards | `stamp_rules`, `stamps`, `certificates` |

---

## Relationship Overview

```mermaid
erDiagram
    users ||--|| students : has_profile
    users ||--o{ organizations : creates
    users ||--o{ activities : creates

    students ||--o{ organization_roles : holds
    organizations ||--o{ organization_roles : contains

    organizations ||--o{ activities : owns
    activities ||--o{ activity_sessions : has

    activity_sessions ||--o{ attendance_windows : has
    attendance_windows ||--o{ attendance_checks : records

    activity_sessions ||--o{ session_volunteers : assigns
    students ||--o{ session_volunteers : volunteers
    session_volunteers ||--o{ volunteer_scan_logs : produces
    attendance_checks ||--o| volunteer_scan_logs : links

    activities ||--o{ registration_tracks : defines
    registration_tracks ||--o{ activity_registrations : receives
    registration_tracks ||--o{ registration_waitlist : queues
    registration_tracks ||--o{ teams : configures

    activities ||--o{ activity_registrations : receives
    students ||--o{ activity_registrations : registers
    activities ||--o{ registration_waitlist : queues
    students ||--o{ registration_waitlist : joins

    activities ||--o{ teams : has
    students ||--o{ teams : leads
    teams ||--o{ team_members : contains
    students ||--o{ team_members : joins

    activities ||--o{ stamp_rules : defines
    stamp_rules ||--o{ stamps : issues
    students ||--o{ stamps : earns

    activities ||--o{ certificates : issues
    students ||--o{ certificates : receives
```

---

## Table Schemas

### 1) `users`

| Column | Type | Notes |
|---|---|---|
| `id` | string | PK (UUID string) |
| `email` | varchar(255) | unique, indexed |
| `password_hash` | varchar(255) | required |
| `name` | varchar(100) | required |
| `user_type` | enum `UserType` | `ADMIN`, `STUDENT` |
| `created_at` | timestamptz | default now |
| `last_login` | timestamptz | nullable |
| `is_active` | bool | default `true` |
| `email_verified` | bool | default `false` |

Indexes:
- `idx_users_email` (unique)

### 2) `students`

| Column | Type | Notes |
|---|---|---|
| `id` | int | PK |
| `user_id` | string | FK -> `users.id`, unique, indexed, cascade delete |
| `student_id` | varchar(50) | unique, indexed |
| `department` | enum `Department` | `CST`, `IET`, `AI`, `EIE`, `OTHERS` |
| `year` | int | required |
| `phone` | varchar(20) | nullable |
| `created_at` | timestamptz | default now |

Indexes:
- `idx_students_user_id` (unique)
- `idx_students_student_id` (unique)

### 3) `organizations`

| Column | Type | Notes |
|---|---|---|
| `id` | int | PK |
| `name` | varchar(64) | unique, indexed |
| `description` | text | nullable |
| `logo_url` | varchar(500) | default provided |
| `created_by` | string | FK -> `users.id`, nullable, `SET NULL` on delete |
| `created_at` | timestamptz | default now |
| `is_active` | bool | default `true` |

Indexes:
- `idx_organizations_name` (unique)

### 4) `organization_roles`

| Column | Type | Notes |
|---|---|---|
| `id` | int | PK |
| `student_id` | int | FK -> `students.id`, indexed, cascade delete |
| `org_id` | int | FK -> `organizations.id`, indexed |
| `assigned_by` | string | FK -> `users.id`, nullable, `SET NULL` on delete |
| `role` | enum `OrgRole` | `PRESIDENT`, `VICE_PRESIDENT`, `MEMBER` |
| `assigned_at` | timestamptz | default now |
| `is_active` | bool | default `true` |
| `deactivated_at` | timestamptz | nullable |

Indexes:
- `idx_org_roles_student_org_active`
- `idx_org_roles_org_role_active`

Note:
- Single-president behavior is currently enforced in service/business logic, not via a DB partial unique index.

### 5) `activities`

| Column | Type | Notes |
|---|---|---|
| `id` | int | PK |
| `org_id` | int | FK -> `organizations.id`, indexed, `RESTRICT` on delete |
| `created_by` | string | FK -> `users.id`, indexed, `RESTRICT` on delete |
| `title` | varchar(255) | required |
| `description` | text | nullable |
| `category` | varchar(100) | free-text category (not enum constrained at DB layer) |
| `type` | enum `ActivityType` | `GENERAL`, `COMPETITION`, `WORKSHOP`, `SEMINAR`, `VOLUNTEER` |
| `max_participants` | int | nullable |
| `has_waitlist` | bool | default `false` |
| `waitlist_max` | int | nullable |
| `registration_open` | timestamptz | nullable |
| `registration_close` | timestamptz | nullable |
| `start_date` | timestamptz | nullable, indexed |
| `end_date` | timestamptz | nullable |
| `status` | enum `ActivityStatus` | indexed |
| `created_at` | timestamptz | default now |
| `updated_at` | timestamptz | default now |
| `published_at` | timestamptz | nullable |
| `priority_departments` | json | default `[]` |
| `member_invite_token` | varchar(64) | nullable |
| `member_invite_created_at` | timestamptz | nullable |

Indexes:
- `idx_activities_status_start`

### 6) `activity_sessions`

| Column | Type | Notes |
|---|---|---|
| `id` | int | PK |
| `activity_id` | int | FK -> `activities.id`, indexed, cascade delete |
| `session_number` | int | required, `>= 1` |
| `session_date` | date | indexed |
| `location` | varchar(500) | nullable |
| `start_time` | timestamptz | required |
| `end_time` | timestamptz | required |
| `status` | enum `SessionStatus` | default `SCHEDULED` |
| `created_at` | timestamptz | default now |

### 7) `attendance_windows`

| Column | Type | Notes |
|---|---|---|
| `id` | int | PK |
| `session_id` | int | FK -> `activity_sessions.id`, indexed, cascade delete |
| `window_number` | int | required, `>= 1` |
| `qr_token` | varchar(255) | unique, indexed |
| `opens_at` | timestamptz | required |
| `closes_at` | timestamptz | required |
| `is_active` | bool | default `true` |
| `attendance_mode` | enum `AttendanceMode` | `STATIC_QR`, `VOLUNTEER` |
| `created_at` | timestamptz | default now |

Indexes:
- `idx_windows_session_number`
- `idx_windows_qr_token` (unique)

### 8) `attendance_checks`

| Column | Type | Notes |
|---|---|---|
| `id` | int | PK |
| `window_id` | int | FK -> `attendance_windows.id`, indexed, cascade delete |
| `student_id` | int | FK -> `students.id`, indexed |
| `scanned_at` | timestamptz | default now |
| `device_info` | varchar(500) | nullable |
| `is_valid` | bool | default `true` |
| `verified_by_student_id` | int | FK -> `students.id`, nullable, indexed, `SET NULL` |
| `verification_mode` | enum `VerificationMode` | `SELF_SCAN`, `VOLUNTEER_VERIFIED` |

Indexes:
- `idx_attendance_checks_unique_window_student` (unique)
- `idx_attendance_checks_student_scanned`
- `idx_attendance_checks_window_scanned`

### 9) `session_volunteers`

| Column | Type | Notes |
|---|---|---|
| `id` | int | PK |
| `session_id` | int | FK -> `activity_sessions.id`, indexed, cascade delete |
| `student_id` | int | FK -> `students.id`, indexed, cascade delete |
| `assigned_by_user_id` | string | FK -> `users.id`, nullable, `SET NULL` |
| `secret_key` | varchar(64) | nullable |
| `shift_started_at` | timestamptz | nullable |
| `shift_device_info` | varchar(500) | nullable |
| `is_active` | bool | default `true` |
| `created_at` | timestamptz | default now |
| `updated_at` | timestamptz | default now, auto-updated |

Indexes:
- `idx_session_volunteers_unique` (unique on `session_id, student_id`)
- `idx_session_volunteers_session`
- `idx_session_volunteers_student`
- `idx_session_volunteers_active`

### 10) `volunteer_scan_logs`

| Column | Type | Notes |
|---|---|---|
| `id` | int | PK |
| `session_volunteer_id` | int | FK -> `session_volunteers.id`, indexed, cascade delete |
| `attendance_check_id` | int | FK -> `attendance_checks.id`, indexed, cascade delete |
| `window_id` | int | FK -> `attendance_windows.id`, indexed, cascade delete |
| `scanned_student_id` | int | FK -> `students.id`, indexed, cascade delete |
| `scanned_at` | timestamptz | default now |
| `token_interval` | int | nullable |

Indexes:
- `idx_volunteer_scan_logs_attendance_check` (unique)
- `idx_volunteer_scan_logs_volunteer`
- `idx_volunteer_scan_logs_window`
- `idx_volunteer_scan_logs_scanned_at`

### 11) `registration_tracks`

| Column | Type | Notes |
|---|---|---|
| `id` | int | PK |
| `activity_id` | int | FK -> `activities.id`, indexed, cascade delete |
| `name` | varchar(100) | required |
| `description` | varchar(1000) | nullable |
| `display_order` | int | default `1` |
| `is_active` | bool | default `true` |
| `requires_approval` | bool | default `false` |
| `max_participants` | int | nullable |
| `has_waitlist` | bool | default `false` |
| `waitlist_max` | int | nullable |
| `questionnaire_schema` | jsonb | default `{}` |
| `team_mode_enabled` | bool | default `false` |
| `team_size_min` | int | nullable |
| `team_size_max` | int | nullable |
| `team_questions_schema` | jsonb | default `{}` |
| `member_questions_schema` | jsonb | default `{}` |
| `created_at` | timestamptz | default now |
| `updated_at` | timestamptz | default now |

Constraints/Indexes:
- `uq_registration_tracks_activity_name` (unique on `activity_id, name`)
- `idx_registration_tracks_activity_order`
- `idx_registration_tracks_activity_active`

### 12) `activity_registrations`

| Column | Type | Notes |
|---|---|---|
| `id` | int | PK |
| `student_id` | int | FK -> `students.id`, indexed, cascade delete |
| `activity_id` | int | FK -> `activities.id`, indexed, restrict delete |
| `track_id` | int | FK -> `registration_tracks.id`, indexed, restrict delete |
| `status` | enum `RegistrationStatus` | default `REGISTERED`, indexed |
| `registered_at` | timestamptz | default now |
| `withdrawn_at` | timestamptz | nullable |
| `cancelled_at` | timestamptz | nullable |
| `cancelled_by` | string | FK -> `users.id`, nullable, `SET NULL` |
| `cancellation_reason` | varchar(500) | nullable |
| `questionnaire_answers` | jsonb | nullable |
| `questionnaire_submitted_at` | timestamptz | nullable |
| `questionnaire_updated_at` | timestamptz | nullable |
| `reviewed_by` | string | FK -> `users.id`, nullable, `SET NULL` |
| `reviewed_at` | timestamptz | nullable |
| `review_note` | varchar(1000) | nullable |
| `is_priority` | bool | default `false` |
| `used_member_invite` | bool | default `false` |

Constraints/Indexes:
- `uq_activity_student` (unique on `activity_id, student_id`)
- `idx_registrations_activity_student_status`
- `idx_registrations_student_status`
- `idx_registrations_activity_status`
- `idx_registrations_activity_track_status`
- `idx_registrations_pending_track`

### 13) `registration_waitlist`

| Column | Type | Notes |
|---|---|---|
| `id` | int | PK |
| `activity_id` | int | FK -> `activities.id`, indexed |
| `track_id` | int | FK -> `registration_tracks.id`, indexed, restrict delete |
| `student_id` | int | FK -> `students.id`, indexed, cascade delete |
| `joined_at` | timestamptz | default now |
| `promoted_at` | timestamptz | nullable |
| `status` | enum `WaitlistStatus` | default `WAITING` |

Constraints/Indexes:
- `idx_waitlist_activity_student` (unique on `activity_id, student_id`)
- `idx_waitlist_activity_joined`
- `idx_waitlist_activity_track_joined`

### 14) `teams`

| Column | Type | Notes |
|---|---|---|
| `id` | int | PK |
| `activity_id` | int | FK -> `activities.id`, indexed, restrict delete |
| `track_id` | int | FK -> `registration_tracks.id`, indexed, restrict delete |
| `leader_student_id` | int | FK -> `students.id`, indexed, cascade delete |
| `team_name` | varchar(120) | required |
| `join_token` | varchar(64) | unique |
| `status` | varchar(40) | enum values from `TeamStatus`, indexed |
| `team_answers` | jsonb | nullable |
| `team_answers_submitted_at` | timestamptz | nullable |
| `submitted_at` | timestamptz | nullable |
| `reviewed_by` | string | FK -> `users.id`, nullable, `SET NULL` |
| `reviewed_at` | timestamptz | nullable |
| `review_note` | varchar(1000) | nullable |
| `created_at` | timestamptz | default now |
| `updated_at` | timestamptz | default now |

Constraints/Indexes:
- `uq_teams_join_token` (unique)
- `idx_teams_activity_track_status`
- `idx_teams_leader_status`

### 15) `team_members`

| Column | Type | Notes |
|---|---|---|
| `id` | int | PK |
| `team_id` | int | FK -> `teams.id`, indexed, cascade delete |
| `student_id` | int | FK -> `students.id`, indexed, cascade delete |
| `status` | varchar(40) | enum values from `TeamMemberStatus`, indexed |
| `answers` | jsonb | nullable |
| `answers_submitted_at` | timestamptz | nullable |
| `joined_at` | timestamptz | default now |
| `updated_at` | timestamptz | default now |

Constraints/Indexes:
- `uq_team_members_team_student` (unique on `team_id, student_id`)
- `idx_team_members_team_status`
- `idx_team_members_student_status`

### 16) `stamp_rules`

| Column | Type | Notes |
|---|---|---|
| `id` | int | PK |
| `activity_id` | int | FK -> `activities.id`, indexed, cascade delete |
| `rule_type` | enum `StampRuleType` | `SESSION_RANGE`, `ALL_SESSIONS`, `PER_SESSION`, `MANUAL` |
| `name` | varchar(255) | required |
| `description` | text | nullable |
| `required_sessions` | int | nullable |
| `from_session_number` | int | nullable |
| `to_session_number` | int | nullable |
| `dependent_on_rule_id` | int | self FK -> `stamp_rules.id`, nullable |
| `display_order` | int | default `1` |
| `created_at` | timestamptz | default now |

Indexes:
- `idx_stamp_rules_activity_order`

### 17) `stamps`

| Column | Type | Notes |
|---|---|---|
| `id` | int | PK |
| `student_id` | int | FK -> `students.id`, indexed |
| `activity_id` | int | FK -> `activities.id`, indexed |
| `stamp_rule_id` | int | FK -> `stamp_rules.id`, indexed |
| `earned_on` | timestamptz | default now |
| `issue_type` | enum `StampIssueType` | `AUTO`, `MANUAL` |
| `issued_by` | string | FK -> `users.id`, nullable, `SET NULL` |
| `is_revoked` | bool | default `false` |
| `revoked_at` | timestamptz | nullable |
| `revoked_by` | string | FK -> `users.id`, nullable, `SET NULL` |
| `revocation_reason` | varchar(500) | nullable |

Indexes:
- `idx_stamps_student_activity`
- `idx_stamps_stamp_rule`

### 18) `certificates`

| Column | Type | Notes |
|---|---|---|
| `id` | int | PK |
| `activity_id` | int | FK -> `activities.id`, indexed |
| `student_id` | int | FK -> `students.id`, indexed |
| `issued_by` | string | FK -> `users.id`, nullable, `SET NULL` |
| `type` | enum `CertificateType` | `PARTICIPATION`, `COMPLETION`, `WINNER`, `SPECIAL` |
| `verification_code` | varchar(50) | unique, indexed |
| `pdf_url` | varchar(500) | nullable |
| `issued_on` | timestamptz | default now |
| `is_revoked` | bool | default `false` |
| `revoked_at` | timestamptz | nullable |
| `revoked_by` | string | FK -> `users.id`, nullable, `SET NULL` |

Indexes:
- `idx_certificates_student_activity`
- `idx_certificates_verification_code` (unique)

---

## Enum Contracts (Current)

### DB-backed enums

#### `UserType`
- `ADMIN`
- `STUDENT`

#### `OrgRole`
- `PRESIDENT`
- `VICE_PRESIDENT`
- `MEMBER`

#### `ActivityStatus`
- `DRAFT`
- `PUBLISHED`
- `ACTIVE`
- `COMPLETED`
- `ARCHIVED`
- `CANCELLED`

#### `SessionStatus`
- `SCHEDULED`
- `ACTIVE`
- `COMPLETED`
- `CANCELLED`

#### `ActivityType`
- `GENERAL`
- `COMPETITION`
- `WORKSHOP`
- `SEMINAR`
- `VOLUNTEER`

#### `RegistrationStatus`
- `PENDING_APPROVAL`
- `REGISTERED`
- `REJECTED`
- `WITHDRAWN`
- `CANCELLED`

#### `WaitlistStatus`
- `WAITING`
- `PROMOTED`
- `EXPIRED`
- `CANCELLED`

#### `TeamStatus`
- `FORMING`
- `PENDING_APPROVAL`
- `WAITLISTED`
- `APPROVED`
- `REJECTED`
- `CANCELLED`

#### `TeamMemberStatus`
- `COMPLETED`
- `LEFT`

#### `StampRuleType`
- `SESSION_RANGE`
- `ALL_SESSIONS`
- `PER_SESSION`
- `MANUAL`

#### `StampIssueType`
- `AUTO`
- `MANUAL`

#### `CertificateType`
- `PARTICIPATION`
- `COMPLETION`
- `WINNER`
- `SPECIAL`

#### `AttendanceMode`
- `STATIC_QR`
- `VOLUNTEER`

#### `VerificationMode`
- `SELF_SCAN`
- `VOLUNTEER_VERIFIED`

#### `Department`
- `CST`
- `IET`
- `AI`
- `EIE`
- `OTHERS`

### Application-state enums (not persisted as DB columns)

These are still part of model-level contracts used by services/schemas:
- `UserRegistrationState`
- `ActivityRegistrationState`

### Note on `ActivityCategory`

`ActivityCategory` exists in `app/models/enums.py`, but `activities.category` is currently stored as free-text `varchar(100)` in the model.

---

## Migrations

Alembic migration files live in `alembic/versions/`.

```bash
# Create migration
alembic revision --autogenerate -m "description"

# Apply all migrations
alembic upgrade head

# Roll back one migration
alembic downgrade -1
```

---

## Related Docs

- [System Overview](./overview.md)
- [Attendance Architecture](./attendance.md)
- [Activity Registration Architecture](./activity-registration.md)
- [API Design Principles](./api-design.md)
