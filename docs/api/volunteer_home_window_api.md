# Volunteer Home Window API - Backend Requirements

> **Feature**: Volunteer QR Quick Access from Home Screen  
> **Endpoint**: `GET /api/me/volunteer-window`  
> **Status**: New Endpoint  
> **Last Updated**: February 5, 2026

---

## 📋 Overview

This endpoint powers the MVP "Volunteer QR" quick action button on the home screen. It checks if the authenticated user is assigned as a volunteer for any active/upcoming attendance window and returns the necessary data to initialize the volunteer shift flow.

**Key Point**: Volunteer is assigned to **SESSION**, not window. Backend must be smart enough to find the appropriate active/upcoming window within that session.

---

## 🔗 Endpoint Details

### Request

```http
GET /api/me/volunteer-window
Authorization: Bearer {jwt_token}
```

**Query Parameters**: None

**Headers**:
| Header | Value | Required |
|--------|-------|----------|
| `Authorization` | `Bearer {jwt_token}` | Yes |
| `Content-Type` | `application/json` | No |

---

## 📤 Response

### Success Response: `200 OK`

**Case 1: User has active volunteer assignment with a LIVE window**

```json
{
  "status": "ready",
  "session_id": 123,
  "student_id": 456,
  "activity_title": "Tech Workshop Session 2",
  "org_name": "Tech Club",
  "session_number": 2,
  "window": {
    "id": 45,
    "starts_at": "2026-02-05T14:00:00Z",
    "ends_at": "2026-02-05T15:00:00Z"
  }
}
```

**Case 2: User has volunteer assignment but window hasn't started yet (UPCOMING)**

```json
{
  "status": "upcoming",
  "session_id": 123,
  "student_id": 456,
  "activity_title": "Tech Workshop Session 2",
  "org_name": "Tech Club",
  "session_number": 2,
  "window": {
    "id": 45,
    "starts_at": "2026-02-05T16:00:00Z",
    "ends_at": "2026-02-05T17:00:00Z"
  },
  "message": "Your shift starts at 4:00 PM"
}
```

**Case 3: User has no volunteer assignments or all windows have ended**

```json
{
  "status": "none",
  "message": "You don't have any volunteer shifts assigned"
}
```

### Error Responses

**`401 Unauthorized`** - Missing or invalid JWT token
```json
{
  "detail": "Not authenticated"
}
```

**`403 Forbidden`** - User account deactivated
```json
{
  "detail": "User account is inactive"
}
```

---

## 🧠 Business Logic

### Window Selection Rules

1. **Find all volunteer assignments** for the authenticated user
   - Check `volunteer_assignments` table where `student_id = current_user_id`

2. **For each assignment, find active sessions**
   - Match `session_id` from assignment
   - Filter by: `session.is_cancelled != true`

3. **For each session, find windows to consider**
   - Get all `attendance_windows` for the session
   - Sort by `starts_at` (ascending)

4. **Select window based on current time**
   - **LIVE window**: `now >= window.starts_at AND now <= window.ends_at`
     - Return status: `"ready"`
   - **UPCOMING window**: `now < window.starts_at` (next window in sequence)
     - Return status: `"upcoming"`
   - **No valid window**: All windows have ended
     - Return status: `"none"`

5. **Return the first matching window** (only one per request)
   - Sequential windows guarantee no conflicts

---

## 📊 Response Field Details

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `status` | `string` | Yes | `"ready"`, `"upcoming"`, or `"none"` |
| `session_id` | `integer` | Yes (if status != "none") | Session ID needed for `/sessions/{id}/volunteer/start` |
| `student_id` | `integer` | Yes (if status != "none") | Student ID for HMAC token generation |
| `activity_title` | `string` | Yes (if status != "none") | Display title for volunteer |
| `org_name` | `string` | Yes (if status != "none") | Organization name for context |
| `session_number` | `integer` | Yes (if status != "none") | Session sequence number |
| `window.id` | `integer` | Yes (if status != "none") | Window ID for HMAC token generation |
| `window.starts_at` | `ISO8601 datetime` | Yes (if status != "none") | Window start time (UTC) |
| `window.ends_at` | `ISO8601 datetime` | Yes (if status != "none") | Window end time (UTC) |
| `message` | `string` | No | User-friendly message (optional for "upcoming" or "none") |

---

## 🔄 Frontend Integration Flow

```
[Home Screen - User Member of Org]
         │
         ├─ Show "Volunteer QR" button in Quick Actions
         │
[User Taps "Volunteer QR"]
         │
  GET /me/volunteer-window
         │
    ┌────┴─────────────────┐
    │                       │
status: "ready"        status: "upcoming"    status: "none"
    │                       │                  │
    ▼                       ▼                  ▼
Navigate to          Show message:        Show message:
VolunteerQRView      "Your shift        "You don't have
(pre-shift page)     starts at 4:00 PM"   any shifts"
    │
    │ User taps "Start Shift"
    ▼
POST /sessions/{session_id}/volunteer/start
    │ Returns: secret_key
    ▼
[Generate HMAC tokens locally using:]
  - student_id (from /me/volunteer-window)
  - window_id (from /me/volunteer-window)
  - secret_key (from /start endpoint)
  - interval (calculated on client)
    │
    ▼
[Display rotating QR + scan feed]
```

