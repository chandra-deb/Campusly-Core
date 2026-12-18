# Authentication API

## Overview

This document describes the authentication endpoints for CAMS.

The system uses:
- JWT access tokens for authenticated API calls
- JWT refresh tokens for session renewal
- Email verification with 6-digit codes
- Password reset with 6-digit codes
- Redis for temporary code storage and expiry

## Authentication Model

### Access Pattern
- Public endpoints do not require authentication
- Protected endpoints require `Authorization: Bearer <access_token>`
- Access tokens expire after 15 minutes
- Refresh tokens expire after 7 days

### User States
- `is_active = false` → user cannot log in
- `email_verified = false` → student cannot log in
- `email_verified = true` → student can log in if active

### Admin Registration
Only an existing active administrator may register another administrator, using
their access token. The new account is verified directly. There is no public
first-admin/bootstrap exception; the first trusted admin must be provisioned
out of band by an operator with database access.

## Endpoints

### POST /auth/register
**Summary:** Register a new student account

**Auth:** Public

**Request Body:**

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| email | string | Yes | Student email address |
| password | string | Yes | Password, 8-72 chars, must include letter and digit |
| name | string | Yes | Full name |
| student_id | string | Yes | University student ID |
| department | enum | Yes | Student department |
| year | integer | Yes | Current year |
| phone | string | Yes | Phone number |

**Response:** `201 Created`
```json
{
  "message": "Registration successful! Please check your email for your verification code."
}
```

**Behavior:**
- Creates `User` and `Student`
- Sets `email_verified = false`
- If an older unverified account already exists for the same email or student ID, the stale records are replaced
- Generates a 6-digit verification code
- Stores code in Redis with 24-hour TTL
- Sends code by email via the configured provider (`sendcloud` or `resend`)
- Dispatches email sending in a background task so the API response is not blocked on provider latency

**Errors:**
- `409` — Email already registered
- `409` — Student ID already registered
- `422` — Validation error

---

### POST /auth/register/admin
**Summary:** Register a new admin account

**Auth:** Active administrator (`Authorization: Bearer <admin_access_token>`)

**Request Body:**

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| email | string | Yes | Admin email |
| password | string | Yes | Password |
| name | string | Yes | Full name |

**Response:** `201 Created`
```json
{
  "message": "Admin registration successful! Please login."
}
```

**Behavior:**
- Creates `User` with `user_type = ADMIN`
- Sets `email_verified = true`

**Errors:**
- `401` — Invalid/expired token or inactive account
- `403` — Missing credentials or caller is not an administrator
- `409` — Duplicate admin identity
- `422` — Validation error

---

### POST /auth/verify-email
**Summary:** Verify email with a 6-digit code

**Auth:** Public

**Request Body:**

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| email | string | Yes | Registered email |
| code | string | Yes | 6-digit verification code |

**Response:** `200 OK`
```json
{
  "message": "Email verified successfully! You can now log in."
}
```

**Behavior:**
- Looks up user by email
- Reads verification code from Redis
- Compares submitted code
- Marks `email_verified = true`
- Deletes the Redis key after success

**Errors:**
- `401` — Verification code expired
- `401` — Invalid verification code
- `404` — No account found with this email
- `400` — Email already verified

---

### POST /auth/resend-verification
**Summary:** Resend a verification code

**Auth:** Public

**Request Body:**

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| email | string | Yes | Registered email |

**Response:** `200 OK`
```json
{
  "message": "If this email is registered and not yet verified, a new verification code has been sent."
}
```

**Behavior:**
- Always returns success to avoid email enumeration
- If user exists and is not verified:
  - generates a new code
  - overwrites the old Redis value
  - sends a new email
  - uses the configured transactional email provider

**Errors:**
- `422` — Validation error

---

### POST /auth/login
**Summary:** Login with email and password

**Auth:** Public

**Request Body:**

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| email | string | Yes | User email |
| password | string | Yes | User password |

**Response:** `200 OK`
```json
{
  "access_token": "eyJhbGciOiJIUzI1NiIs...",
  "refresh_token": "eyJhbGciOiJIUzI1NiIs...",
  "token_type": "bearer"
}
```

