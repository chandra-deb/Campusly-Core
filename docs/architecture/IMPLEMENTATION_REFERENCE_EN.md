# CAMS Backend Implementation Reference (English)

## Document Metadata

- Scope: Current implementation in this repository
- Analysis date: 2026-03-31
- Method: Static code extraction from models, endpoints, services, routing, and migrations
- Constraint: This document only states behavior that is present in code

## 1. System Identification and Runtime Context

Campus Activity Management System is implemented as an async FastAPI backend application with Redis-assisted high-concurrency registration, PostgreSQL-oriented schema design, and scheduled background jobs.

Primary runtime entry and wiring:

- Application and lifespan manager: [../../app/main.py](../../app/main.py#L46)
- API mount with global prefix /api: [../../app/main.py](../../app/main.py#L123)
- Router aggregation: [../../app/api/routes.py](../../app/api/routes.py#L14)
- Scheduler bootstrap and reschedule hook: [../../app/main.py](../../app/main.py#L67)

## 2. Architecture Style (Extracted)

### 2.1 Layered modular monolith

The codebase follows a layered architecture:

- HTTP and dependency boundary in [../../app/api](../../app/api)
- Business logic in [../../app/services](../../app/services)
- Persistence model in [../../app/models](../../app/models)
- API contracts in [../../app/schemas](../../app/schemas)
- Infrastructure in [../../app/core](../../app/core)

### 2.2 Exception translation boundary

Business exceptions are defined once and translated centrally:

- Exception classes: [../../app/exceptions.py](../../app/exceptions.py#L13)
- Exception handlers: [../../app/api/exception_handlers.py](../../app/api/exception_handlers.py#L68)
- Handler registration: [../../app/main.py](../../app/main.py#L102)

### 2.3 Dependency-injection authorization model

Role and ownership checks are primarily dependency-driven:

- Authentication and user role dependencies: [../../app/api/dependencies/auth.py](../../app/api/dependencies/auth.py)
- Activity ownership verifier: [../../app/api/dependencies/activities.py](../../app/api/dependencies/activities.py#L18)
- Attendance ownership verifier: [../../app/api/dependencies/attendance.py](../../app/api/dependencies/attendance.py#L19)

### 2.4 Event-driven high-concurrency registration path

The registration path combines atomic Redis decisioning and asynchronous persistence:

- Redis Lua atomic script: [../../app/core/lua_scripts.py](../../app/core/lua_scripts.py#L8)
- Atomic registration service path: [../../app/services/registration_service.py](../../app/services/registration_service.py#L345)
- Background stream consumer: [../../app/workers/registration_worker.py](../../app/workers/registration_worker.py#L98)
- Stream-to-DB persistence call: [../../app/workers/registration_worker.py](../../app/workers/registration_worker.py#L159)

### 2.5 Scheduled workflow orchestration

Time-based operations are handled with APScheduler:

- Scheduler object: [../../app/core/scheduler.py](../../app/core/scheduler.py#L23)
- Waitlist expiration scheduling: [../../app/services/scheduler_service.py](../../app/services/scheduler_service.py#L50)
- Priority finalization scheduling: [../../app/services/scheduler_service.py](../../app/services/scheduler_service.py#L187)

## 3. Module Inventory

### 3.1 Top-level backend modules

- API package: [../../app/api](../../app/api)
- Services package: [../../app/services](../../app/services)
- Models package: [../../app/models](../../app/models)
- Schemas package: [../../app/schemas](../../app/schemas)
- Core package: [../../app/core](../../app/core)
- Worker package: [../../app/workers](../../app/workers)

### 3.2 Quantitative structure snapshot

- Model Python files under app/models: 19 (including enums and package init)
- Service Python files under app/services: 14
- Schema Python files under app/schemas: 11
- Endpoint Python files under app/api/endpoints: 8 (7 active endpoint modules plus package init)

### 3.3 Endpoint module wiring

Mounted routers:

- Auth router: [../../app/api/routes.py](../../app/api/routes.py#L14)
- Admin router: [../../app/api/routes.py](../../app/api/routes.py#L15)
- Activities router: [../../app/api/routes.py](../../app/api/routes.py#L16)
- Team registration router: [../../app/api/routes.py](../../app/api/routes.py#L17)
- Attendance router: [../../app/api/routes.py](../../app/api/routes.py#L18)
- Volunteer routers: [../../app/api/routes.py](../../app/api/routes.py#L19)
- Student self router: [../../app/api/routes.py](../../app/api/routes.py#L22)

## 4. API Endpoint Catalog (Verified, 76 endpoints)

Catalog source: direct decorator extraction from [../../app/api/endpoints](../../app/api/endpoints) and mounted prefixes from [../../app/api/routes.py](../../app/api/routes.py#L14).

### 4.1 Activities domain (27)

- DELETE /api/activities/{activity_id}/member-invite
- DELETE /api/activities/{activity_id}/sessions/{session_id}
- GET /api/activities
- GET /api/activities/{activity_id}
- GET /api/activities/{activity_id}/for-student
- GET /api/activities/{activity_id}/member-invite
- GET /api/activities/{activity_id}/participants
- GET /api/activities/{activity_id}/progress
- GET /api/activities/{activity_id}/registrations
- GET /api/activities/{activity_id}/registrations/pending
- GET /api/activities/{activity_id}/stamp-eligibility
- GET /api/activities/{activity_id}/tracks
- PATCH /api/activities/{activity_id}/publish
- PATCH /api/activities/{activity_id}/registrations/me/pending-answers
- PATCH /api/activities/{activity_id}/sessions/{session_id}
- PATCH /api/activities/{activity_id}/tracks/{track_id}
- POST /api/activities
- POST /api/activities/{activity_id}/member-invite
- POST /api/activities/{activity_id}/register
- POST /api/activities/{activity_id}/registrations/{registration_id}/approve
- POST /api/activities/{activity_id}/registrations/{registration_id}/reject
- POST /api/activities/{activity_id}/registrations/{student_id}/cancel
- POST /api/activities/{activity_id}/sessions
- POST /api/activities/{activity_id}/stamp-rules
- POST /api/activities/{activity_id}/tracks
- POST /api/activities/{activity_id}/waitlist/leave
- POST /api/activities/{activity_id}/withdraw

### 4.2 Admin domain (4)

- GET /api/admin/organizations
- GET /api/admin/organizations/{org_id}/president
- POST /api/admin/organizations
- POST /api/admin/organizations/{org_id}/president

### 4.3 Attendance domain (12)

- DELETE /api/attendance/windows/{window_id}
- GET /api/attendance/activities/{activity_id}/sessions/{session_id}/stats
- GET /api/attendance/activities/{activity_id}/windows/{window_id}/stats
- GET /api/attendance/check
- GET /api/attendance/sessions/{session_id}/windows
- GET /api/attendance/windows/{window_id}
- POST /api/attendance/mark
- POST /api/attendance/scan
- POST /api/attendance/sessions/{session_id}/windows
- POST /api/attendance/windows/{window_id}/activate
- POST /api/attendance/windows/{window_id}/deactivate
- POST /api/attendance/windows/{window_id}/extend

### 4.4 Auth domain (9)

- GET /api/auth/me
- POST /api/auth/forgot-password
- POST /api/auth/login
- POST /api/auth/refresh
- POST /api/auth/register
- POST /api/auth/register/admin
- POST /api/auth/resend-verification
- POST /api/auth/reset-password
- POST /api/auth/verify-email

### 4.5 Student self domain (3)

- GET /api/me/participation-history
- GET /api/me/registrations
- GET /api/me/volunteer-window

### 4.6 Team registration domain (10)

- GET /api/activities/{activity_id}/teams
- GET /api/activities/{activity_id}/teams/pending
- GET /api/activities/{activity_id}/teams/{team_id}/me
- PATCH /api/activities/{activity_id}/teams/{team_id}/leader-answers
- PATCH /api/activities/{activity_id}/teams/{team_id}/members/me/answers
- POST /api/activities/{activity_id}/teams
- POST /api/activities/{activity_id}/teams/join
- POST /api/activities/{activity_id}/teams/{team_id}/approve
- POST /api/activities/{activity_id}/teams/{team_id}/reject
- POST /api/activities/{activity_id}/teams/{team_id}/submit

### 4.7 Volunteer domain (11)

- DELETE /api/sessions/{session_id}/volunteers/{student_id}
- GET /api/activities/{activity_id}/volunteers/summary
- GET /api/sessions/{session_id}/volunteers
- GET /api/sessions/{session_id}/volunteer/scans
- GET /api/sessions/{session_id}/volunteers/stats
- GET /api/sessions/{session_id}/volunteer/start
- GET /api/sessions/{session_id}/volunteer/status
- GET /api/students/search
- POST /api/sessions/{session_id}/volunteer/end
- POST /api/sessions/{session_id}/volunteers
- POST /api/sessions/{session_id}/volunteer/time-check

### 4.8 Root endpoint (outside /api)

- GET /

Defined in [../../app/main.py](../../app/main.py#L126).

## 5. Database Schema Map (18 tables)

Table declarations source: [../../app/models](../../app/models), verified through __tablename__ definitions.

| Table | Domain role | Core relations | Notable constraints/indexes |
|---|---|---|---|
| users | Identity account root | 1:1 with students, creator refs | unique email index |
| students | Student profile | FK to users | unique user_id, unique student_id |
| organizations | Organization aggregate | FK created_by to users | unique name index |
| organization_roles | Org role assignment | FK student, FK org, FK assigned_by | role lookup indexes |
| activities | Activity aggregate | FK org_id, FK created_by | status and start_date composite index |
| activity_sessions | Activity temporal unit | FK activity_id | session date index |
| registration_tracks | Track policy unit | FK activity_id | unique (activity_id, name) |
| activity_registrations | Student registration record | FK student, FK activity, FK track | unique (activity_id, student_id), status indexes |
| registration_waitlist | Waitlist queue record | FK activity, FK student, FK track | unique (activity_id, student_id), queue indexes |
| attendance_windows | Session check window | FK session_id | unique qr_token |
| attendance_checks | Scan/check record | FK window, FK student | unique (window_id, student_id) |
| session_volunteers | Volunteer assignment | FK session, FK student | unique (session_id, student_id) |
| volunteer_scan_logs | Volunteer verification audit | FK session_volunteer, FK attendance_check | unique attendance_check reference index |
| stamp_rules | Stamp issuance rule | FK activity, self FK dependency | activity display-order index |
| stamps | Stamp issuance record | FK student, FK activity, FK stamp_rule | student-activity index |
| certificates | Certificate issuance record | FK student, FK activity | unique verification_code index |
| teams | Team-mode registration aggregate | FK activity, FK track, FK leader | unique join_token |
| team_members | Team participant membership | FK team, FK student | unique (team_id, student_id) |

### 5.1 Enum model coverage

Enum declarations are centralized in [../../app/models/enums.py](../../app/models/enums.py#L8), including:

- UserType, OrgRole
- ActivityStatus, SessionStatus, ActivityType, ActivityCategory
- RegistrationStatus, WaitlistStatus
- TeamStatus, TeamMemberStatus
- StampRuleType, StampIssueType, CertificateType
- UserRegistrationState, ActivityRegistrationState
- AttendanceMode, VerificationMode
- Department

## 6. Schema Evolution (Alembic)

Migration lineage and major additions:

- Base schema creation: [../../alembic/versions/c5e03ff420fe_make_activity_dates_optional_and_move_.py](../../alembic/versions/c5e03ff420fe_make_activity_dates_optional_and_move_.py)
- Registration tracks and JSONB questionnaire support: [../../alembic/versions/9f2f03c79d45_add_registration_tracks_and_jsonb_.py](../../alembic/versions/9f2f03c79d45_add_registration_tracks_and_jsonb_.py)
- Team mode support for tracks and team tables: [../../alembic/versions/3c9de4bdc8f1_add_team_registration_mode.py](../../alembic/versions/3c9de4bdc8f1_add_team_registration_mode.py)

## 7. Complexity Characteristics and Engineering Decisions

### 7.1 Observed complexity sources

- Multi-role permissions with ownership-scoped authorization dependencies
- Hybrid registration consistency model (atomic Redis plus async DB persistence)
- Track-specific approval and questionnaire workflows
- Team-mode registration with leader/member answer separation
- Multi-window attendance anti-cheating model
- Volunteer verification path with rotating token checks and scan audit logs

### 7.2 Explicit engineering decisions in code

- DB connection pool tuning: [../../app/core/database.py](../../app/core/database.py#L30)
- PostgreSQL advisory lock for startup schema race mitigation: [../../app/core/database.py](../../app/core/database.py#L64)
- Redis cache warm path for activity detail and registration read performance: [../../app/services/activity_service.py](../../app/services/activity_service.py#L766)
- Two-phase student detail endpoint path (Redis-first then DB authority): [../../app/api/endpoints/activities.py](../../app/api/endpoints/activities.py#L334)

## 8. Verified Ambiguities and Consistency Risks

The following items are implementation observations that may need explicit project decisions:

- init_db function documentation suggests table initialization, but implementation primarily imports model metadata and uses advisory locking; explicit create_all is not present.
  - Evidence: [../../app/core/database.py](../../app/core/database.py#L48)

- Dependency layer mixes HTTPException with custom exception style, creating two error signaling styles in the stack.
  - Evidence: [../../app/api/dependencies/auth.py](../../app/api/dependencies/auth.py#L125)

- Admin registration duplicate check currently queries User.name rather than User.email.
  - Evidence: [../../app/services/auth_service.py](../../app/services/auth_service.py#L56)

- Volunteer token module comment and constant are inconsistent (comment says 20-second rotation; constant is set to 5 seconds).
  - Evidence: [../../app/utils/volunteer_token.py](../../app/utils/volunteer_token.py#L8), [../../app/utils/volunteer_token.py](../../app/utils/volunteer_token.py#L23)

- endpoints package export list does not include volunteer, while router aggregation imports and mounts volunteer routers directly.
  - Evidence: [../../app/api/endpoints/__init__.py](../../app/api/endpoints/__init__.py#L5), [../../app/api/routes.py](../../app/api/routes.py#L5)

## 9. Potential Innovation Directions Grounded in Existing Implementation

These opportunities are direct extensions of current implemented capabilities:

- Real-time risk scoring on attendance behavior using attendance_checks and volunteer_scan_logs timelines
- Configurable registration strategy policies on top of existing priority finalization and track-level rules
- Adaptive capacity and waitlist controls using historical registration burst telemetry from Redis streams
- Team and track analytics for scholarship and organizational performance scoring

## 10. Evidence Index

Primary evidence files:

- [../../app/main.py](../../app/main.py)
- [../../app/api/routes.py](../../app/api/routes.py)
- [../../app/api/endpoints](../../app/api/endpoints)
- [../../app/api/dependencies](../../app/api/dependencies)
- [../../app/services](../../app/services)
- [../../app/models](../../app/models)
- [../../app/core](../../app/core)
- [../../app/workers/registration_worker.py](../../app/workers/registration_worker.py)
- [../../alembic/versions](../../alembic/versions)
