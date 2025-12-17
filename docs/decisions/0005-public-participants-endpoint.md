# ADR-0005: Separate Public Participants Endpoint

## Status

Accepted

## Date

2025-12-11

## Context

Students want to see "who's going to this activity?" before deciding to register. This is a common social feature that helps build excitement and lets students coordinate with friends.

The existing endpoint `GET /activities/{id}/registrations` is designed for **presidents and admins** to manage registrations. It includes:
- Student IDs
- Email addresses
- Phone numbers
- Registration timestamps
- Withdrawal/cancellation history

Exposing this data to all students would be a **privacy violation**.

### Options Considered

| Option | Description | Pros | Cons |
|--------|-------------|------|------|
| **A. Add permission flag to existing endpoint** | Return limited data when called by non-president | Single endpoint | Complex permission logic, mixing concerns |
| **B. Create separate endpoint** | New `/participants` endpoint with minimal data | Clean separation, clear purpose | Two endpoints for similar data |
| **C. Public endpoint (no auth)** | Anyone can see participants | Maximum transparency | Privacy concerns, no accountability |

## Decision

**Option B: Create a separate endpoint `GET /activities/{id}/participants`**

This endpoint:
- Requires authentication (any logged-in user)
- Returns only `student_name` and `student_department`
- Includes waitlist with FIFO-calculated positions
- Is strictly read-only

### Why Not Option A?

Mixing management and viewing in one endpoint leads to:
1. Complex permission checks that are easy to get wrong
2. Frontend confusion about what data to expect
3. Harder to audit and secure

### Why Not Option C?

Even though participant names are semi-public:
1. Requiring login provides accountability
2. Prevents scraping of participant lists
3. Aligns with university data policies

## Consequences

### Positive

1. **Clean separation of concerns** — Management endpoint for presidents, viewing endpoint for everyone
2. **Privacy by design** — Sensitive data never exposed to regular students
3. **Simple permission model** — Just `get_current_user` dependency
4. **Easier testing** — Each endpoint has clear purpose

### Negative

1. **Two endpoints for similar data** — Some code duplication
2. **Additional API surface** — One more endpoint to maintain
3. **Frontend must use correct endpoint** — Need to update Flutter app

### Trade-offs

- **Waitlist visibility:** We chose to include waitlist for transparency during testing. In production, we may hide it or show only count, not names.
- **FIFO ordering:** We calculate positions from `joined_at` rather than using stored `position` field. This ensures fair ordering even if stored positions have gaps.

## Implementation

| Component | File | Change |
|-----------|------|--------|
| Schemas | `app/schemas/registration.py` | Added `PublicParticipantInfo`, `PublicWaitlistEntry`, `ActivityParticipantsResponse` |
| Service | `app/services/registration_service.py` | Added `get_activity_participants()` method |
| Endpoint | `app/api/endpoints/activities.py` | Added `GET /{activity_id}/participants` |
| Docs | `docs/api/activities_api_flutter.md` | Added section 9.1 |

## Related

- [Registration Feature](../features/registration.md) - Full registration system documentation
- [ADR-0004](./0004-student-registration-status-calculation.md) - Related status calculation decision
