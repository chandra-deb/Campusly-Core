# 🔐 Authentication & Role-Based Access Control (RBAC) - Design Document

> **Status:** Design Locked ✅  
> **Date:** April 2, 2026  
> **Author:** CAMS Backend Team  
> **Priority:** Core Infrastructure (MVP)

---

## 📋 Executive Summary

The Authentication and Authorization system for CAMS provides a secure, stateless foundation for identity verification and access control. It combines JSON Web Tokens (JWT) for horizontal scaling, Bcrypt for credential safety, and Redis for ephemeral state management (verification codes). 

The system relies on a multi-tiered Role-Based Access Control (RBAC) mechanism enforced entirely via FastAPI Dependency Injection, strictly isolating University Admins from Students, while allowing Students to hold elevated privileges (President) within the contextual boundary of specific Organizations.

**Key Design Points:**
- **Stateless JWTs**: Access (15m) and Refresh (7d) tokens.
- **Fast-Lane Auth**: `student_id` is baked into the JWT, bypassing database lookups on high-throughput endpoints.
- **Strict Dependency Injection**: Route functions never handle auth logic; policies like `require_president` are middleware.
- **Ephemeral State**: Registration codes and password resets live in Redis with strict TTLs, keeping the Postgres DB clean.
- **Defense in Depth**: Password reset codes are bound to a "hash fragment" of the current password to handle race conditions.

---

## 🎯 Use Cases

| Scenario | Why this approach? |
|----------|---------------------|
| **High Traffic API Calls** | Thousands of students scanning QRs simultaneously require zero-DB-hit identity extraction (via JWT claims). |
| **Spam Registration Prevention** | University domains must be verified. Unverified accounts are aggressively deleted so students can re-register if codes expire. |
| **Granular Organization Control** | A user is just a `STUDENT` globally, but a `PRESIDENT` locally. RBAC must support contextual ownership. |
| **System Admin Isolation** | True Admins (University Staff) operate on a completely different interface and dependency (`require_admin`). |
| **Session Continuation** | Silent token refresh mechanism prevents students from being logged out mid-activity. |

---

## ✅ Locked Design Decisions

| Decision | Choice | Rationale |
|----------|--------|-----------|
| Architecture | `JWT (Access + Refresh)` | Eliminates central session DB bottlenecks. Easily passed across potential future microservices. |
| Auth Enforcer | `FastAPI Depends()` | Moves policy enforcement out of endpoint business logic directly into the HTTP router definition. |
| Hashing Algorithm| `Bcrypt` | Industry standard. Hashes are truncated safely to Bcrypt's 72-byte limit to prevent DoS via hash flooding. |
| Verification State| `Redis TTL` | Verification and Reset codes are inherently ephemeral. No database cleanup tasks needed. |
| Unverified Accounts| `Wipe & Replace` | If a student registers but fails to verify the email (code expires), the stale row is nuked to allow clean re-registration. |
| Context Routing | `/auth/me` Payload | Frontend apps boot by hitting `/auth/me` and reading injected roles to decide which UI to render (Admin vs President vs Student). |

---

## 🏗️ Architecture Overview

### Registration & Verification Flow

```text
┌──────────────┐     ┌──────────────┐     ┌──────────────┐     ┌──────────────┐
│   STUDENT    │     │   BACKEND    │     │  POSTGRES DB │     │    REDIS     │
└──────┬───────┘     └──────┬───────┘     └──────┬───────┘     └──────┬───────┘
       │                    │                    │                    │
       │ 1. POST /register  │                    │                    │
       │ {email, pass, stu_id}                   │                    │
       │───────────────────>│                    │                    │
       │                    │ 2. Hash Password   │                    │
       │                    │    Create UUID     │                    │
       │                    │ 3. INSERT user & student (email_verified=False)
       │                    │───────────────────>│                    │
       │                    │                    │                    │
       │                    │ 4. Generate 6-digit verification code   │
       │                    │ 5. SET cams:verify_email:{uuid} = code  │
       │                    │────────────────────────────────────────>│
       │                    │                    │                    │
       │ 6. Send Email      │                    │                    │
       │<───────────────────│                    │                    │
       │                    │                    │                    │
       │ 7. POST /verify    │                    │                    │
       │ {email, code}      │                    │                    │
       │───────────────────>│                    │                    │
       │                    │ 8. GET cams:verify_email:{uuid}         │
       │                    │────────────────────────────────────────>│
       │                    │                    │                    │
       │                    │ 9. Match? UPDATE user SET email_verified=True
       │                    │───────────────────>│                    │
       │ 10. "Success"      │                    │                    │
       │<───────────────────│                    │                    │
```

