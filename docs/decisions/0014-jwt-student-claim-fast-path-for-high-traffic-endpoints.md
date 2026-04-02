# ADR-0014: JWT Student-Claim Fast Path for High-Traffic Endpoints

## Status
Accepted

## Date
2026-04-03

## Context
Several student-facing endpoints are high traffic, especially activity detail and attendance flows.

The default auth dependency chain can require a database lookup to resolve the student profile from `user_id`. Under burst traffic, repeated profile lookups increase database pressure and add avoidable latency.

The codebase already has a JWT-based auth model where access tokens are verified on every request. This allows us to include a stable student identifier claim directly in access tokens for student users.

Relevant implementation points:
- `app/core/security.py`: `create_tokens_for_user()` adds `student_id` to access token payload for student users.
- `app/api/dependencies/auth.py`: `get_current_student_id_from_token()` extracts `student_id` from verified access token and returns it without a DB read.

## Decision
Adopt a JWT student-claim fast path for high-traffic student endpoints.

1. Token issuance:
- When creating access tokens for student users, include `student_id` claim.
- Keep refresh token payload minimal (`sub` only).

2. Request-time extraction:
- For endpoints that only need the numeric student identifier, use `get_current_student_id_from_token()`.
- This dependency verifies JWT signature and token type first, then reads `student_id` claim.

3. Compatibility guard:
- If a valid token is missing `student_id` (older token or non-student context), return authentication failure and force refresh/login to obtain a token with the expected claim.

4. Usage boundary:
- Use this fast path only for routes that need `student_id` and do not require the full `Student` row.
- Keep `get_student_profile()` for flows that require profile fields or stronger current-state checks.

## Consequences

### Positive
- Reduces DB reads on high-volume student endpoints.
- Improves tail latency for burst traffic.
- Keeps auth flow stateless and horizontally scalable.
- Simplifies endpoint dependencies when only `student_id` is needed.

### Negative
- Increases access-token payload size slightly.
- Claim can become temporarily stale if profile data changes while token is still valid.
- Requires careful endpoint design so this dependency is used only where full profile hydration is not needed.

### Mitigations
- Access tokens remain short-lived, limiting claim staleness window.
- Routes that require full profile consistency continue to use DB-backed profile dependencies.
- Missing-claim path explicitly forces token renewal.

## Alternatives Considered
- Always query `Student` profile per request:
  - Rejected for high-traffic endpoints due to avoidable database load.
- Opaque token + server-side session store:
  - Rejected for MVP because it adds infrastructure complexity and central session lookup latency.

## Related
- Source design document: `docs/designs/authentication-rbac.md`
- Existing auth architecture decision: `docs/decisions/0009-dual-model-rbac-architecture.md`