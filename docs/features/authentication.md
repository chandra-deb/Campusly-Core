# Authentication & Security Features

## Summary
The CAMS system implements a highly secure, stateless JWT-based authentication system paired with an ephemeral Redis-backed email verification suite. It supports full Role-Based Access Control (RBAC) to differentiate between Admins, Organization Presidents, and standard Students.

## Problem
University systems require strict isolation between administrator panels and student portals. Furthermore, students can hold elevated permissions (e.g., Organization President) that grant them administrative rights *only within their organization*. Finally, fake registrations must be mitigated via university email verification.

## Solution
We utilize a multi-tiered architecture:
1. **Base User Layer:** Handles pure authentication (Email/Password matching, Verification).
2. **Profile Layer (Students):** Appends institutional data (Student ID, Department).
3. **Contextual Role Layer (OrganizationRoles):** Grants granular operational access over specific organizations.

## User Flows

### 1. Student Registration Flow
1. User provides Name, Email, Password, and Student metadata.
2. System hashes password using Bcrypt and saves an unverified `users` record.
3. System generates a 6-digit code, stores it in Redis, and dispatches an email.
4. User inputs the 6-digit code at `/auth/verify-email`.
5. System toggles `email_verified = True`, unlocking login capabilities.
*(Note: If a user abandons registration before verifying, attempting to register again will trigger a clean wipe of the dead account, allowing them to restart.)*

### 2. Standard Login Flow
1. User provides Email and Password.
2. System issues a short-lived **Access Token** and a long-lived **Refresh Token**.
3. When the Access Token expires, the client silently queries `/auth/refresh` using the Refresh Token to continually extend the session without bothering the user.

### 3. Password Reset Flow
1. User requests a reset at `/auth/forgot-password`. (System gives generic success message to prevent email scraping).
2. Code is sent to email and stored in Redis with a protective "hash fragment".
3. User submits code + new password to `/auth/reset-password`.

### 4. Application Routing (The `/auth/me` multiplexer)
The frontend relies heavily on `/auth/me` to determine what UI to show upon application boot.
- If `user_type == ADMIN` → Render Admin Dashboard.
- If `user_type == STUDENT`:
  - Iterates over `organization_roles`.
  - If a `PRESIDENT` role is detected → Enables President Mode toggle.
  - Otherwise → Defaults to standard Student UI.

## Technical Details
- All JWT generation targets RS256/HS256 compatible asymmetric verification via FastAPI dependencies.
- Passwords dynamically truncate at 72 bytes to conform to Bcrypt hashing ceilings.

## Future Considerations
- Implement OAuth2 integration (e.g., "Login with University SSO / Active Directory").
- Add Rate Limiting to the `/auth/login` and `/auth/register` endpoints to thwart credential stuffing attacks.
