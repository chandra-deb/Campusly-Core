# ADR-0017: Attendance Token Strategy - Short DB Token Primary with Signed JWT Fallback

## Status

Accepted

## Date

2026-04-03

## Context

The attendance subsystem supports QR-based check-in on static windows. Early flows included signed attendance JWTs, but runtime behavior evolved to prioritize short random tokens stored in the database for better QR usability and lower validation cost.

Current implementation evidence:
- `check_eligibility` first resolves by `attendance_windows.qr_token`, then falls back to JWT decode.
  - `app/services/attendance_service.py:496`
  - `app/services/attendance_service.py:505`
- `mark_attendance_with_token` uses the same order: DB token first, JWT fallback second.
  - `app/services/attendance_service.py:617`
  - `app/services/attendance_service.py:626`
- Signed token utilities are still available for compatibility.
  - `app/core/attendance_token.py:32`

The system needs to keep backward compatibility for older clients/tokens while optimizing the main path for scan reliability and operational simplicity.

## Decision

Adopt a dual-path attendance token strategy with explicit precedence:

1. Primary path (canonical): short, random, database-backed token in `attendance_windows.qr_token`.
2. Fallback path (compatibility): decode and validate signed attendance JWT when DB token lookup misses.

Additional constraints:
- New attendance windows continue issuing short random tokens as the default path.
- Endpoint contracts remain stable for clients during migration.
- Business validations (registration check, window state/time checks, duplicate prevention) are applied after token resolution regardless of path.

## Consequences

### Positive

- Better QR ergonomics: shorter tokens are easier to render and scan in real-world conditions.
- Faster hot path: indexed DB lookup is cheap and predictable.
- Backward compatibility: existing signed-token clients/QRs continue to work.
- Safer migration: no forced flag-day token cutover.

### Negative

- Two validation paths increase maintenance complexity.
- Compatibility path depends on shared JWT cryptographic settings.
- Security posture and docs must stay aligned with actual precedence (DB token first).

### Mitigations

- Keep fallback limited to compatibility use only.
- Preserve strict duplicate protection with DB uniqueness on `(window_id, student_id)`.
- Keep `attendance_windows.qr_token` unique and indexed.
- Revisit deprecation plan for signed-token fallback once old clients are sunset.

## Related

- Architecture reference: `docs/architecture/attendance-token-security.md`
- Attendance anti-cheat baseline: `docs/decisions/0003-mvp-attendance-anti-cheat-strategy.md`
