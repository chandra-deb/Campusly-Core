# Topic: Attendance Anti-Cheating Strategies

## Summary

Brainstorming session on how to prevent students from cheating on attendance and ensure engagement during activities. This explores multiple approaches with their pros, cons, and implementation complexity.

---

## The Problem

In a traditional QR-based attendance system, students can cheat in several ways:

| Cheating Method | Description |
|-----------------|-------------|
| **QR Sharing** | Screenshot QR code and send to friends via WhatsApp |
| **Credential Sharing** | Give login to friend, they attend for you |
| **Proxy Attendance** | Friend scans QR on your behalf |
| **Early Leaving** | Scan attendance then leave |
| **Distraction** | Scan attendance but browse social media during activity |

---

## Approaches Explored

### 1. Multiple Random Attendance Windows ⏰

**Concept:** President creates multiple QR windows throughout a session. Students must scan ALL windows to get full attendance.

**Example Flow:**
```
Session: 9:00 AM - 12:00 PM

Window 1: 9:00-9:10 AM   (Check-in)
Window 2: 10:15-10:20 AM (Random mid-check)
Window 3: 11:50-12:00 PM (Check-out)

Student must scan all 3 to get attendance
```

**Data Model:**
```python
class AttendanceWindow(SQLModel, table=True):
    id: int
    session_id: int
    start_time: datetime
    end_time: datetime
    qr_token: str

class AttendanceCheck(SQLModel, table=True):
    id: int
    window_id: int
    registration_id: int
    scanned_at: datetime
```

| Pros | Cons |
|------|------|
| Proves presence at multiple times | Complex tracking logic |
| Easy to understand | Can still share QR codes between windows |
| President controls timing | More work for president |
| Works without special app features | Doesn't prevent phone usage |

**Complexity:** Medium
**Effectiveness:** Medium

---

### 2. App Lock Mode (Focus Mode) 🔒

**Concept:** When student scans attendance, app enters "Activity Mode" that detects if user switches to other apps.

**Implementation (Flutter):**
```dart
class ActivityModeService {
  void onAppPaused() {
    // User switched apps - VIOLATION!
    violationCount++;
    sendViolationToServer();
  }
  
  void onAppResumed() {
    showWarning("You left the app. This was recorded.");
  }
}
```

**Data Model:**
```python
class AttendanceRecord(SQLModel, table=True):
    id: int
    registration_id: int
    session_id: int
    check_in_time: datetime
    check_out_time: datetime | None
    status: AttendanceStatus  # present, left_early, violated
    focus_duration_seconds: int = 0
    violation_count: int = 0
```