### JWT Auth Interception Flow

```text
┌──────────────┐     ┌────────────────────────────┐     ┌──────────────┐
│    CLIENT    │     │ FASTAPI DEPENDENCY (RBAC)  │     │   ENDPOINT   │
└──────┬───────┘     └─────────────┬──────────────┘     └──────┬───────┘
       │                           │                           │
       │ 1. HTTP GET /activities   │                           │
       │ Authorization: Bearer XYZ │                           │
       │──────────────────────────>│                           │
                                   │ 2. verify_token(XYZ)      │
                                   │ 3. Check expiration (exp) │
                                   │ 4. Extract UUID from 'sub'│
                                   │ 5. DB Lookups (if needed) │
                                   │                           │
       ┌───────────────────────────┴───────────────────────────┐
       │ Is Route checking require_president() ?               │
       │ -> SELECT FROM organization_roles WHERE role='PRESIDENT'
       └───────────────────────────┬───────────────────────────┘
                                   │                           │
                                   │ 6. Inject Validated Data  │
                                   │──────────────────────────>│
                                                               │ 7. Business Logic
                                                               │    (clean & isolated)
                                   ┌───────────────────────────│
       │ 8. HTTP 200 OK            │
       │<──────────────────────────│
```

---

## 📊 Data Model

### Core Security Tables (Schema Definitions)

```sql
-- Primary Authentication Table
CREATE TABLE users (
    id VARCHAR(36) PRIMARY KEY,            -- UUID representation
    email VARCHAR(255) UNIQUE NOT NULL,    -- Email identifier
    password_hash VARCHAR(255) NOT NULL,   -- Bcrypt hash limit applied
    name VARCHAR(100) NOT NULL,
    user_type VARCHAR(20) NOT NULL,        -- 'ADMIN' | 'STUDENT'
    
    -- State & Timestamps
    created_at TIMESTAMPTZ DEFAULT NOW(),
    last_login TIMESTAMPTZ NULL,
    is_active BOOLEAN DEFAULT TRUE,
    email_verified BOOLEAN DEFAULT FALSE
);

CREATE INDEX idx_users_email ON users(email);

-- Extended Profile Table for Students
CREATE TABLE students (
    id SERIAL PRIMARY KEY,
    user_id VARCHAR(36) NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    student_id INTEGER UNIQUE NOT NULL,    -- University ID
    department VARCHAR(100),
    year INTEGER,
    phone VARCHAR(20)
);

-- Many-to-Many RBAC Join Table
CREATE TABLE organization_roles (
    id SERIAL PRIMARY KEY,
    student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
    org_id INTEGER NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    assigned_by VARCHAR(36) REFERENCES users(id) ON DELETE SET NULL,
    
    role VARCHAR(30) NOT NULL,             -- 'PRESIDENT'|'VICE_PRESIDENT'|'MEMBER'
    
    assigned_at TIMESTAMPTZ DEFAULT NOW(),
    is_active BOOLEAN DEFAULT TRUE,
    deactivated_at TIMESTAMPTZ NULL
);

-- Crucial indexes for RBAC dependency lookups
CREATE INDEX idx_org_roles_student_org_active ON organization_roles(student_id, org_id, is_active);
CREATE INDEX idx_org_roles_org_role_active ON organization_roles(org_id, role, is_active);
```

---

## 🔐 Token Generation & Validation

### JWT Payload Construction
The `student_id` is explicitly baked into the payload for students. This enables ultra-fast lookups on heavy endpoints without hitting the SQL Database.

```python
# app/core/security.py
def create_tokens_for_user(user_id: str, student_id: int | None = None) -> tuple[str, str]:
    access_payload = {"sub": user_id}
    
    # Fast-lane claim injection
    if student_id:
        access_payload["student_id"] = student_id
        
    access_token = create_access_token(data=access_payload) # 15 minutes TTL
    refresh_token = create_refresh_token(data={"sub": user_id}) # 7 days TTL
    
    return access_token, refresh_token
```

### Fast-Lane Auth Extraction
Used for high-traffic operations (e.g. checking in a student). No database queries execute.

```python
# app/api/dependencies/auth.py
async def get_current_student_id_from_token(
    credentials: Annotated[HTTPAuthorizationCredentials, Depends(security)]
) -> int:
    payload = verify_token(credentials.credentials, expected_type="access")
    student_id = payload.get("student_id")
    
    if student_id is None:
        raise AuthenticationError("Student ID missing from token. Please log in again.")
        
    return int(student_id)
```

