# 🎫 Volunteer Verification Mode - Design Document

> **Status:** Design Locked ✅  
> **Date:** February 1, 2026  
> **Author:** Development Team  
> **Priority:** Future Enhancement (Post-MVP)

---

## 📋 Executive Summary

Volunteer Verification Mode allows presidents to assign students as volunteers who can verify attendance at physical checkpoints. Unlike the standard QR system where students scan a projector/screen, volunteers display **rotating QR codes on their personal devices** that students scan to mark attendance.

**Key Design Points:**
- **Only volunteers show QR** in volunteer mode (president does not show QR)
- **Fixed 10-second rotation** (not configurable) for optimal security/usability
- **Offline-capable**: QR keeps rotating locally without network; validation happens when student scans
- **Frontend-generated**: TOTP-style HMAC tokens minimize API traffic

**Key Innovation:** Frontend-generated rotating QR codes using TOTP-style HMAC tokens — minimizes API traffic and works with intermittent connectivity.

---

## 🎯 Use Cases

| Scenario | Why Volunteer Mode? |
|----------|---------------------|
| **Food/Swag Distribution** | Ensure each student gets only ONE item. Track who distributed to whom. |
| **Physical Entry Control** | Room capacity limits. Volunteer at door verifies registered students. |
| **Competition Check-in** | Verify participants before they compete. |
| **Multi-door Events** | Large venue with multiple entry points, each staffed by a volunteer. |
| **Accountability Trail** | Trace which volunteer verified which student for auditing. |

---

## ✅ Locked Design Decisions

