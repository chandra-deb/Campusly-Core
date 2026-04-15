# Attendance Window Guardrails & Validation

## Overview
Enhanced the attendance window creation system with strict guardrails to prevent presidents from creating QR windows outside the session's time boundaries. All validation errors now provide meaningful, actionable error messages.

---

## 🛡️ Guardrails Implemented

### 1. **Session Time Boundary Enforcement**

Presidents **cannot** create attendance windows that extend outside the session's `start_time` and `end_time`.

#### For **Live Windows**:
```python
# ❌ Current time is before session start
if opens_at < activity_session.start_time:
    raise ValidationError(
        f"Cannot create live window. Current time ({opens_at.strftime('%H:%M:%S')}) "
        f"is before session start time ({activity_session.start_time.strftime('%H:%M:%S')}). "
        f"Window must start during session hours."
    )

# ❌ Window would close after session ends
if closes_at > activity_session.end_time:
    raise ValidationError(
        f"Cannot create live window. Closing time would be {closes_at.strftime('%H:%M:%S')}, "
        f"which exceeds session end time ({activity_session.end_time.strftime('%H:%M:%S')}). "
        f"Please use a shorter duration ({max_minutes_available} minutes max)."
    )
```

#### For **Scheduled Windows**:
```python
# ❌ Window opens before session start
if opens_at < activity_session.start_time:
    raise ValidationError(
        f"Window cannot open before session start. "
        f"Requested: {opens_at.strftime('%H:%M:%S')}, "
        f"Session starts at: {activity_session.start_time.strftime('%H:%M:%S')}."
    )

# ❌ Window closes after session end
if closes_at > activity_session.end_time:
    raise ValidationError(
        f"Window cannot close after session end. "
        f"Requested: {closes_at.strftime('%H:%M:%S')}, "
        f"Session ends at: {activity_session.end_time.strftime('%H:%M:%S')}."
    )
```

---

## 📊 Example Scenarios

### Session: 09:00 AM - 05:00 PM (9 hours)

#### ✅ Valid Windows
- 09:00 AM - 09:30 AM (within bounds)
- 02:00 PM - 02:30 PM (fully contained)
- 04:30 PM - 05:00 PM (up to end time)
- Live: 2:45 PM, duration 15 min → closes at 3:00 PM ✓

#### ❌ Invalid Windows
- 08:30 AM - 09:15 AM (starts before session)
- 04:45 PM - 05:30 PM (ends after session)
- Live: 4:50 PM, duration 30 min → would close at 5:20 PM ✗
- Live: 8:55 AM (before session start) ✗

---

## 🎯 Error Response Examples

### Scenario 1: Live Window Too Late

**Request**:
```json
{
  "is_live": true,
  "duration_minutes": 30
}
```

**Current time**: 04:50 PM  
**Session**: 09:00 AM - 05:00 PM

**Response (400 Bad Request)**:
```json
{
  "detail": {
    "error": "ValidationError",
    "message": "Cannot create live window. Closing time would be 17:20:00, which exceeds session end time (17:00:00). Please use a shorter duration (10 minutes max)."
  }
}
```

---

### Scenario 2: Scheduled Window Outside Bounds

**Request**:
```json
{
  "is_live": false,
  "opens_at": "2026-02-15T08:30:00Z",
  "closes_at": "2026-02-15T09:30:00Z"
}
```

**Session**: 09:00 AM - 05:00 PM (UTC)

**Response (400 Bad Request)**:
```json
{
  "detail": {
    "error": "ValidationError",
    "message": "Window cannot open before session start. Requested: 08:30:00, Session starts at: 09:00:00."
  }
}
```

---

### Scenario 3: Window Closes After Session

**Request**:
```json
{
  "is_live": false,
  "opens_at": "2026-02-15T16:30:00Z",
  "closes_at": "2026-02-15T17:30:00Z"
}
```

**Session**: 09:00 AM - 05:00 PM (UTC)

