# System Overview

## Summary

CAMS (Campus Activity Management System) is a FastAPI-based backend system that digitizes university student activities, replacing paper-based processes with a modern REST API.

---

## Architecture Diagram

```
┌─────────────────────────────────────────────────────────────────┐
│                        Client Layer                              │
├─────────────────────────────────────────────────────────────────┤
│   Flutter App     │    Web Frontend    │    OpenAPI Docs        │
│   (Mobile)        │    (Future)        │    (/docs)             │
└────────┬──────────┴────────┬───────────┴────────┬───────────────┘
         │                   │                    │
         └───────────────────┼────────────────────┘
                             │ HTTP/REST
                             ▼
┌─────────────────────────────────────────────────────────────────┐
│                        API Layer (FastAPI)                       │
├─────────────────────────────────────────────────────────────────┤
│  /api/auth      │  /api/admin     │  /api/president             │
│  /api/activities│  /api/activities/*/teams │ /api/activities/*/volunteers │
│  /api/attendance│  /api/sessions/*/volunteers │ /api/students/search, /api/me │
└────────┬────────┴────────┬────────┴────────┬────────────────────┘
         │                 │                 │
         └─────────────────┼─────────────────┘
                           ▼
┌─────────────────────────────────────────────────────────────────┐
│                     Service Layer                                │
├─────────────────────────────────────────────────────────────────┤
│  auth_service   │  email_service  │  admin_service              │
│  activity_service │ attendance_service │ registration_service  │
│  team_registration_service │ volunteer_service │ scheduler_service │
└────────┬────────┴────────┬────────┴────────┬────────────────────┘
         │                 │                 │
         └─────────────────┼─────────────────┘
                           ▼
┌─────────────────────────────────────────────────────────────────┐
│                     Data Layer                                   │
├─────────────────────────────────────────────────────────────────┤
│  SQLModel (Async)  │  Alembic Migrations  │  SQLite/PostgreSQL  │
└─────────────────────────────────────────────────────────────────┘
```

---

## Tech Stack

| Component | Technology | Purpose |
|-----------|------------|---------|
| **Web Framework** | FastAPI | Async REST API with auto-generated docs |
| **ORM** | SQLModel (async) | Type-safe database models with Pydantic |
| **Database** | SQLite (dev) / PostgreSQL (prod) | Relational data storage |
| **Messaging** | Redis Streams | High-concurrency registration queue |
| **Ephemeral Auth State** | Redis | Verification codes and password reset codes |
| **Logic Engine** | Redis Lua | Atomic spot allocation |
| **Migrations** | Alembic | Database schema versioning |
| **Background Jobs** | APScheduler | Waitlist expiration scheduling |
| **Auth** | JWT + bcrypt | Token-based authentication and password hashing |
| **Email Delivery** | SendCloud / Resend | Transactional verification and reset emails |
| **API Docs** | OpenAPI/Swagger | Auto-generated at `/docs` |

---

## Project Structure

```
app/
├── api/                    # HTTP layer
│   ├── dependencies/       # FastAPI dependency injection
│   │   ├── activities.py   # Activity permission verification
│   │   ├── attendance.py   # Attendance permission verification
│   │   ├── auth.py         # Authentication dependencies
│   │   ├── core.py         # Core API dependencies
│   │   └── volunteer.py    # Volunteer assignment verification
│   ├── endpoints/          # Route handlers (thin)
│   │   ├── activities.py   # /api/activities routes
│   │   ├── admin.py        # /api/admin routes
│   │   ├── attendance.py   # /api/attendance routes
│   │   ├── auth.py         # /api/auth routes
│   │   ├── president.py    # /api/president routes
│   │   ├── student.py      # /api/me routes
│   │   ├── team_registration.py # /api/activities/{id}/teams routes
│   │   └── volunteer.py    # Volunteer routes
│   └── exception_handlers.py
│
├── core/                   # Framework configuration
│   ├── config.py           # Environment settings
│   ├── database.py         # Async database setup
│   ├── scheduler.py        # APScheduler setup
│   └── security.py         # JWT, password hashing, verification
│
├── models/                 # SQLModel table definitions
│   ├── activity.py
│   ├── activity_registration.py
│   ├── activity_session.py
│   ├── attendance_check.py
│   ├── attendance_window.py
│   ├── certificate.py
│   ├── enums.py
│   ├── organization.py
│   ├── organization_role.py
│   ├── registration_track.py
│   ├── registration_waitlist.py
│   ├── session_volunteer.py
│   ├── stamp.py
│   ├── stamp_rule.py
│   ├── student.py
│   ├── team.py
│   ├── user.py
│   └── volunteer_scan_log.py
│
├── schemas/                # Pydantic request/response schemas
│   ├── activity.py
│   ├── attendance.py
│   ├── auth.py
│   ├── member_invite.py
│   ├── organization.py
│   ├── registration.py
│   ├── student.py
│   ├── team_registration.py
│   ├── user.py
│   └── volunteer.py
│
├── services/               # Business logic (bulk of code)
│   ├── activity_service.py
│   ├── admin_service.py
│   ├── attendance_service.py
│   ├── auth_service.py
│   ├── department_service.py
│   ├── email_service.py
│   ├── member_invite_service.py
│   ├── organization_service.py
│   ├── registration_service.py
│   ├── scheduler_service.py
│   ├── student_service.py
│   ├── team_registration_service.py
│   ├── user_service.py
│   └── volunteer_service.py
│
├── exceptions.py           # Custom exception classes
└── main.py                 # Application factory
```