| Decision | Choice | Rationale |
|----------|--------|-----------|
| Who can volunteer? | Any student (assigned by president per session) | Flexibility. Different sessions may have different volunteers. |
| Scanning direction | Student scans volunteer's QR | Fast, low friction, scales well |
| QR distribution | One rotating QR per volunteer | Track individual volunteer performance |
| Rotation interval | **Fixed 10 seconds** (not configurable) | Simplicity. 10s is optimal balance between security and usability. |
| Who shows QR in volunteer mode? | **Only volunteers** (president does NOT show QR) | Clear separation. President manages, volunteers execute. |
| Mode flexibility | Per-window | President can mix modes (Window 1 = static, Window 2 = volunteer) |
| Secret key lifetime | New key each time volunteer starts shift | Security. Prevents key reuse across events. |
| Multiple sessions | Allowed (if session times don't overlap) | Natural constraint based on physics |
| Volunteer stats | Yes, post-event summary | President sees "Volunteer A verified 45 students" after event |
| Phone dies mid-event | Re-authenticate on new device | Fetch new secret, continue working |
| Real-time dashboard | Volunteer sees their own scans only | Keeps it simple. President gets summary later. |

---

## 🏗️ Architecture Overview

### Token Generation Strategy: Frontend TOTP

```
┌─────────────────────────────────────────────────────────────────┐
│                    FRONTEND-GENERATED TOKENS                     │
├─────────────────────────────────────────────────────────────────┤
│                                                                  │
│  1. Volunteer starts shift → Backend sends secret_key (once)    │
│  2. Frontend generates QR locally every 10 seconds              │
│  3. Student scans QR → Backend validates HMAC                   │
│                                                                  │
│  Benefits:                                                       │
│  ✓ Minimal API calls (no polling for QR refresh)                │
│  ✓ Works offline (QR keeps rotating without network)            │
│  ✓ Low server load                                              │
│  ✓ Instant rotation (no network latency)                        │
│                                                                  │
└─────────────────────────────────────────────────────────────────┘
```

### System Flow Diagram

```
┌──────────────┐     ┌──────────────┐     ┌──────────────┐     ┌──────────────┐
│   PRESIDENT  │     │  VOLUNTEER   │     │   STUDENT    │     │   BACKEND    │
└──────┬───────┘     └──────┬───────┘     └──────┬───────┘     └──────┬───────┘
       │                    │                    │                    │
       │ 1. Assign volunteers                    │                    │
       │ POST /sessions/{id}/volunteers          │                    │
       │────────────────────────────────────────────────────────────>│
       │                    │                    │                    │
       │                    │ 2. Start shift     │                    │
       │                    │ GET /volunteer/start                   │
       │                    │───────────────────────────────────────>│
       │                    │                    │                    │
       │                    │ { secret_key, windows, config }        │
       │                    │<───────────────────────────────────────│
       │                    │                    │                    │
       │                    │ 3. Generate QR locally (every 10s)     │
       │                    │ token = HMAC(secret, volunteer:window:interval)
       │                    │                    │                    │
       │                    │    ┌─────────┐     │                    │
       │                    │    │ QR CODE │     │                    │
       │                    │    └─────────┘     │                    │
       │                    │         │          │                    │
       │                    │         │ 4. Scan  │                    │
       │                    │         │<─────────│                    │
       │                    │                    │                    │
       │                    │                    │ 5. POST /attendance/mark
       │                    │                    │ { token, window, volunteer }
       │                    │                    │───────────────────>│
       │                    │                    │                    │
       │                    │                    │ 6. Validate HMAC   │
       │                    │                    │    Record attendance
       │                    │                    │    Notify volunteer│
       │                    │                    │                    │
       │                    │ 7. Push: "John Doe checked in"         │
       │                    │<───────────────────────────────────────│
       │                    │                    │                    │
       │                    │                    │ 8. "Attendance OK!"│
       │                    │                    │<───────────────────│
       │                    │                    │                    │
```

---

## 📊 Data Model

### New Table: `session_volunteers`

```sql
CREATE TABLE session_volunteers (
    id SERIAL PRIMARY KEY,
    
    -- Relationships (per-session, not per-activity)
    session_id INTEGER NOT NULL REFERENCES activity_sessions(id) ON DELETE CASCADE,
    student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
    assigned_by_user_id INTEGER NOT NULL REFERENCES users(id),
    
    -- Shift Management
    secret_key VARCHAR(64),           -- HMAC secret (generated on shift start)
    shift_started_at TIMESTAMPTZ,     -- When volunteer started current shift
    shift_device_info TEXT,           -- Device fingerprint for current shift
    
    -- Status
    is_active BOOLEAN DEFAULT TRUE,   -- Can be deactivated by president
    
    -- Timestamps
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW(),
    
    -- Constraints
    UNIQUE(session_id, student_id)    -- One assignment per student per session
);

-- Indexes
CREATE INDEX idx_volunteer_session ON session_volunteers(session_id);
CREATE INDEX idx_volunteer_student ON session_volunteers(student_id);
CREATE INDEX idx_volunteer_active ON session_volunteers(session_id, is_active);
```

### Modified Table: `attendance_windows`

Add new attendance mode:

```sql
-- Add to existing AttendanceMode enum
ALTER TYPE attendance_mode ADD VALUE 'VOLUNTEER';

-- Existing modes: STATIC_QR
-- New mode: VOLUNTEER
```

### Modified Table: `attendance_checks`

Add volunteer tracking:

```sql
ALTER TABLE attendance_checks ADD COLUMN verified_by_student_id INTEGER REFERENCES students(id);
ALTER TABLE attendance_checks ADD COLUMN verification_mode VARCHAR(20) DEFAULT 'SELF_SCAN';
-- verification_mode: 'SELF_SCAN' | 'VOLUNTEER_VERIFIED'

CREATE INDEX idx_attendance_verified_by ON attendance_checks(verified_by_student_id);
```

### New Table: `volunteer_scan_logs` (For Analytics)

```sql
CREATE TABLE volunteer_scan_logs (
    id SERIAL PRIMARY KEY,
    
    -- Relationships
    session_volunteer_id INTEGER NOT NULL REFERENCES session_volunteers(id),
    attendance_check_id INTEGER NOT NULL REFERENCES attendance_checks(id),
    window_id INTEGER NOT NULL REFERENCES attendance_windows(id),
    
    -- Scan Details
    scanned_student_id INTEGER NOT NULL REFERENCES students(id),
    scanned_at TIMESTAMPTZ DEFAULT NOW(),
    
    -- For debugging
    token_interval INTEGER,           -- Which TOTP interval was used
    
    -- Indexes built-in via foreign keys
    UNIQUE(attendance_check_id)       -- One log per attendance check
);

-- For volunteer stats queries
CREATE INDEX idx_volunteer_scans_volunteer ON volunteer_scan_logs(session_volunteer_id);
CREATE INDEX idx_volunteer_scans_window ON volunteer_scan_logs(window_id);
```

---

## 🔐 Token Generation & Validation

### Frontend: Token Generation (JavaScript/Dart)

```javascript
// Fixed rotation interval - not configurable
const ROTATION_INTERVAL_SECONDS = 10;

/**
 * Generate a rotating QR token for volunteer attendance.
 * Uses HMAC-SHA256 with time-based intervals (TOTP-style).
 * 
 * Rotation is fixed at 10 seconds for security/usability balance.
 * QR keeps rotating locally even without network - validation happens when student scans.
 * 
 * @param {string} secretKey - 64-char secret from backend
 * @param {number} volunteerId - Volunteer's student ID
 * @param {number} windowId - Attendance window ID
 * @returns {object} QR data object
 */
function generateVolunteerQRData(secretKey, volunteerId, windowId) {
    // Calculate current interval (fixed 10-second rotation)
    const nowSeconds = Math.floor(Date.now() / 1000);
    const interval = Math.floor(nowSeconds / ROTATION_INTERVAL_SECONDS);
    
    // Build payload for HMAC
    const payload = `${volunteerId}:${windowId}:${interval}`;
    
    // Generate HMAC-SHA256 token
    const token = hmacSHA256(secretKey, payload).substring(0, 16);
    
    return {
        t: "v",              // type: volunteer
        w: windowId,         // window_id
        v: volunteerId,      // volunteer_id
        k: token,            // HMAC token (16 chars)
        ts: nowSeconds       // timestamp (for debugging)
    };
}

// Convert to QR string (URL format)
function buildQRUrl(qrData) {
    return `https://cams.edu/a?t=${qrData.t}&w=${qrData.w}&v=${qrData.v}&k=${qrData.k}`;
}
```

### Backend: Token Validation (Python)

```python
import hmac
import hashlib
import time
from typing import Optional

