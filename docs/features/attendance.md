# Attendance System

## Summary

The attendance system allows presidents to create QR-based attendance windows during activity sessions, and students to mark their attendance by scanning QR codes. Multiple windows per session enable anti-cheating measures.

## Walk-in activities

Choose `WALK_IN` when creating an open-entry activity. An assigned volunteer
can display a rotating QR or verify a student manually during an open
`VOLUNTEER` window. The first verified check-in records the student's
participation in the activity and marks that window. Later check-ins add one
mark per window. A student completes a session by attending every window.
Organizers can review progress throughout the session and see completion
after it ends. See the [walk-in API contract](../decisions/0027-walk-in-attendance.md#frontend-api-contract).

## Problem

Traditional paper-based attendance is:
- Easy to fake (sign for absent friends)
- Time-consuming to process
- Difficult to track for multi-day events
- Hard to verify for scholarship evaluations

## Solution

Digital QR-based attendance with:
- Multiple scan windows per session (anti-cheating)
- Time-bound QR codes that auto-expire
- Advance registration verification for registered-entry activities
- Real-time attendance tracking

---

## User Flows

### President: Creating Attendance Windows

```
1. President opens activity session management
2. Clicks "Create Attendance Window"
3. Sets duration (e.g., 10 minutes)
4. System generates unique QR code
5. President displays QR on projector/screen
6. Students scan within time window
7. President can create additional windows throughout session
8. President can manually close window early if needed
```

### Student: Scanning QR Code

```
1. Student opens phone camera
2. Scans QR code displayed by president
3. QR opens URL: https://cams.edu/scan?token=abc123...
4. If not logged in → redirect to login → back to scan
5. System validates:
   - QR token valid?
   - Student registered for activity?
   - Window still active?
   - Not already scanned?
6. Success → "Attendance recorded!"
7. Student can view progress in app
```

### Student: Viewing Attendance Progress

```
1. Student opens "My Activities"
2. Selects activity
3. Views attendance progress:
   - Session 1: ✅ Complete (3/3 windows)
   - Session 2: ⏳ Partial (2/3 windows)
   - Session 3: ❌ Not attended
4. Can see which windows were scanned and when
```

---

## Technical Details

### Data Model

```
Activity
    └── ActivitySession (one per day)
            └── AttendanceWindow (multiple per session)
                    └── AttendanceCheck (one per student per window)
```

### Key Tables

| Table | Purpose |
|-------|---------|
| `activity_sessions` | Individual days/sessions within activity |
| `attendance_windows` | QR scanning time slots within a session |
| `attendance_checks` | Individual student scan records |

### Session Completion Definition

**IMPORTANT**: A session is considered "complete" when a student has scanned **ALL windows** in that session, not just any single window.

This is critical for anti-cheating:
- Multiple windows per session (check-in, midday, check-out) ensure students actually attended throughout the entire session.
- A student who only shows up briefly to scan once and leaves is NOT considered as having "completed" the session.
- This rule affects student progress display, stamp eligibility calculations, and session attendance reports.

### Window Closing Mechanisms

The system supports **dual closing mechanisms**:

1. **Automatic (time-based)**: Window expires when `NOW > closes_at`
2. **Manual (president-controlled)**: President sets `is_active = false`

Both conditions are checked: `is_active = true AND NOW <= closes_at`

### Validation Order

When a student scans a QR code:

| Step | Check | Error Message |
|------|-------|---------------|
| 1 | QR token exists | "Invalid QR code" |
| 2 | Student registered for activity | "You are not registered for this activity" |
| 3 | Window is active | "This window has been closed" |
| 4 | Current time >= opens_at | "QR code not yet active" |
| 5 | Current time <= closes_at | "QR code has expired" |
| 6 | Not already scanned | "Already scanned this window" |

### QR Code Content

QR codes encode a URL with the token:
```
https://cams.university.edu/scan?token=Abc123XyzSecureToken456
```

Benefits:
- Works on any phone with camera
- No app installation required
- Token validated by backend

---

## Anti-Cheating Measures

### MVP Implementation

| Measure | How It Works |
|---------|--------------|
| Multiple windows | Students must scan at different times during session |
| Time-bound QR | QR expires after configured duration |
| Duplicate prevention | Database unique constraint on (window_id, student_id) |
| Registration check | Only registered students can scan |

### Future Enhancements (Not in MVP)

| Measure | Description |
|---------|-------------|
| Rotating QR codes | QR changes every 30 seconds |
| Verification codes | 3-digit code shown on projector |
| Geolocation | Verify student is at venue |
| Device fingerprinting | Detect shared devices |

---

## API Endpoints

### President Endpoints

| Method | Endpoint | Purpose |
|--------|----------|---------|
| POST | `/sessions/{session_id}/windows` | Create attendance window |
| GET | `/sessions/{session_id}/windows` | List windows for session |
| GET | `/windows/{window_id}` | Get window details + QR |
| POST | `/windows/{window_id}/close` | Close window early |

### Student Endpoints

| Method | Endpoint | Purpose |
|--------|----------|---------|
| GET | `/attendance/check?token=...` | Check attendance eligibility |
| POST | `/attendance/mark` | Mark attendance (after puzzle) |
| POST | `/attendance/scan` | Scan QR code (legacy, deprecated) |
| GET | `/attendance/activities/{id}/progress` | View attendance progress |

---

## Example Scenarios

### Scenario 1: 3-Hour Workshop

```
Activity: "Leadership Workshop"
Session 1: January 20, 9:00 AM - 12:00 PM

President creates windows:
- Window 1: 9:00-9:10 AM (check-in)
- Window 2: 10:30-10:40 AM (midway)
- Window 3: 11:50-12:00 PM (check-out)

Student must scan all 3 to complete session attendance.
```

### Scenario 2: Multi-Day Event

```
Activity: "Hackathon 2025"
- Session 1: Day 1 (3 windows)
- Session 2: Day 2 (3 windows)
- Session 3: Day 3 (2 windows)

Stamp rule: Attend 2 out of 3 days → earn stamp
```

### Scenario 3: Student Arrives Late

```
Window 1: 9:00-9:10 AM - Student misses (arrives 9:15)
Window 2: 10:30-10:40 AM - Student scans ✓
Window 3: 11:50-12:00 PM - Student scans ✓

Result: 2/3 windows scanned for this session
```

---

## Future Considerations

1. **Offline scanning**: Cache tokens for areas with poor connectivity
2. **Bulk attendance**: President marks multiple students at once
3. **Excused absences**: President can excuse missed windows
4. **Attendance reports**: Export attendance data for sessions