---

## Design Principles

### 1. Thin Endpoints, Thick Services

Endpoints handle HTTP concerns only. Business logic lives in services.

```python
# ✅ Correct - Endpoint is thin
@router.post("/activities")
async def create_activity(request, session, verifier):
    await verifier.verify_create_permission(request.org_id)
    return await ActivityService.create_activity(session, request)

# ❌ Wrong - Business logic in endpoint
@router.post("/activities")
async def create_activity(request, session):
    if user.type != "ADMIN" and not await is_president(user, request.org_id):
        raise HTTPException(403, "Not authorized")
    # ... more logic
```

### 2. Custom Exceptions Over HTTPException

Services raise custom exceptions. Exception handlers convert to HTTP responses.

```python
# In service
raise NotFoundError("Activity not found")

# Handler converts to HTTP 404 automatically
```

### 3. Dependency Injection for Auth & Ownership

Permissions are verified via FastAPI dependencies, not in service code.

```python
@router.post("/organizations/{org_id}/activities")
async def create_activity(
    org: Annotated[Organization, Depends(get_org_for_admin)],  # Auth + ownership check
    session: Annotated[AsyncSession, Depends(get_session)]
):
    # org is guaranteed valid and user has permission
    ...
```

### 4. Pydantic Schemas for API Contracts

- `*Request` - Incoming data validation
- `*Response` - Outgoing data serialization
- `*Create` - Creation-specific request bodies

### 5. Auth Side Effects Use Dedicated Infrastructure

Authentication keeps long-lived identity state in PostgreSQL and short-lived verification state in Redis.

- PostgreSQL stores `User`, password hashes, and `email_verified`
- Redis stores short-lived email verification and password reset codes with TTL
- `email_service` abstracts provider-specific delivery so auth flows do not depend on one vendor

---

## User Roles

| Role | Description | Key Capabilities |
|------|-------------|------------------|
| **ADMIN** | University administrator | Create organizations, assign presidents, view analytics |
| **STUDENT** | Regular student | View activities, register, scan QR, earn stamps |
| **PRESIDENT** | Student with org leadership | Create activities, manage attendance, issue stamps |

### Role Hierarchy

```
ADMIN (university-wide)
   └── Can manage all organizations
   └── Can create organizations
   └── Can assign presidents

PRESIDENT (organization-scoped)
   └── Is also a STUDENT (has Student record)
   └── Can only manage activities for their organization
   └── Has OrganizationRole linking them to org

STUDENT (activity-scoped)
   └── Can view published activities
   └── Can register for activities
   └── Can scan QR codes for registered activities
```

---

## Key Flows

### Activity Lifecycle

```
DRAFT → PUBLISHED → (sessions happen) → COMPLETED
```

1. President creates activity in DRAFT
2. President adds sessions (days)
3. President adds stamp rules
4. President publishes activity
5. Students register and attend
6. System awards stamps based on rules

### Registration Flow

```
Student registers → REGISTERED (or WAITLISTED if full)
                        ↓
                 Student attends sessions
                        ↓
                 System tracks attendance
                        ↓
                 System evaluates stamp rules
                        ↓
                 Stamp awarded if rules met
```

### Attendance Flow

```
President creates AttendanceWindow with QR token
                        ↓
Students scan QR during open window
                        ↓
System validates: registered? window open? not duplicate?
                        ↓
AttendanceCheck record created
```

---

## Related Documentation

- [Database Design](./database.md) - ERD and schema details
- [API Design Principles](./api-design.md) - REST conventions
- [Attendance Architecture](./attendance.md) - Attendance data model