ROTATION_INTERVAL_SECONDS = 10
GRACE_INTERVALS = 1  # Accept previous interval for grace period


def generate_expected_token(
    secret_key: str, 
    volunteer_id: int, 
    window_id: int, 
    interval: int
) -> str:
    """Generate expected HMAC token for a given interval."""
    payload = f"{volunteer_id}:{window_id}:{interval}"
    token = hmac.new(
        secret_key.encode(),
        payload.encode(),
        hashlib.sha256
    ).hexdigest()[:16]
    return token


async def validate_volunteer_token(
    session: AsyncSession,
    window_id: int,
    volunteer_id: int,
    provided_token: str
) -> SessionVolunteer:
    """
    Validate a volunteer QR token.
    
    Checks current interval and previous interval (grace period).
    
    Raises:
        ValidationError: If token is invalid
        NotFoundError: If volunteer assignment not found
    """
    # 1. Get the window to find its session
    window = await session.get(AttendanceWindow, window_id)
    if not window:
        raise NotFoundError("Window not found")
    
    # 2. Get volunteer assignment for this session
    stmt = select(SessionVolunteer).where(
        SessionVolunteer.session_id == window.session_id,
        SessionVolunteer.student_id == volunteer_id,
        SessionVolunteer.is_active == True,
        SessionVolunteer.secret_key.isnot(None),  # Must have active shift
    )
    result = await session.exec(stmt)
    volunteer = result.first()
    
    if not volunteer:
        raise NotFoundError("Volunteer not found or not on active shift for this session")
    
    # 3. Validate HMAC token
    now_seconds = int(time.time())
    current_interval = now_seconds // ROTATION_INTERVAL_SECONDS
    
    # Check current and previous intervals
    for offset in range(GRACE_INTERVALS + 1):
        interval = current_interval - offset
        expected_token = generate_expected_token(
            volunteer.secret_key,
            volunteer_id,
            window_id,
            interval
        )
        if hmac.compare_digest(provided_token, expected_token):
            return volunteer
    
    raise ValidationError("Invalid or expired QR code. Please try again.")
```

---

## 🛤️ API Endpoints

### President Endpoints

#### Assign Volunteers
```
POST /sessions/{session_id}/volunteers
Authorization: Bearer <president_token>

Request:
{
    "student_ids": [101, 102, 103]
}

Response: 201 Created
{
    "message": "3 volunteers assigned",
    "session_id": 456,
    "volunteers": [
        { "student_id": 101, "name": "Alice Smith", "volunteer_id": 1 },
        { "student_id": 102, "name": "Bob Jones", "volunteer_id": 2 },
        { "student_id": 103, "name": "Carol White", "volunteer_id": 3 }
    ]
}
```

#### List Volunteers
```
GET /sessions/{session_id}/volunteers
Authorization: Bearer <president_token>

