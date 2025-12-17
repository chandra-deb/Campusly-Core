# LDR-0004: Attendance Strategy Pattern & Mixed Mode

## Date
2025-12-09

## Status
Accepted

## Context
The system needs to handle various attendance scenarios:
1.  **High Speed:** Large events where 500 students need to enter quickly (Static QR).
2.  **High Security:** Events where "screenshot sharing" is a risk (Rotating QR).
3.  **High Accountability:** Events where volunteers verify students manually (Dynamic Verifier).

Hardcoding a single "Attendance Logic" would limit the system's usability across different university activities.

## Decision
We will implement a **Strategy Pattern** for attendance verification, controlled by an `attendance_type` Enum stored at the **Attendance Window** level (not the Session level).

## Why (Reasoning)
- **Flexibility:** Different events have different security vs. speed trade-offs.
- **Mixed Mode:** By moving the configuration to `ATTENDANCE_WINDOWS`, a single session can have multiple check-in types (e.g., a Static QR for entry and a Rotating QR for a mid-session check).
- **Future-Proofing:** We can add new strategies (e.g., "NFC_TAP", "GEOFENCE") without breaking existing logic.

## How (Implementation)
1.  **Database:**
    - `ATTENDANCE_WINDOWS` table gets `attendance_type` column.
    - Enum values: `QR_STATIC`, `QR_ROTATING`, `QR_DYNAMIC_VERIFIER`, `MANUAL`.
    - Fields like `previous_qr_token` added to support the `QR_ROTATING` strategy (Grace Period).

2.  **Service Layer:**
    - `AttendanceService` will inspect `window.attendance_type`.
    - It will dispatch the validation request to the appropriate handler (e.g., `validate_static_qr` vs `validate_rotating_qr`).

## Consequences
- **Positive:** The system can adapt to any operational requirement.
- **Negative:** The validation logic in the backend is slightly more complex (need `if/else` or dispatch map based on type).

## Related
- `docs/roadmap/ATTENDANCE_EVOLUTION.md`
