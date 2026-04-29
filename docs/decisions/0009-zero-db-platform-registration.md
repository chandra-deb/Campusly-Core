# ADR-0009: Zero-DB High-Concurrency Registration with Platform Constraints

## Status
Accepted

## Context
Competition activities may require a student to provide an external platform handle (e.g., HackerRank, Codeforces) to participate.
Initially, the `register_atomic` endpoint accepted this handle in the registration payload and performed a synchronous PostgreSQL upsert to save the profile.
However, this synchronous database write broke the "Zero-DB" optimization guarantee of the atomic registration flow (which relies strictly on a Redis Lua script to handle high concurrency). Adding database transactions during peak load creates lock contention and dramatically degrades response times.

## Decision
1. **Decouple Profile Creation**: Students must link their required platform handles to their `CompetitionProfile` *before* attempting to register for a competition activity.
2. **Database Integrity**: The `CompetitionProfile` model uses an explicit `PlatformType` enum and a unique constraint on `(platform, handle)` to prevent handle theft (two students claiming the same username).
3. **Redis Caching**: When a profile is created or updated, the system writes the handle to a Redis hash specific to the student (`student:{id}:platforms`). Activity cache warming also preloads existing profiles for the required platform.
4. **Pre-flight Validation**: During the high-concurrency `register_atomic` flow, if an activity configuration requires a platform, the Python backend performs a sub-millisecond Redis `hexists` check on the student's platform hash. If the required platform is missing, it immediately rejects the registration (HTTP 400). It does not perform a PostgreSQL fallback in the registration path.
5. **Payload Simplification**: The registration POST payload no longer accepts the platform handle, as it's assumed to be pre-configured.

## Consequences
- **Positive**: Registration endpoints maintain their strict zero-DB read/write policy during peak traffic.
- **Positive**: Eliminates the risk of a background worker crashing due to duplicate platform handles during async DB syncing.
- **Positive**: Provides a clean UI signal (`required_platform_for_competition` exposed in cache and response) so the frontend can block/warn users *before* they click Register.
- **Trade-off**: Requires the frontend to implement a "Profile Setup" screen and manage the UX state (blocking the registration button until the profile is configured).
- **Trade-off**: If Redis loses a student's platform hash while activity config remains warm, registration is rejected until the profile is written again or the activity cache is warmed.