Response: 200 OK
{
    "session_id": 456,
    "session_number": 1,
    "activity_title": "Tech Conference 2026",
    "volunteers": [
        {
            "volunteer_id": 1,
            "student_id": 101,
            "name": "Alice Smith",
            "is_active": true,
            "is_on_shift": true,
            "shift_started_at": "2026-02-01T14:00:00Z",
            "total_scans": 45
        },
        ...
    ]
}
```

#### Remove Volunteer
```
DELETE /sessions/{session_id}/volunteers/{student_id}
Authorization: Bearer <president_token>

Response: 200 OK
{ "message": "Volunteer removed" }
```

#### Get Volunteer Stats (Post-Session)
```
GET /sessions/{session_id}/volunteers/stats
Authorization: Bearer <president_token>

Response: 200 OK
{
    "session_id": 456,
    "session_number": 1,
    "activity_title": "Tech Conference 2026",
    "total_volunteer_scans": 87,
    "volunteers": [
        {
            "student_id": 101,
            "name": "Alice Smith",
            "scans_count": 45,
            "first_scan_at": "2026-02-01T14:02:33Z",
            "last_scan_at": "2026-02-01T15:45:12Z",
            "windows_worked": [1, 2]
        },
        {
            "student_id": 102,
            "name": "Bob Jones",
            "scans_count": 42,
            ...
        }
    ]
}
```

#### Get Activity-wide Volunteer Summary
```
GET /activities/{activity_id}/volunteers/summary
Authorization: Bearer <president_token>

Response: 200 OK
{
    "activity_id": 123,
    "activity_title": "Tech Conference 2026",
    "sessions": [
        {
            "session_id": 456,
            "session_number": 1,
            "volunteer_count": 3,
            "total_scans": 87
        },
        {
            "session_id": 457,
            "session_number": 2,
            "volunteer_count": 2,
            "total_scans": 65
        }
    ],
    "total_volunteer_scans": 152
}
```

---

### Volunteer Endpoints

#### Start Shift
```
GET /sessions/{session_id}/volunteer/start
Authorization: Bearer <volunteer_student_token>

Response: 200 OK
{
    "assignment_id": 1,
    "student_id": 101,
    "secret_key": "xK9mN2pQrS3tU4vW5xY6zA7bC8dE9fG0hI1jK2lM3nO4pQ5rS6tU7vW8xY9zA0bC",
    "session_id": 456,
    "session_number": 1,
    "activity_title": "Tech Conference 2026",
    "active_windows": [
        {
            "id": 789,
            "window_number": 1,
            "opens_at": "2026-02-01T14:00:00Z",
            "closes_at": "2026-02-01T16:00:00Z"
        }
    ]
}
```

#### End Shift
```
POST /sessions/{session_id}/volunteer/end
Authorization: Bearer <volunteer_student_token>

Response: 200 OK
{
    "message": "Shift ended",
    "stats": {
        "duration_minutes": 120,
        "total_scans": 45
    }
}
```

#### Get My Scans (Live Updates)
```
GET /sessions/{session_id}/volunteer/scans?window_id=<window_id>&since=<timestamp>
Authorization: Bearer <volunteer_student_token>

Response: 200 OK
{
    "scans": [
        {
            "student_name": "John Doe",
            "university_student_id": "STU-2023-0042",
            "scanned_at": "2026-02-01T14:02:33Z",
            "window_number": 1
        },
        ...
    ],
    "total_count": 45
}
```

---

### Student Endpoints (Scanning)

#### Mark Attendance via Volunteer QR
```
POST /attendance/mark
Authorization: Bearer <student_token>

Request:
{
    "type": "volunteer",
    "window_id": 456,
    "volunteer_id": 101,
    "token": "a1b2c3d4e5f6g7h8"
}

Response: 200 OK
{
    "message": "Attendance recorded!",
    "attendance_check_id": 789,
    "session_number": 1,
    "window_number": 1,
    "verified_by": "Alice Smith"
}

