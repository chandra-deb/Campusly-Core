# Authentication API Reference

## Overview
The CAMS Authentication API issues and validates JWTs, manages the registration lifecycle via email verification, and issues contextual profiles.

## Endpoints

### GET /auth/me
**Summary:** Get the current user profile, loaded with contextual student data and organization roles.
**Auth:** Any valid JWT
**Response:** `200 OK`
```json
{
  "id": "uuid",
  "email": "student@uni.edu",
  "name": "Jane Doe",
  "user_type": "STUDENT",
  "is_active": true,
  "student_profile": {
    "student_id": 12345678,
    "department": "Computer Science",
    "year": 3
  },
  "organization_roles": [
    {
      "org_id": 5,
      "org_name": "CS Club",
      "role": "PRESIDENT"
    }
  ]
}
```

### POST /auth/login
**Summary:** Authenticate and retrieve JWT payload.
**Request Body:**
| Field | Type | Required | Description |
|-------|------|----------|-------------|
| email | string | Yes | Account email |
| password | string | Yes | Plaintext password |

**Response:** `200 OK`
```json
{
  "access_token": "eyJhbG...",
  "refresh_token": "eyJhbG...",
  "token_type": "bearer"
}
```
**Errors:**
- `401 Unauthorized` — Incorrect email or password
- `401 Unauthorized` — Email not verified (if enforcement enabled)
- `403 Forbidden` — Account inactive

### POST /auth/refresh
**Summary:** Exchange a valid refresh token for a newly minted access token.
**Request Body:**
| Field | Type | Required | Description |
|-------|------|----------|-------------|
| refresh_token | string | Yes | Active refresh token |

**Response:** `200 OK`
**(Same format as Login)**

### POST /auth/register
**Summary:** Register a new student account and dispatch an email verification code.
**Request Body:** `RegisterRequest` Schema (Email, Name, Password, Student ID, Dept, Year, Phone).
**Response:** `201 Created`
```json
{ "message": "Registration successful! Please check your email for your verification code."}
```
**Errors:**
- `409 Conflict` — Email or Student ID already registered.

### POST /auth/verify-email
**Summary:** Verify the 6-digit email code.
**Request Body:**
| Field | Type | Required | Description |
|-------|------|----------|-------------|
| email | string | Yes | Registered email |
| code  | string | Yes | 6-digit numeric string |

**Response:** `200 OK`

### POST /auth/forgot-password
**Summary:** Dispatch a password reset email.
**Request Body:**
| Field | Type | Required | Description |
|-------|------|----------|-------------|
| email | string | Yes | Targeted email |

**Response:** `200 OK` — Always returns success message to prevent enumeration.

### POST /auth/reset-password
**Summary:** Consume a reset code to change password.
**Request Body:**
| Field | Type | Required | Description |
|-------|------|----------|-------------|
| email | string | Yes | Account email |
| code  | string | Yes | 6-digit code |
| new_password | string | Yes | New password |

**Response:** `200 OK`
