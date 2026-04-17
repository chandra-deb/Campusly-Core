# Auth And Identity Experience

## Why this chapter matters

Identity is the first promise CAMS makes to every user: "you can access what is yours, and only what is yours."

When auth flows are clear, students register faster, presidents can operate without role confusion, and admins can trust governance boundaries. When auth flows are unclear, users lose confidence before they even reach activity features.

This chapter follows identity from sign-up to role-aware UI routing, then through failure recovery paths where trust is either reinforced or broken.

## User goals and UX pain points

Student and president goals:

- Create an account quickly and know exactly what action is required next.
- Stay signed in without repeated login friction.
- Recover access safely when password or verification state is lost.
- See the right dashboard and permissions without manual role switching errors.

Admin goals:

- Access admin-only capabilities with strong boundary checks.
- Avoid accidental cross-scope access caused by weak role modeling.

UX pain points this flow addresses:

- "I registered, but I do not know why login still fails."
- "My verification code expired, and I am not sure if resend replaced the old one."
- "I am both a student and a president, but I need context-safe permissions."
- "I forgot my password and need a recovery flow that does not leak account existence."

## User journey and key states

1. Registration submitted:
	student account is created with `email_verified = false`, and verification moves to pending state.
2. Verification pending or retried:
	user enters a 6-digit code, and resend can overwrite prior codes.
3. Authenticated session:
	login returns access and refresh tokens; refresh keeps sessions continuous.
4. Identity bootstrap:
	`/auth/me` returns role and profile context so the client can route to student/admin views and enable president capabilities when present.
5. Recovery and re-entry:
	forgot-password and reset-password restore access without exposing whether a given email exists.

Edge states users feel directly:

- Login denied for unverified email.
- Invalid or expired verification/reset codes.
- Refresh token failure that requires explicit re-login.
- Older access tokens missing expected student claim on fast-path endpoints.
- Inactive account denied even with valid credentials.

## How CAMS solves it (feature and API behavior)

Account lifecycle and verification:

- `POST /auth/register` creates student identity and dispatches verification email.
- `POST /auth/verify-email` completes verification with a one-time 6-digit code.
- `POST /auth/resend-verification` issues a replacement code while returning a generic response style.

Session continuity and contextual identity:

- `POST /auth/login` returns access and refresh tokens.
- `POST /auth/refresh` rotates session access without forcing frequent full logins.
- `GET /auth/me` provides user type, student profile, and organization-role context used by the frontend to render the correct experience.

Recovery and abuse-resilient behavior:

- `POST /auth/forgot-password` returns generic success to reduce enumeration risk.
- `POST /auth/reset-password` consumes a one-time code and updates password hash.
- Verification and reset codes are short-lived Redis-backed values, deleted on successful use.

Permission enforcement model behind the UX:

- Global role checks distinguish base `ADMIN` vs `STUDENT` access.
- Organization-scoped role checks (`PRESIDENT`, `VICE_PRESIDENT`, `MEMBER`) gate elevated actions per organization, not globally.
- Dependency injection centralizes these checks so route handlers remain thin and consistent.

UX impact:

- Onboarding is recoverable rather than brittle.
- Role-aware routing becomes deterministic at app startup.
- Sensitive flows reduce account-discovery and token-misuse risk.

## Design trade-offs and key decisions

- Dual-model RBAC (ADR-0009, Accepted):
  separates global identity (`User.user_type`) from organization-scoped authority (`OrganizationRole`) to prevent over-privileged student presidents.
- Redis 6-digit code strategy (ADR-0008, Accepted):
  favors mobile-friendly verification/reset UX over fully stateless token-link flows, with TTL and one-time semantics.
- JWT student-claim fast path (ADR-0014, Accepted):
  reduces DB reads on high-traffic student endpoints by embedding `student_id` in access tokens, while keeping short token lifetimes to limit claim staleness.

Primary trade-off pattern:

- Better UX and lower latency require carefully bounded state (Redis keys and short-lived JWT claims).
- Security remains strong when claim usage boundaries are explicit and fallback paths force refresh/login when required context is missing.

## What can evolve next

- Add server-side rate limiting and lockout controls for login, resend, and reset endpoints.
- Add security event audit trails for verification, reset attempts, and suspicious token-refresh failures.
- Add optional MFA for admin and president-sensitive actions.
- Expose clearer frontend messaging for each auth failure state to reduce support burden.
- Add user-visible session management (active device/session list and remote revoke).

## Read deeper

- [Authentication feature](../../features/authentication.md)
- [Authentication email flows feature](../../features/authentication-email-flows.md)
- [Users and students feature](../../features/users-students.md)
- [Authentication API reference](../../api/auth.md)
- [RBAC and identity architecture](../../architecture/rbac-and-identity.md)
- [Redis verification/reset code decision (ADR-0008)](../../decisions/0008-use-redis-codes-for-email-verification-and-password-reset.md)
- [Dual-model RBAC decision (ADR-0009)](../../decisions/0009-dual-model-rbac-architecture.md)
- [JWT student-claim fast-path decision (ADR-0014)](../../decisions/0014-jwt-student-claim-fast-path-for-high-traffic-endpoints.md)


## Chapter Navigation

- Previous: [Admin Journey](03-admin-journey.md)
- Next: [Activity, Registration, And Attendance Journey](06-activity-registration-attendance.md)