| Pros | Cons |
|------|------|
| Prevents QR sharing (can't switch to WhatsApp) | Requires Flutter implementation |
| Tracks real engagement | Battery drain concern |
| Simple backend (one record per session) | Invasive - students may resist |
| Proves attention, not just presence | Can't prevent using second phone |

**Complexity:** Medium (Flutter-heavy)
**Effectiveness:** High

---

### 3. Device Binding (Account Lock) 📱

**Concept:** Student account is locked to ONE physical device. Can't login on any other phone.

**When to Capture:**
- **Option A:** At registration ❌ (too rigid)
- **Option B:** At first login ✅ (flexible, recommended)

**Implementation:**
```python
class Student(SQLModel, table=True):
    # ... existing fields ...
    bound_device_id: str | None = None
    device_model: str | None = None
    device_bound_at: datetime | None = None
```

**Login Flow:**
```
First login → Capture device_id → Bind to student
Subsequent logins → Check device_id matches → Allow/Reject
Different device → REJECT: "Account bound to another device"
```

| Pros | Cons |
|------|------|
| Prevents credential sharing completely | Device change requires admin reset |
| Simple to implement | What if student loses phone? |
| One-time setup | Doesn't prevent leaving early |
| Works for ALL activities (not per-activity) | Rooted phones can spoof (rare) |

**Complexity:** Low
**Effectiveness:** High (for credential sharing)

---

### 4. Periodic Heartbeat Pings 💓

**Concept:** App sends periodic pings to server proving it's active and in foreground.

**Implementation:**
```python
class ActivityHeartbeat(SQLModel, table=True):
    id: int
    registration_id: int
    session_id: int
    timestamp: datetime
    app_foreground: bool
    device_id: str
```

**Scoring:**
```
2-hour session, pings every 5 min = 24 expected pings
Actual pings received: 20
Focus score: 83%
```

| Pros | Cons |
|------|------|
| Continuous presence verification | Network issues = false negatives |
| Quantifiable engagement score | Battery and data usage |
| Works in background | More complex backend |
| Can detect patterns | Doesn't fully prevent distraction |

**Complexity:** Medium-High
**Effectiveness:** Medium

---

### 5. Location-Based Verification 📍

**Concept:** Verify student is physically at the venue using GPS geofencing.

**Implementation:**
```python
class Activity(SQLModel, table=True):
    # ... existing fields ...
    venue_latitude: float
    venue_longitude: float
    venue_radius_meters: int = 100  # Geofence

class LocationCheck(SQLModel, table=True):
    id: int
    registration_id: int
    session_id: int
    latitude: float
    longitude: float
    timestamp: datetime
    within_venue: bool
```

| Pros | Cons |
|------|------|
| Proves physical presence | Privacy concerns |
| Hard to fake location | GPS can be spoofed |
| Works with any phone | Indoor GPS inaccuracy |
| | Battery drain |
| | Students may refuse permission |

**Complexity:** Medium
**Effectiveness:** Medium (due to spoofing and accuracy issues)

---

### 6. Interactive Pop-up Challenges 🎮

**Concept:** Random pop-ups during activity requiring immediate response.

**Types:**
1. **Simple tap:** "Tap to confirm you're here!" (30 sec timeout)
2. **Code entry:** President displays code "7492", students enter it
3. **Simple math:** "What's 7 + 4?"

**Implementation:**
```python
class AttendanceChallenge(SQLModel, table=True):
    id: int
    session_id: int
    challenge_type: str  # "tap", "code", "math"
    challenge_data: str | None  # The code or question
    issued_at: datetime
    expires_at: datetime

class ChallengeResponse(SQLModel, table=True):
    id: int
    challenge_id: int
    registration_id: int
    response: str
    responded_at: datetime
    is_correct: bool
```

| Pros | Cons |
|------|------|
| Proves attention AND presence | Interrupts activity flow |
| President controls timing | Complex to implement |
| Fun/gamified (like Kahoot) | Students may find annoying |
| Can't share answers easily | Requires real-time coordination |

**Complexity:** High
**Effectiveness:** Very High

---

### 7. Biometric Verification 🔐

**Concept:** Use fingerprint or face recognition to verify student identity.

| Pros | Cons |
|------|------|
| Very secure | Privacy nightmare |
| Impossible to fake | Expensive to implement |
| | Requires biometric data storage |
| | Legal/compliance issues |
| | Overkill for university activities |

**Complexity:** Very High
**Effectiveness:** Very High
**Recommendation:** ❌ Not suitable for CAMS

---

## Comparison Matrix

| Approach | Prevents QR Sharing | Prevents Credential Sharing | Prevents Early Leave | Proves Attention | Complexity | Invasiveness |
|----------|---------------------|----------------------------|----------------------|------------------|------------|--------------|
| Multiple Windows | ❌ Partial | ❌ No | ✅ Yes | ❌ No | Medium | Low |
| App Lock | ✅ Yes | ❌ No | ✅ Yes | ✅ Yes | Medium | Medium |
| Device Binding | ❌ No | ✅ Yes | ❌ No | ❌ No | Low | Low |
| Heartbeat | ❌ No | ❌ No | ✅ Yes | ✅ Partial | Medium-High | Medium |
| Location | ❌ No | ❌ No | ✅ Yes | ❌ No | Medium | High |
| Challenges | ✅ Yes | ❌ No | ✅ Yes | ✅ Yes | High | Medium |
| Biometric | ✅ Yes | ✅ Yes | ❌ No | ❌ No | Very High | Very High |

---

## Recommended Combination: Device Binding + App Lock

The brainstorming concluded that combining **Device Binding** and **App Lock** provides the best balance:

```
┌─────────────────────────────────────────┐
│  LAYER 1: Device Binding                │
│  - Account locked to one phone          │
│  - Prevents credential sharing          │
│  - Simple to implement                  │
├─────────────────────────────────────────┤
│  LAYER 2: App Lock Mode                 │
│  - Can't switch apps during session     │
│  - Prevents QR sharing                  │
│  - Tracks focus duration                │
│  - Detects early leaving                │
└─────────────────────────────────────────┘
```

**Result:** Student MUST be physically present with THEIR phone, staying in the app!

See: [LDR-0002: Device Binding + App Lock Anti-Cheating System](../decisions/0002-device-binding-and-app-lock-anti-cheating.md)

---

## Future Enhancements (Optional)

These can be added later if more security is needed:

1. **President-triggered code challenges** - Like Kahoot, for extra engagement verification
2. **Heartbeat as backup** - Secondary verification if app lock fails
3. **Location as optional** - For outdoor activities where it makes sense

---

## Key Insights

### Why App Lock is a Game-Changer
> "If we don't let students switch to other apps while in activity, they can't share QR codes with anyone. This dramatically prevents attendance cheating AND makes the backend simpler."

The realization: Preventing app switching **blocks the sharing mechanism** (WhatsApp, screenshot sharing), not just the result.

### Why Device Binding at Login (Not Per-Activity)
- One device field per student (not per registration)
- More secure (can't share account at ALL)
- Easier to manage (admin resets once)
- Clear for students ("your account = your phone")

### Simplification Benefit
Traditional approach:
```
Multiple windows → Multiple scans → Complex percentage calculation
```

App lock approach:
```
One check-in → Stay in app → One check-out → Done
```

---

## Resources

- Flutter `device_info_plus` package for device ID
- Flutter `WidgetsBindingObserver` for app lifecycle
- Android ID documentation

---

## Date Last Updated
2025-11-30
