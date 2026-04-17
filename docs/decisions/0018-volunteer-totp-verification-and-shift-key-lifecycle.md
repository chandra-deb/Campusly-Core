# ADR-0018: Volunteer TOTP Verification and Shift-Key Lifecycle

## Status

Accepted

## Date

2026-04-03

## Context

Volunteer attendance mode needs a secure and low-latency verification flow for in-person checkpoints.

The system must ensure:

1. Tokens rotate quickly to reduce replay risk.
2. Volunteer verification is bound to a specific session/window.
3. Access can be revoked immediately when a shift ends.
4. Mobile clients can keep working with minimal backend round-trips.
5. Wrong volunteer identity payloads are rejected with clear guidance.

Code evidence:

- Shift start and key issuance: `app/services/volunteer_service.py` (`start_shift`)
- Secret key assignment and lifecycle fields: `app/services/volunteer_service.py`
- Token validation gate: `app/services/volunteer_service.py` (`validate_volunteer_token`)
- Token algorithm and grace window: `app/utils/volunteer_token.py`

## Decision

We adopt a shift-scoped TOTP-style volunteer token model with explicit key lifecycle controls.

1. Every shift start issues a new secret key.
   - `start_shift` generates a fresh key via `generate_secret_key()`.
   - The key is stored in `session_volunteers.secret_key`.
   - Shift metadata is refreshed (`shift_started_at`, `shift_device_info`, `updated_at`).

2. Shift end revokes verification capability by clearing key material.
   - `end_shift` clears `secret_key`, `shift_started_at`, and `shift_device_info`.
   - A volunteer without active shift key cannot validate scans.

3. Token format is fixed and deterministic.
   - Payload: `"{volunteer_student_id}:{window_id}:{interval}"`
   - Token: first 16 hex chars of `HMAC-SHA256(secret_key, payload)`
   - Rotation interval: 5 seconds
   - Grace window: current interval plus 1 previous interval

4. Volunteer identity in QR must be student identity, not assignment identity.
   - Validation joins by `window.session_id` and `SessionVolunteer.student_id`.
   - If wrong identity is supplied (for example assignment id), validation fails with actionable hints.

5. Token acceptance is gated by assignment and shift state.
   - Assignment must exist for the session and be active.
   - Volunteer must be on shift (`is_on_shift` and non-null `secret_key`).
   - Token mismatch returns explicit `TOKEN_INVALID` guidance.

6. Device drift and handoff are visible to operators.
   - Shift start emits `device_warning` on device change.
   - Time-sync helper provides drift warnings and server time to client.

## Consequences

### Positive

- Rapid token rotation reduces replay window.
- Per-shift key issuance provides clean revocation at shift end.
- Session-bound lookup prevents cross-session token reuse.
- Identity contract (`student_id` as volunteer id) avoids ambiguous token ownership.
- Client-side generation keeps runtime overhead low.

### Negative

- Clock drift can cause temporary validation failures.
- Frontend must follow exact token algorithm and identity contract.
- Faster rotation (5 seconds) increases strictness for slow scanners or poor camera conditions.

## Alternatives Considered

1. Static volunteer QR token per window.
   - Rejected due to higher replay and sharing risk.

2. Server-minted token on every refresh call.
   - Rejected due to additional polling load and weaker offline behavior.

3. Using volunteer assignment id as QR identity.
   - Rejected because runtime auth model is student-centric and session-scoped.

## Related

- Architecture: `../architecture/volunteer-totp-attendance.md`
- Design spec: `../designs/VOLUNTEER_VERIFICATION_MODE.md`
- Attendance anti-cheat baseline: `0003-mvp-attendance-anti-cheat-strategy.md`
- Service implementation: `../../app/services/volunteer_service.py`
- Token utility: `../../app/utils/volunteer_token.py`