Errors:
- 400: Invalid or expired QR code
- 403: Not registered for this activity
- 409: Already marked attendance for this window
```

---

## 📱 Frontend UI Specifications

### Volunteer QR Display Screen

```
┌─────────────────────────────────────────┐
│  ← Back                    Tech Conf    │
├─────────────────────────────────────────┤
│                                         │
│         🎫 Your Volunteer QR            │
│                                         │
│    ┌───────────────────────────────┐    │
│    │                               │    │
│    │                               │    │
│    │         [QR CODE]             │    │
│    │                               │    │
│    │                               │    │
│    └───────────────────────────────┘    │
│                                         │
│       ⏱️ Refreshes in: 7 seconds        │
│                                         │
│    Window 1 • Closes at 4:00 PM         │
│                                         │
├─────────────────────────────────────────┤
│                                         │
│  📋 Recent Check-ins                    │
│                                         │
│  ┌─────────────────────────────────┐    │
│  │ ✅ John Doe          2:02 PM    │    │
│  │ ✅ Jane Smith        2:01 PM    │    │
│  │ ✅ Bob Wilson        2:01 PM    │    │
│  │ ✅ Alice Brown       2:00 PM    │    │
│  └─────────────────────────────────┘    │
│                                         │
│  Total: 23 students checked in          │
│                                         │
├─────────────────────────────────────────┤
│        [ End Shift ]                    │
└─────────────────────────────────────────┘
```

### President: Assign Volunteers Screen (Per Session)

```
┌─────────────────────────────────────────┐
│  ← Session 1 Settings                   │
├─────────────────────────────────────────┤
│                                         │
│  👥 Manage Volunteers for Session 1     │
│                                         │
│  ┌─────────────────────────────────┐    │
│  │ 🔍 Search by Student ID...      │    │
│  └─────────────────────────────────┘    │
│                                         │
│  Assigned Volunteers (3)                │
│                                         │
│  ┌─────────────────────────────────┐    │
│  │ 👤 Alice Smith                  │    │
│  │    STU-2023-0042                │    │
│  │    🟢 On Shift • 45 scans       │    │
│  │                         [Remove]│    │
│  ├─────────────────────────────────┤    │
│  │ 👤 Bob Jones                    │    │
│  │    STU-2023-0108                │    │
│  │    ⚪ Not started               │    │
│  │                         [Remove]│    │
│  ├─────────────────────────────────┤    │
│  │ 👤 Carol White                  │    │
│  │    STU-2023-0215                │    │
│  │    🟢 On Shift • 38 scans       │    │
│  │                         [Remove]│    │
│  └─────────────────────────────────┘    │
│                                         │
│        [ + Add Volunteer ]              │
│                                         │
│  ─────────────────────────────────────  │
│  📅 Switch Session:                     │
│  [Session 1 ▼] [Session 2] [Session 3]  │
│                                         │
└─────────────────────────────────────────┘
```

---

## 🔒 Security Considerations

### 1. Secret Key Management

| Aspect | Implementation |
|--------|----------------|
| Generation | 64-character cryptographically random string |
| Lifetime | New key generated on each shift start |
| Storage | Backend DB only; sent to frontend once per shift |
| Revocation | Clear secret_key when volunteer ends shift or is removed |

### 2. Clock Synchronization

| Issue | Mitigation |
|-------|------------|
| Volunteer phone clock drift | Accept ±1 interval (±10 seconds grace) |
| Extreme drift (>30s) | Return error with time sync hint |
| Server time | Use UTC everywhere |

### 3. Fraud Prevention

| Threat | Mitigation |
|--------|------------|
| Volunteer shares screenshot | Rotating QR (10s) makes screenshots useless quickly |
| Volunteer collusion | Audit trail tracks who verified whom |
| Multiple devices | New shift invalidates old secret_key |
| Replay attacks | HMAC includes timestamp interval |

### 4. Rate Limiting

| Endpoint | Limit |
|----------|-------|
| Start shift | 3 per minute per student |
| Mark attendance (failed) | 5 per minute per student |
| Get scans | 60 per minute per volunteer |

---

## 📈 Analytics & Reporting

### Post-Event Volunteer Report

President can access after event:

```json
{
    "activity_id": 123,
    "activity_title": "Tech Conference 2026",
    "event_date": "2026-02-01",
    "summary": {
        "total_sessions": 3,
        "total_volunteers": 8,
        "total_volunteer_verified_attendance": 234,
        "total_self_scan_attendance": 150,
        "volunteer_mode_percentage": 61
    },
    "by_session": [
        {
            "session_id": 456,
            "session_number": 1,
            "volunteers": [
                {
                    "name": "Alice Smith",
                    "student_id": 101,
                    "scans": 45,
                    "shift_duration_minutes": 120,
                    "efficiency": "23 scans/hour"
                },
                {
                    "name": "Bob Jones",
                    "student_id": 102,
                    "scans": 42,
                    "shift_duration_minutes": 120,
                    "efficiency": "21 scans/hour"
                }
            ]
        },
        {
            "session_id": 457,
            "session_number": 2,
            "volunteers": [
                {
                    "name": "Carol White",
                    "student_id": 103,
                    "scans": 55,
                    "shift_duration_minutes": 90,
                    "efficiency": "37 scans/hour"
                }
            ]
        }
    ],
    "by_window": [
        {
            "window_number": 1,
            "session_number": 1,
            "mode": "VOLUNTEER",
            "total_scans": 87,
            "by_volunteer": { "Alice": 45, "Bob": 42 }
        }
    ]
}
```

---

## 🚦 Implementation Phases

### Phase 1: Core Volunteer Mode ✅
- [x] Database migrations (session_volunteers, attendance_checks updates)
- [x] President: Assign/remove volunteers endpoints
- [x] Volunteer: Start/end shift endpoints
- [x] Frontend: QR generation with HMAC
- [x] Backend: Token validation
- [x] Student: Scan volunteer QR and mark attendance

### Phase 2: Live Feedback ✅
- [x] Volunteer: See recent scans (polling with `server_time` for efficient 3s polling)
- [x] Shift status indicators (`GET /{session_id}/volunteer/status`)

### Phase 3: Analytics ✅
- [x] Volunteer scan logs table (implemented in Phase 1)
- [x] President: Volunteer stats endpoint (`GET /sessions/{id}/volunteers/stats`)
- [x] Activity-wide volunteer summary (`GET /activities/{id}/volunteers/summary`)
- [ ] ~~Export to CSV~~ (deferred - not necessary)

### Phase 4: Polish ✅
- [x] Time sync warnings (`POST /sessions/{id}/volunteer/time-check` + `check_time_sync()`)
- [x] Better error messages (structured `details` with `error_code`, `hint`, `server_time`)
- [x] Device fingerprinting warnings (logged on shift start, warning in response)
- [ ] ~~Offline resilience~~ (frontend-only concern - queue scans client-side)

---

## 🔗 Dependencies

### Existing Components Used
- Authentication system (JWT tokens)
- Activity/Session/Window models
- AttendanceCheck model
- Student model
- Existing attendance service (extended, not replaced)

### New Dependencies
- HMAC library (Python: `hmac` built-in)
- Frontend HMAC library (JavaScript: `crypto-js` or Web Crypto API)
- QR code generation library (frontend already has this)

---

## ❓ Open Questions (Resolved)

| Question | Decision |
|----------|----------|
| Who can volunteer? | Any student, assigned by president per session |
| Scanning direction? | Student → Volunteer's QR |
| QR per volunteer or station? | Per volunteer (individual tracking) |
| Secret key lifetime? | New key per shift start |
| Multiple sessions? | Yes, if session times don't overlap |
| Volunteer stats? | Yes, post-event summary |
| Rotation interval? | **Fixed 10 seconds** (not configurable) |
| Who shows QR in volunteer mode? | **Only volunteers** (president does NOT show QR) |
| Phone dies? | Re-authenticate on new device (new secret) |
| Real-time dashboard? | Volunteer sees own scans only |
| Per-window or per-session? | Per-window (can mix modes) |
| Offline behavior? | QR keeps rotating locally; validation happens when student scans |

---

## 📝 Notes for Implementation

1. **Don't break existing flows**: Volunteer mode is an ADDITION to existing QR modes, not a replacement. All existing static/rotating QR logic should continue working.

2. **Graceful degradation**: If volunteer mode has issues, president can always create a static QR window as backup.

3. **Frontend-first token generation**: The key insight is that we shift QR generation to the frontend, reducing backend load. Backend only validates.

4. **Audit everything**: Log all volunteer scans for post-event analysis and fraud detection.

5. **Simple first**: Start with basic implementation, add polish (notifications, analytics) in later phases.

---

## 📚 Related Documents

- [Attendance System Overview](../features/attendance.md)
- [Attendance Evolution Roadmap](../roadmap/ATTENDANCE_EVOLUTION.md)
- [QR Code System Design](../../cursor_qr_code_system_design_and_implic.md)
- [Attendance API Reference](../api/attendance.md)

---

*Design locked: February 1, 2026*
