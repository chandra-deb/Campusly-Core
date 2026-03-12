# ADR-0008: Use Redis Codes for Email Verification and Password Reset

## Status
Accepted

## Context
The project needed email verification for student registration and a password reset flow.

A token-link approach was considered first. That approach works well for web apps, but this project has a strong Flutter/mobile focus.

For mobile clients, email links introduce extra complexity:
- the user leaves the app to open an email client or browser
- deep links or app links must be configured on each platform
- token-bearing URLs can appear in browser history and logs
- returning the user to the correct app screen is harder

The system already uses Redis for time-sensitive workflows, so temporary verification data can be stored there with TTL.

## Decision
Use 6-digit numeric codes stored in Redis for:
- email verification
- password reset

Details:
- verification codes are stored in Redis with a 24-hour TTL
- password reset codes are stored in Redis with a 1-hour TTL
- codes are one-time use and deleted after successful use
- resending a code overwrites the previous one
- password reset entries store both the code and a fragment of the current password hash

The password reset Redis value uses a compound format:
- `code:hash_fragment`

This adds defense-in-depth. If the password changes through another mechanism before the reset code is used, the stored hash fragment no longer matches and the code becomes invalid.

## Consequences
### Positive
- Better mobile UX
- No deep-link setup required for Flutter
- Simpler frontend flow
- Temporary state expires automatically in Redis
- One-time use is easy to enforce
- Password reset gains an extra invalidation layer

### Negative
- This approach is stateful and depends on Redis availability
- Verification state now relies on temporary cache storage instead of stateless tokens
- Horizontal environments must share the same Redis instance
- Codes must be protected with resend throttling at the client or gateway layer to reduce abuse

### Trade-offs
- JWT links are simpler for browser-first products
- Redis codes are better for app-first products
- The chosen design favors mobile UX over strict statelessness