**Response (400 Bad Request)**:
```json
{
  "detail": {
    "error": "ValidationError",
    "message": "Window cannot close after session end. Requested: 17:30:00, Session ends at: 17:00:00."
  }
}
```

---

## 📝 Implementation Details

### Files Modified

1. **[app/services/attendance_service.py](../../app/services/attendance_service.py#L192-L290)**
   - Enhanced `create_window()` with session boundary validation
   - Added meaningful error messages with formatted timestamps
   - Separate validation paths for live and scheduled windows
   - Helpful suggestions (e.g., max available duration)

2. **[app/api/endpoints/attendance.py](../../app/api/endpoints/attendance.py#L43-L94)**
   - Updated endpoint documentation with guardrails
   - Added HTTP response descriptions (400, 409)
   - Added example valid/invalid scenarios in docstring
   - Added 🛡️ guardrails section in OpenAPI docs

### Validation Order (Service Layer)

1. Fetch session → `NotFoundError` if not found
2. Determine window times (live vs scheduled)
3. Basic timing validation (closes after opens)
4. **Session date validation** (must match session_date)
5. **Session time boundary validation** ← **NEW GUARDRAIL**
6. Duration limit validation (max 24 hours)
7. Overlapping window check

---

## 🔍 Testing the Guardrails

### Test Case 1: Live Window Within Bounds ✅
```bash
curl -X POST /api/attendance/sessions/1/windows \
  -H "Authorization: Bearer $TOKEN" \
  -d '{
    "is_live": true,
    "duration_minutes": 10,
    "attendance_mode": "STATIC_QR"
  }'
# Should succeed
```

### Test Case 2: Live Window Too Late ❌
```bash
# (Make request when it's 4:50 PM during session 9 AM - 5 PM)
curl -X POST /api/attendance/sessions/1/windows \
  -H "Authorization: Bearer $TOKEN" \
  -d '{
    "is_live": true,
    "duration_minutes": 30,
    "attendance_mode": "STATIC_QR"
  }'
# Should return 400: "Closing time would be 17:20:00, exceeds session end time (17:00:00)"
```

### Test Case 3: Scheduled Window Outside Bounds ❌
```bash
curl -X POST /api/attendance/sessions/1/windows \
  -H "Authorization: Bearer $TOKEN" \
  -d '{
    "is_live": false,
    "opens_at": "2026-02-15T08:30:00Z",
    "closes_at": "2026-02-15T09:15:00Z",
    "attendance_mode": "STATIC_QR"
  }'
# Should return 400: "Window cannot open before session start. Requested: 08:30:00, Session starts at: 09:00:00"
```

---

## 🎓 Architectural Notes

### Why This Matters (Senior Engineer Perspective)

1. **Data Integrity**: Prevents orphaned windows that don't align with session boundaries
2. **User Experience**: Prevents confusion where presidents accidentally create windows at wrong times
3. **Business Logic**: Ensures attendance can only be recorded during actual session hours
4. **Audit Trail**: Clear error messages make debugging and support easier
5. **API Contract**: OpenAPI docs now clearly show what's valid/invalid

### Error Message Design

Each error message includes:
- **What failed**: "Window cannot open before session start"
- **What was requested**: `Requested: 08:30:00`
- **What's allowed**: `Session starts at: 09:00:00`
- **Helpful suggestion** (for live): "Please use a shorter duration (10 minutes max)"

This prevents back-and-forth error cycles with the API.

---

## 🚀 Future Enhancements

1. **Bulk Window Creation**: Create multiple windows across days with automatic time adjustment
2. **Timezone Handling**: Ensure all times are converted to session's timezone for clarity
3. **Window Templates**: Presidents can save window patterns (e.g., "2 windows per session, 15 min each")
4. **Capacity Planning**: Alert if session is too short for planned number of windows

---

## 📞 Related Documentation

- [Attendance System Design](ATTENDANCE_SYSTEM_UPDATES.md)
- [Activity Session Model](../../app/models/activity_session.py)
- [Attendance Service](../../app/services/attendance_service.py)
- [Attendance Endpoints](../../app/api/endpoints/attendance.py)