---

## 🛤️ API Endpoints

### Authentication & Lifecycle Endpoints

#### `POST /auth/login`
```json
// Request
{
    "email": "student@university.edu",
    "password": "SecurePassword123"
}

// Response: 200 OK
{
    "access_token": "eyJhbGciOiJIUzI1NiIsInR...",
    "refresh_token": "eyJhbGciOiJIUzI1NiIsIld...",
    "token_type": "bearer"
}
```

#### `GET /auth/me` (Context Multiplexer)
This endpoint is queried immediately upon frontend launch. The response dictates the navigation states available to the client.

```json
// Response: 200 OK
{
  "id": "e44d03e1-...",
  "email": "john@uni.edu",
  "name": "John Doe",
  "user_type": "STUDENT",
  "is_active": true,
  "student_profile": {
    "student_id": 8192301,
    "department": "Computer Science",
    "year": 3
  },
  "organization_roles": [
    {
      "org_id": 5,
      "org_name": "CS Society",
      "role": "PRESIDENT"
    }
  ]
}
```

---

## 📱 Frontend UI Specifications

### Boot / Multiplexer Flow

```
┌────────────────────────────────────────────────────────┐
│                   Application Start                    │
└────────────────────────────┬───────────────────────────┘
                             │
                  [ Validate JWT exists ]
                             │
                             ├──── No ──> [ Login / Register Wall ]
                             │
                   [ GET /auth/me ]
                             │
         ┌──────────── Is user ADMIN? ─────────────┐
         │                                         │
       [YES]                                      [NO]
         │                                         │
┌──────────────────┐           ┌────── Does 'PRESIDENT' role exist? ─────┐
│ Admin Dashboard  │           │                                         │
│ (Manage Orgs)    │         [YES]                                      [NO]
└──────────────────┘           │                                         │
                      ┌──────────────────┐                      ┌──────────────────┐
                      │   Student Portal │                      │  Student Portal  │
                      │  [PRESIDENT TOGGLE]│                      │  (Standard View) │
                      └──────────────────┘                      └──────────────────┘
```

---

## 🔒 Security Considerations

| Threat | Mitigation | Implementation Detail |
|--------|------------|-----------------------|
| **Email Enumeration** | Fixed API Responses | `/auth/forgot-password` always returns "If this email is registered, a code has been sent" (HTTP 200) regardless of DB state. |
| **Bcrypt DoS / Hash Flooding** | Byte Truncation limit | `password_bytes[:72]` is explicitly enforced in `hash_password()` to prevent CPU exhaustion on long payloads. |
| **Stale Account Ghosting** | DB Wipe on Re-Register | If an unverified user registers again, `_delete_unverified_user` aggressively cascades the stale DB row to avoid `409 Conflict` loops. |
| **Password Reset Race Conditions** | Hash Fragments | Redis key `cams:reset_pwd:{user_id}` saves `code:hash_fragment`. If a password changes via Admin while code is active, the fragment mismatch instantly invalidates the code. |
| **Concurrency Update Locks** | Isolated Transactions | Overwriting `last_login` is wrapped in an isolated exception block. If SQLite write-locks fail, the token generation still succeeds (graceful degradation). |

---

## 🚦 Implementation Phases

### Phase 1: Core Definitions ✅
- [x] Create base Models (`users`, `students`, `organization_roles`).
- [x] Configure Bcrypt and JWT utility functions.
- [x] Implement `create_tokens_for_user`.

### Phase 2: Dependency Injection (RBAC) ✅
- [x] Build `get_current_user` base verifier.
- [x] Build specific logic: `require_admin`, `require_student`.
- [x] Build advanced logic: `require_president` (cross-checking `organization_roles`).
- [x] Implement Fast-Lane extraction `get_current_student_id_from_token`.

### Phase 3: Registration Lifecycle ✅
- [x] Configure Redis for verification TTLs.
- [x] Implement Email code dispatch background tasks.
- [x] Code matching endpoints (`/verify-email`, `/reset-password`).
- [x] Stale account deletion logic for re-registrations.

### Phase 4: Context Multiplexer ✅
- [x] `GET /auth/me` payload structured to return embedded Array of `OrganizationRoles`.

---

## 🔗 Dependencies

- `python-jose[cryptography]`: JWT verification and issuing.
- `bcrypt`: Password hashing algorithms.
- `fastapi.security.HTTPBearer`: Dependency injection hooks for HTTP Header parsing.
- `redis.asyncio`: Ephemeral memory for TTL verification codes.

---
*Design locked: April 2, 2026*