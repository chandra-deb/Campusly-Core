# LDR-0002: Device Binding + App Lock Anti-Cheating System

## Date
2025-11-30

## Status
Accepted

## Context

The CAMS attendance system needed protection against common cheating methods:

**Problems with traditional QR-based attendance:**
1. Students can **screenshot QR codes** and share with friends
2. Students can **share login credentials** and have friends scan for them
3. Students can **scan QR and leave early**
4. Students can **browse other apps** during activities (not paying attention)

**Constraints:**
- Building a Flutter mobile app for Android
- Must be simple enough for students to use
- Must not be overly invasive
- Backend should remain simple

**Alternatives considered:**

| Approach | Pros | Cons |
|----------|------|------|
| Multiple QR windows throughout session | Proves presence at intervals | Complex tracking, can still share codes |
| Location-based verification (GPS) | Proves physical presence | Privacy concerns, GPS spoofing, indoor inaccuracy |
| Biometric verification | Very secure | Expensive, complex, privacy issues |
| Device binding only | Simple | Doesn't prevent leaving early |
| App lock only | Prevents sharing | Doesn't prevent account sharing |

## Decision

Implement a **two-layer protection system**:

### Layer 1: Device Binding at Student Level
- Capture device ID on **first login** (not registration)
- Store `bound_device_id` in the `Student` table
- Student account is permanently locked to ONE physical device
- Only admin can reset device binding

### Layer 2: App Lock Mode During Sessions
- When student checks in to a session, app enters "Activity Mode"
- App monitors if user switches to another app
- If user leaves → violation is logged
- Focus duration is tracked and reported to backend

## Why (Reasoning)

### Why device binding at login (not per-activity registration)?
- **Simpler:** One device field per student, not per registration
- **More secure:** Can't share account at ALL, not just attendance
- **Easier to manage:** Admin resets once, applies everywhere
- **Clear for students:** "Your account = your phone"

### Why capture on first login (not at account creation)?
- More flexible for students
- Allows registration from any device (web, different phone)
- Binding happens when it matters (mobile app usage)

### Why app lock mode?
- **Dramatically simplifies backend:** No need for multiple QR windows
- **Prevents QR sharing:** Can't switch to WhatsApp to send screenshot
- **Proves attention:** Student must stay in app, not just scan and leave
- **Single attendance record:** One check-in, one check-out, done

### Why both layers together?
| Cheating Method | Device Binding | App Lock | Combined |
|-----------------|----------------|----------|----------|
| Share login credentials | ✅ Blocked | - | ✅ |
| Login on friend's phone | ✅ Blocked | - | ✅ |
| Screenshot QR & share | - | ✅ Blocked | ✅ |
| WhatsApp QR code | - | ✅ Blocked | ✅ |
| Leave activity early | - | ✅ Detected | ✅ |
| Browse Instagram during activity | - | ✅ Detected | ✅ |
| Friend scans for you | ✅ Blocked | ✅ Blocked | ✅✅ |

## How (Implementation)

### Data Model Changes

**Student table (device binding):**
```python
class Student(SQLModel, table=True):
    # ... existing fields ...
    
    # Device binding (captured on FIRST login)
    bound_device_id: str | None = None
    device_model: str | None = None  # "Samsung Galaxy S21"
    device_bound_at: datetime | None = None
```

**AttendanceRecord table (simplified):**
```python
class AttendanceRecord(SQLModel, table=True):
    id: int | None
    registration_id: int  # Links to student's registration
    session_id: int
    
    # Timing
    check_in_time: datetime
    check_out_time: datetime | None
    
    # Focus tracking (from app lock)
    status: AttendanceStatus  # checked_in, present, left_early, violated
    focus_duration_seconds: int = 0
    violation_count: int = 0
    first_violation_at: datetime | None = None
```

### API Flow

**1. Login with device binding:**
```
POST /auth/login
{
  "email": "student@uni.edu",
  "password": "...",
  "device_id": "a1b2c3d4",
  "device_model": "Samsung S21"
}

→ First login: Bind device to student
→ Subsequent: Check device matches
→ Mismatch: Reject login
```

**2. Session check-in:**
```
POST /sessions/{session_id}/check-in
→ Create attendance record
→ App enters Activity Mode
```

**3. Violation reporting (when user leaves app):**
```
POST /sessions/{session_id}/violation
{ "left_at": "...", "returned_at": "..." }
```

**4. Session check-out:**
```
POST /sessions/{session_id}/check-out
{ "focus_duration_seconds": 5400, "violation_count": 1 }
```

### Flutter Implementation

```dart
class ActivityModeService {
  void onAppPaused() {
    if (inActivityMode) {
      // User switched apps - violation!
      violationCount++;
      sendViolationToServer();
    }
  }
  
  void onAppResumed() {
    if (hadViolation) {
      showWarning("You left the app. This has been recorded.");
    }
  }
}
```

### Admin Reset Endpoint

```
POST /admin/students/{student_id}/reset-device
→ Clears bound_device_id
→ Logs the action for audit
```

## Consequences

### Positive
- **Very hard to cheat:** Must have YOUR phone AND stay in app
- **Simple backend:** One attendance record per session (no multiple windows)
- **Clear audit trail:** Know exactly who was there and for how long
- **Flexible strictness:** Can configure per-activity (soft/strict mode)
- **Good UX:** Single scan, stay in app, done

### Negative
- **Device changes require admin:** Student needs to contact admin if they get new phone
- **Battery usage:** App must stay in foreground (though minimal impact)
- **Can't use phone during activity:** Legitimate needs (emergency calls) need grace period consideration
- **Not foolproof:** Rooted phones could potentially spoof device ID (but unlikely for students)

### Future Considerations
- **Grace period:** Allow 10-30 second app switches for emergencies
- **Max violations:** Configure how many violations before marking as failed
- **Focus mode levels:** NONE (casual), SOFT (log violations), STRICT (any violation = fail)

## Related

- Existing `AttendanceWindow` and `AttendanceCheck` models may be simplified or removed
- Login service will need device binding logic
- New admin endpoint for device reset
- Flutter app architecture for lifecycle monitoring
