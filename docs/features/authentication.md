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

### Token Model & Fast-Lane Authorization
- **Access token expiry**: 15 minutes.
- **Refresh token expiry**: 7 days.
- **Fast-Lane**: Access tokens include the `sub` (User ID) and the `student_id`. This allows student-only endpoints to bypass an extra database lookup by loading the `student_id` directly from the token, improving performance significantly via the `get_current_student_id_from_token` dependency.
- **Token Type Verification**: The JWT payload includes a `type` claim (`access` or `refresh`) which is explicitly checked to prevent refresh tokens from being used for generic API access.

### Password Hashing
- Uses `bcrypt` for secure storage.
- Automatically handles bcrypt's maximum 72-byte password limit by gracefully truncating the encoded password bytes before hashing and checking, resolving potential crash vectors on overly long inputs.

### Protected Endpoints
Protected endpoints use FastAPI dependencies to:
- Process `HTTPBearer` authorization securely.
- Extract and verify the JWT signature.
- Load the current user (`get_current_user`).
- Conditionally load attached profiles (e.g., `get_current_user_with_student_profile`).
- Enforce Role-Based Access Control (`require_admin` or `require_student`).

### Stale Registration Cleanup
If a user creates an account but fails to verify their email (e.g., they lose the 6-digit OTP code or it expires), the system gracefully allows re-registration. By checking if `email_verified` is `False`, the backend safely runs `_delete_unverified_user` to purge the old stalled row and regenerates a fresh account record.

### Role Model
- `ADMIN` users manage organizations and administration flows
- `STUDENT` users access student features
- presidents are students with organization-role assignments

## Future Considerations
- add refresh-token rotation if session-hardening becomes necessary
- add device/session management
- add rate limiting for login and code entry attempts
- add audit logging for security-sensitive auth events
