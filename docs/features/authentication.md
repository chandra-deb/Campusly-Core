# Authentication

## Summary
CAMS uses JWT-based authentication with role-aware profile loading.

The authentication feature includes:
- student registration
- admin registration
- login with access and refresh tokens
- bearer-token authentication for protected APIs
- email verification with 6-digit codes
- password reset with 6-digit codes

## Problem
The system needs to:
- authenticate users securely
- distinguish admins and students
- support mobile clients cleanly
- prevent unverified student accounts from logging in
- allow users to recover access safely

## Solution
The backend uses:
- bcrypt password hashing
- JWT access tokens for protected requests
- JWT refresh tokens for session renewal
- Redis-backed email verification codes
- Redis-backed password reset codes
- FastAPI dependencies for auth and role checks

## User Flow

### Login Flow
1. User submits email and password
2. Backend validates credentials
3. Backend checks `is_active`
4. Backend checks `email_verified` for student accounts
5. Backend returns access and refresh tokens
6. Client sends `Authorization: Bearer <access_token>` for protected endpoints

### Refresh Flow
1. Client sends refresh token
2. Backend validates token
3. Backend loads user
4. Backend returns a new access token

### Verification and Recovery Flows
See [Authentication Email Flows](./authentication-email-flows.md) for the detailed email verification and password reset behavior.

## Technical Details

### Token Model
- access token expiry: 15 minutes
- refresh token expiry: 7 days
- token type claim distinguishes access and refresh tokens
- access tokens include `sub` and may include `student_id`

### Protected Endpoints
Protected endpoints use FastAPI dependencies to:
- verify bearer tokens
- load the current user
- enforce admin-only or student-only access

### Role Model
- `ADMIN` users manage organizations and administration flows
- `STUDENT` users access student features
- presidents are students with organization-role assignments

## Future Considerations
- add refresh-token rotation if session-hardening becomes necessary
- add device/session management
- add rate limiting for login and code entry attempts
- add audit logging for security-sensitive auth events

### Refresh-token security update (2026-11-28)

Refresh tokens carry a random identifier and are consumed once using an atomic Redis write. They are bound to the current password hash via a keyed digest, so a password change invalidates previously issued refresh tokens. Refresh tokens issued before this change lack the binding and require a new login. Existing access tokens remain valid until expiry, including on the student fast path; immediate access-token revocation is not implemented. Redis availability is required for refresh; loss of blacklist data can permit reuse until expiry. Staging and production require a non-default signing key of at least 32 characters; provision a strong, unique key before rollout. Changing an existing key invalidates all signed tokens.

Focused verification: `pytest -q tests/test_auth/test_refresh_security.py` covers uniqueness, concurrent consumption and password-change rejection using fakeredis. Production Redis failure and restart behavior, deployment configuration, and owner acceptance are not measured.