---

## 🛡️ Security Considerations

1. **Authorization**: Only return data for authenticated user
   - Verify JWT token is valid
   - Only return assignments for `current_user_id`

2. **Data Privacy**: Don't leak other volunteers' information
   - Only return user's own assignments

3. **Soft Deletes**: Handle cancelled sessions/activities
   - Filter out soft-deleted records
   - Check `is_cancelled` flags

---

## 🧪 Test Cases

### Test Case 1: User with Active Window (Status: Ready)

**Setup**:
- User is assigned to session that has a LIVE window
- Current time is within window time range

**Expected Response**:
```json
{
  "status": "ready",
  "session_id": 123,
  "student_id": 456,
  "activity_title": "Tech Workshop Session 2",
  "org_name": "Tech Club",
  "session_number": 2,
  "window": {
    "id": 45,
    "starts_at": "2026-02-05T14:00:00Z",
    "ends_at": "2026-02-05T15:00:00Z"
  }
}
```

### Test Case 2: User with Upcoming Window (Status: Upcoming)

**Setup**:
- User is assigned to session with a window that hasn't started
- Current time is before window starts_at

**Expected Response**:
```json
{
  "status": "upcoming",
  "session_id": 123,
  "student_id": 456,
  "activity_title": "Tech Workshop Session 3",
  "org_name": "Tech Club",
  "session_number": 3,
  "window": {
    "id": 46,
    "starts_at": "2026-02-05T16:00:00Z",
    "ends_at": "2026-02-05T17:00:00Z"
  },
  "message": "Your shift starts at 4:00 PM"
}
```

### Test Case 3: User with No Assignments (Status: None)

**Setup**:
- User is not assigned as a volunteer to any session

**Expected Response**:
```json
{
  "status": "none",
  "message": "You don't have any volunteer shifts assigned"
}
```

### Test Case 4: User with Multiple Assignments - Return First Active

**Setup**:
- User is assigned to two different sessions
- First session has a LIVE window
- Second session has an UPCOMING window

**Expected Response**: Return the LIVE window only

### Test Case 5: User with Passed Windows Only (Status: None)

**Setup**:
- User is assigned to session
- All windows have ended (current time > window.ends_at)

**Expected Response**:
```json
{
  "status": "none",
  "message": "You don't have any active volunteer shifts right now"
}
```

---

## 📝 Implementation Notes

### Database Queries Needed

```python
# Pseudocode for backend implementation

# 1. Get all volunteer assignments for user
assignments = db.query(VolunteerAssignment).filter(
    VolunteerAssignment.student_id == current_user.id
).all()

# 2. For each assignment, find sessions and windows
for assignment in assignments:
    session = db.query(Session).filter(
        Session.id == assignment.session_id,
        Session.is_cancelled == False
    ).first()
    
    if not session:
        continue
    
    # Get all windows for this session, sorted by time
    windows = db.query(AttendanceWindow).filter(
        AttendanceWindow.session_id == session.id
    ).order_by(AttendanceWindow.starts_at).all()
    
    # Find first LIVE or UPCOMING window
    now = datetime.utcnow()
    
    for window in windows:
        if now >= window.starts_at and now <= window.ends_at:
            # LIVE window found
            return {
                "status": "ready",
                "session_id": session.id,
                "student_id": current_user.student_id,
                ...
            }
    
    for window in windows:
        if now < window.starts_at:
            # UPCOMING window found
            return {
                "status": "upcoming",
                ...
            }

# 3. No valid window found
return {
    "status": "none",
    "message": "You don't have any volunteer shifts assigned"
}
```

### Edge Cases to Handle

1. **Multiple assignments across different orgs**
   - Return the first active/upcoming window found
   - Don't need to handle conflicts (sequential windows guarantee)

2. **Volunteer assigned but session cancelled**
   - Skip that assignment
   - Check next one

3. **Window times in different timezones**
   - Always use UTC for comparison
   - Frontend will format for display

4. **User with no organization membership**
   - Still might have volunteer assignments
   - Check assignments table independently

---

## 🚀 Related Endpoints

This endpoint works with:
- `POST /api/v1/sessions/{id}/volunteer/start` - Existing endpoint to start shift (returns secret_key)
- `POST /api/v1/sessions/{id}/volunteer/end` - Existing endpoint to end shift
- `GET /api/v1/auth/me` - Get current user profile

---

## 💡 Frontend Expectations

The Flutter app expects:
1. **Fast response time** — Called when user taps button
2. **Clear status values** — Only `"ready"`, `"upcoming"`, `"none"`
3. **UTC timestamps** — Will format locally for display
4. **Consistent field names** — Match JSON exactly

---

## 📞 Questions & Notes

- ✅ Window selection should prefer LIVE over UPCOMING
- ✅ Should only return one window per request
- ✅ Backend handles finding the right window; frontend just routes
- ✅ Student ID must be user's actual student ID (not assignment record ID)
