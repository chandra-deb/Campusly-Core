# Volunteer Operations

## Summary
Volunteer Operations allows organizers to delegate attendance verification to assigned student volunteers during a session. Volunteers run a shift on their device, generate short-lived rotating QR tokens, and verify student attendance in volunteer-mode windows.

This feature adds:
- Per-session volunteer assignment and removal
- Shift lifecycle (start, live status, end)
- Rotating token validation for anti-replay behavior
- Anti-cheat controls that reduce fake and replayed scans
- Volunteer scan logs for analytics and audit
- Home quick-access window discovery for volunteers

## Problem
For medium and large activities, a single static QR flow can create weak operational control:
- Organizers cannot scale verification across crowded rooms
- It is hard to know who performed each verification
- Long-lived or shareable QR content can be abused for fake scans
- Students may try proxy attendance by bringing a friend's phone/account to scan

## Solution
CAMS introduces a volunteer verification mode tied to attendance windows:
- Presidents/admins assign volunteers per session
- Volunteers start a shift and receive a fresh secret key
- Volunteer devices generate HMAC-based rotating tokens
- Student scans are validated against session, window, shift status, and token interval
- Replay and stale-token scans are rejected by short rotation plus interval checks
- Each successful volunteer verification is logged for session and activity analytics

## User Flow

### 1. President assigns volunteers
1. Organizer searches students by name or university ID.
2. Organizer assigns one or more students to a session.
3. System prevents duplicate assignment of the same student to the same session.
4. Organizer can list volunteers, review shift state, and remove assignments when needed.

### 2. Volunteer starts shift
1. Volunteer opens shift for a specific session.
2. System verifies active assignment.
3. System generates a new 64-char secret and marks shift start time.
4. API returns:
- assignment identity
- volunteer student identity
- active windows for the session
- server time for clock calibration
- optional device-change warning

### 3. Volunteer verifies student attendance
1. Volunteer displays rotating QR token on device.
2. Student scans and submits attendance in volunteer mode.
3. Backend validates:
- volunteer assignment exists and is active
- volunteer is currently on shift
- token matches current or previous interval
- window belongs to session and is volunteer mode
- student is eligible and not already marked
4. System records attendance and creates a volunteer scan log.

### 4. Volunteer monitors and ends shift
1. Volunteer polls recent scans for live feedback.
2. Volunteer checks shift status (duration, scan rate, active windows).
3. Volunteer ends shift.
4. System clears secret/shift state and returns shift statistics.

### 5. Organizer reviews volunteer analytics
1. Organizer views session-level volunteer performance.
2. Organizer views activity-wide volunteer summary across sessions.
3. Stats support post-event review and staffing adjustments.

## Technical Details

### Route groups and ownership model
Volunteer operations are split across three route groups:
- Student search helper: /students/search
- Session volunteer management and shift operations: /sessions/{session_id}/...
- Activity summary: /activities/{activity_id}/volunteers/summary

Related student quick-action endpoint:
- /me/volunteer-window

Authorization model:
- Assignment and analytics endpoints: organizer scope (president/admin ownership checks)
- Shift endpoints: assigned student volunteer scope
- Home quick action: authenticated student scope

### Core data model

#### SessionVolunteer
Key behaviors:
- Unique assignment per (session_id, student_id)
- Shift considered active when both secret_key and shift_started_at exist
- Soft operational state via is_active
- Assignment includes assigned_by_user_id for traceability

#### VolunteerScanLog
Key behaviors:
- One scan log per attendance check (unique attendance_check_id)
- Links volunteer assignment, scanned student, and window
- Stores token interval for troubleshooting and fraud analysis

### Shift lifecycle rules
- Start shift requires an existing assignment and active status.
- Starting shift rotates secret material by generating a new secret key.
- Ending shift clears secret_key, shift_started_at, and device info.
- If assignment is removed, the shift capability is revoked because the assignment no longer exists.

### Token model and security
Token algorithm:
- HMAC-SHA256 over payload: student_id:window_id:interval
- Token value: first 16 hex chars of digest

Runtime behavior:
- Rotation interval: 5 seconds
- Grace policy: previous 1 interval only (backward grace)
- Effective max acceptance window: about 10 seconds

Security notes:
- Timing-safe comparison is used for token validation.
- Volunteer must be on shift and have valid secret material.
- Token validation is scoped to session/window context.

### Anti-cheating impact (fake scans)
Volunteer operations reduce fake scan behavior through layered controls:
- Very short token lifetime: 5-second rotation with only one previous interval accepted.
- Shift-bound credentials: tokens only validate when the assigned volunteer is actively on shift.
- Session and window scoping: tokens are bound to volunteer student ID and specific window ID.
- Duplicate-mark prevention: attendance marking rejects repeat scans for the same student/window.
- Audit traceability: each verified attendance creates a volunteer scan log linked to checker and time.
- Proxy-attendance friction: students must scan in front of an on-shift volunteer during a live window, which makes absent-friend phone handoff harder to execute at scale.

### Limitation and realistic expectation
- Volunteer mode significantly reduces fake/proxy scans but does not provide perfect identity proof by itself.
- If students share credentials or devices, some proxy risk can still exist.
- For high-stakes activities, pair volunteer mode with stronger identity checks (student ID spot-check, device binding, or MFA-based confirmation).

### Time synchronization checks
The time-check endpoint helps detect device drift before scanning failures.
- Synced target: within plus/minus 15 seconds
- Strong warning threshold: beyond plus/minus 30 seconds
- Response includes actionable hint for enabling automatic time settings

### Home quick-action behavior
The volunteer home endpoint returns one of three states:
- ready: at least one live volunteer window exists now
- upcoming: no live window, but nearest upcoming window exists
- none: no active assignments or no usable windows

Selection strategy:
- Prefer live windows first
- Otherwise choose the soonest upcoming window
- Ignore canceled sessions/activities and non-volunteer windows

### Polling and live feedback
Volunteer scan polling is optimized for incremental updates:
- Poll scans by window_id
- Use server_time from previous response as since value
- Request only deltas to reduce payload size and improve responsiveness

### Endpoint map (feature-level)

Organizer operations:
- GET /students/search
- POST /sessions/{session_id}/volunteers
- GET /sessions/{session_id}/volunteers
- DELETE /sessions/{session_id}/volunteers/{student_id}
- GET /sessions/{session_id}/volunteers/stats
- GET /activities/{activity_id}/volunteers/summary

Volunteer operations:
- GET /sessions/{session_id}/volunteer/start
- POST /sessions/{session_id}/volunteer/end
- GET /sessions/{session_id}/volunteer/scans
- GET /sessions/{session_id}/volunteer/status
- POST /sessions/{session_id}/volunteer/time-check

Student quick access:
- GET /me/volunteer-window

## Future Considerations
- Add per-session volunteer capacity limits and role templates.
- Add explicit shift handover flow for controlled device changes.
- Add anomaly detection (scan bursts, unusual interval mismatch patterns).
- Add richer volunteer productivity metrics in admin analytics.
- Add optional push notifications for upcoming volunteer windows.

## Related Documentation
- ../api/volunteer.md
- ../api/volunteer_home_window_api.md
- ./attendance.md
- ./VOLUNTEER_TOTP_UPDATE.md