**Behavior:**
- Validates email and password
- Rejects inactive users
- Rejects unverified student accounts
- Updates `last_login`
- Returns access and refresh tokens

**Errors:**
- `401` — Incorrect email or password
- `401` — Email not verified
- `401` — Account inactive

---

### POST /auth/refresh
**Summary:** Refresh access token

**Auth:** Public

**Request Body:**

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| refresh_token | string | Yes | Valid refresh token |

**Response:** `200 OK`
```json
{
  "access_token": "eyJhbGciOiJIUzI1NiIs...",
  "refresh_token": "eyJhbGciOiJIUzI1NiIs...",
  "token_type": "bearer"
}
```

**Behavior:**
- Verifies refresh token
- Loads user from database
- Returns a new access token
- Keeps the same refresh token

**Errors:**
- `401` — Invalid token
- `401` — User not found
- `401` — User inactive

---

### GET /auth/me
**Summary:** Get current user profile and role context

**Auth:** Bearer access token

**Headers:**
```http
Authorization: Bearer <access_token>
```

**Response:** `200 OK`
```json
{
  "id": "0f4f6e4d-...",
  "email": "student@university.edu",
  "name": "Zhang Wei",
  "user_type": "STUDENT",
  "is_active": true,
  "student_profile": {
    "id": 12,
    "student_id": "2024001",
    "department": "CS",
    "year": 2
  },
  "organization_roles": []
}
```

**Behavior:**
- Returns current user profile
- Includes student profile when applicable
- Includes organization role context for UI routing; acting-president delegations appear as `PRESIDENT` roles with `is_acting: true`

**Errors:**
- `401` — Missing or invalid access token

---

### POST /auth/forgot-password
**Summary:** Request password reset code

**Auth:** Public

**Request Body:**

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| email | string | Yes | Account email |

**Response:** `200 OK`
```json
{
  "message": "If this email is registered, a password reset code has been sent."
}
```

**Behavior:**
- Always returns success to avoid email enumeration
- Only sends code if user exists, is active, and email is verified
- Stores reset code in Redis with 1-hour TTL
- Uses the configured transactional email provider in the background

**Errors:**
- `422` — Validation error

---

### POST /auth/reset-password
**Summary:** Reset password using a 6-digit code

**Auth:** Public

**Request Body:**

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| email | string | Yes | Account email |
| code | string | Yes | 6-digit reset code |
| new_password | string | Yes | New password |

**Response:** `200 OK`
```json
{
  "message": "Password reset successfully! You can now log in with your new password."
}
```

**Behavior:**
- Loads user by email
- Reads reset code from Redis
- Validates submitted code
- Verifies a password-hash fragment stored with the code
- Updates password hash
- Deletes Redis key after success

**Defense-in-depth:**
The reset Redis value stores both:
- the reset code
- a fragment of the current password hash

This invalidates the reset code if the password changes through another mechanism before the code is used.

**Errors:**
- `401` — Reset code expired
- `401` — Invalid reset code
- `401` — Reset code invalid because password was already changed
- `404` — No account found with this email
- `422` — Validation error

## Error Response Format

Business errors are returned as:
```json
{
  "detail": "Human-readable message"
}
```

Validation errors are returned as:
```json
{
  "detail": [
    {
      "loc": ["body", "field_name"],
      "msg": "Validation message",
      "type": "value_error"
    }
  ]
}
```

## Notes for Client Apps
- Use Bearer tokens after login
- Send users to verification flow when login fails due to unverified email
- Treat resend and forgot-password success messages as generic
- Verification and reset codes are numeric and 6 digits long
- A new resend invalidates the previous verification code

## Provider Configuration Notes
- `EMAIL_PROVIDER` selects the active provider
- supported values are `sendcloud`, `resend` and `smtp`
- with `resend`, configured SMTP credentials enable automatic fallback after `RESEND_DAILY_LIMIT` sends per UTC day or on a Resend rate-limit response
- if provider credentials are missing in local development, the service logs the email body instead of failing the auth flow
