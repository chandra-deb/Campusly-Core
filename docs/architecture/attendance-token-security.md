# Attendance Token Security Architecture

## Summary

The attendance subsystem uses a dual-token strategy for static QR attendance:

- Primary token format: short, database-backed random token stored in `attendance_windows.qr_token`.
- Compatibility token format: signed JWT token decoded as fallback for older clients.

This architecture keeps the active path simple and fast while preserving backward compatibility during token format transitions.

Decision context: [ADR-0017](../decisions/0017-attendance-token-strategy-short-db-token-primary-with-jwt-fallback.md).

## Why This Architecture Exists

Attendance tokens must satisfy four constraints at the same time:

- Be easy to scan from a projector or phone screen.
- Support strict time-bound validity.
- Prevent duplicate attendance submission.
- Allow migration from older token payload formats without breaking clients.

The result is a hybrid validation flow:

- First try exact token lookup in `attendance_windows` (short-token path).
- If not found, try JWT decode and validate claims (legacy path).

## Scope And Boundaries

In scope:

- Static QR attendance token generation and validation (`/api/attendance/check`, `/api/attendance/mark`).
- Legacy signed token decode support.
- Replay prevention and duplicate protection at service and database layers.

Out of scope:

- Volunteer rotating QR token protocol (`VOLUNTEER` mode).
- Auth access and refresh JWT lifecycle.

## Security Objectives

- Unforgeability: token values should not be guessable at practical cost.
- Time safety: tokens must stop working once the attendance window closes.
- Context safety: only registered students can mark attendance.
- Replay safety: one student can mark only once per window.

## Token Contracts

### 1) Primary Short Token (Current Active Path)

Generation:

- `AttendanceService.generate_qr_token()` uses `secrets.token_urlsafe(8)`.

Storage:

- Saved in `attendance_windows.qr_token`.
- `qr_token` is unique and indexed for fast lookup.

Validation:

- `check_eligibility` and `mark_attendance_with_token` first query by exact token match.

Why this format is primary:

- Smaller token for QR rendering and scanning UX.
- Very cheap verification path (indexed DB lookup).

### 2) Legacy Signed JWT Token (Compatibility Path)

Decode support:

- `decode_attendance_token(token)` verifies signature, expiration, token type, and required claims.

Expected claims:

- `window_id`
- `session_id`
- `activity_id`
- `exp`
- `iat`
- `type="attendance"`

Cryptography:

- Algorithm: `settings.ALGORITHM` (currently HS256).
- Signing key: `settings.SECRET_KEY`.

Current role:

- Used only when direct token lookup fails, to support older token format clients.

## Validation Pipelines

### A) Eligibility Check (`GET /api/attendance/check`)

Order:

1. Try direct `qr_token` lookup.
2. If not found, decode legacy JWT token and load window by `window_id`.
3. Resolve `activity_id`.
4. Verify student has `REGISTERED` status for activity.
5. Check duplicate attendance record.
6. Check window active flag and open/close timestamps.
7. Return status code (`ready`, `completed`, `window_closed`, `window_not_open`, `not_enrolled`, `invalid_token`).

Design note:

- This endpoint returns state in response body instead of raising business exceptions, to simplify mobile client logic.

### B) Attendance Mark (`POST /api/attendance/mark`)

Static mode (`type` omitted):

1. Token resolution (direct lookup first, JWT fallback second).
2. Verify window exists.
3. Enforce `attendance_mode == STATIC_QR`.
4. Verify registration.
5. Verify window active and time-valid.
6. Reject duplicate attendance.
7. Insert `attendance_checks` record.
8. Handle race duplicates via DB unique constraint fallback.

Volunteer mode (`type="volunteer"`):

- Uses a different token protocol and validation path.
- Covered in volunteer architecture documentation.

### C) Legacy Scan Endpoint (`POST /api/attendance/scan`, Deprecated)

- Accepts only direct `qr_token` path.
- Does not perform JWT fallback decode.

## Data Model Controls

`attendance_windows`:

- Unique index on `qr_token`.
- Token length cap `max_length=255`.
- `opens_at`, `closes_at`, and `is_active` enforce window lifecycle.

`attendance_checks`:

- Composite unique index on `(window_id, student_id)` prevents replay/duplicate marks.
- Additional service-level duplicate checks improve error quality before DB write.

## Threat Model And Mitigations

| Threat | Mitigation | Residual Risk |
|---|---|---|
| Token guessing/brute force | Cryptographically strong random token generation + registration check + time window check | Online brute force remains theoretically possible without per-endpoint rate limiting |
| Replay (same student scans repeatedly) | Service duplicate check + DB unique constraint `(window_id, student_id)` | Cross-account collusion is not solved by token design alone |
| Use of expired token | Strict `opens_at` / `closes_at` checks; JWT `exp` check on legacy path | Client clock confusion may cause UX issues, but server remains authoritative |
| Token tampering (legacy JWT) | Signature verification + required-claims/type validation | Shared secret with auth tokens increases blast radius if key leaks |
| Unauthorized attendance | Registration status check (`REGISTERED` only) before insert | Registration data quality is a prerequisite |

## Key Management And Crypto Notes

- Attendance legacy JWT and auth JWT currently share `SECRET_KEY` and `ALGORITHM` settings.
- In production, weak/default `SECRET_KEY` must never be used.
- Any key rotation invalidates old JWT attendance tokens on fallback path (short-token primary path is unaffected).

## Operational Notes And Known Gaps

- `generate_signed_qr_token()` and `generate_deep_link_url()` helpers exist but are not part of the active window creation path.
- Endpoint descriptions still mention "signed JWT token" in places where short-token primary flow is accepted.
- Short-token path relies on online database availability for verification (no offline signature validation by design).

## Recommended Hardening Backlog

1. Split attendance token signing key from auth JWT key (`ATTENDANCE_SECRET_KEY`).
2. Add explicit rate limiting for `/api/attendance/check` and `/api/attendance/mark`.
3. Align endpoint docs and schema descriptions with dual-token behavior.
4. Decide whether legacy JWT fallback should be sunset by release/version.

## Related Documents

- `docs/architecture/attendance.md`
- `docs/architecture/volunteer-system.md`
- `docs/architecture/volunteer-totp-attendance.md`
- `docs/features/ATTENDANCE_MARKING_MOBILE_API.md`
