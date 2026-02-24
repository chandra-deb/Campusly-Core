# Session Management API Specification

**Version**: 1.0  
**Last Updated**: February 16, 2026  
**Status**: Production Ready

---

## 📋 Table of Contents

1. [Overview](#overview)
2. [Authentication](#authentication)
3. [Endpoints](#endpoints)
   - [Create Session](#create-session)
   - [Update Session](#update-session)
   - [Delete Session](#delete-session)
   - [Get Activity with Sessions](#get-activity-with-sessions)
4. [Data Models](#data-models)
5. [Error Handling](#error-handling)
6. [Business Rules](#business-rules)
7. [Examples](#examples)

---

## Overview

The Session Management API allows presidents and admins to create, modify, and delete activity sessions. Sessions represent individual days/dates within a multi-day (or single-day) activity.

### Key Concepts

- **Activity**: A container for overall event (e.g., "Annual Conference")
- **Session**: An individual day/date within an activity (e.g., "Day 1: Feb 20", "Day 2: Feb 21")
- **Session Number**: Sequential identifier (1, 2, 3, ...) assigned to each session in order
- **Attendance Windows**: Time-bound periods within a session when students can mark attendance via QR codes

### Business Rules

✅ **Sessions CAN be modified/deleted if** they are in the FUTURE (start_time > current_time)  
❌ **Sessions CANNOT be modified/deleted if** they are LIVE or PAST (start_time ≤ current_time)

---

## Authentication

All session endpoints require JWT authentication.

### Headers
```
Authorization: Bearer <jwt_token>
Content-Type: application/json
```

### Required User Types
- **President** (of the organization that owns the activity)
- **Admin** (University admin)

### Permission Verification
The endpoint automatically verifies:
1. User is authenticated (has valid JWT)
2. User is president/admin of the activity's organization
3. User created the activity (for presidents)

---

## Endpoints

### Create Session

📍 **POST** `/api/activities/{activity_id}/sessions`

Creates a new session for an activity. Sessions can be added to both DRAFT and PUBLISHED activities.

#### Parameters

| Name | Type | Location | Required | Description |
|------|------|----------|----------|-------------|
| `activity_id` | integer | Path | Yes | Activity ID |

#### Request Body

```json
{
  "session_date": "2026-02-20",
  "start_time": "2026-02-20T09:00:00Z",
  "end_time": "2026-02-20T17:00:00Z"
}
```

#### Request Schema

| Field | Type | Required | Constraints | Description |
|-------|------|----------|-------------|-------------|
| `session_date` | date | Yes | Must be within activity's start/end date range | The date this session occurs (YYYY-MM-DD) |
| `start_time` | datetime | Yes | Must be ISO 8601 UTC format | When session starts (UTC timezone) |
| `end_time` | datetime | Yes | Must be >= start_time, ISO 8601 UTC format | When session ends (UTC timezone) |

#### Response

**Status Code**: `201 Created`

```json
{
  "id": 3,
  "activity_id": 1,
  "session_number": 1,
  "session_date": "2026-02-20",
  "start_time": "2026-02-20T09:00:00+00:00",
  "end_time": "2026-02-20T17:00:00+00:00",
  "status": "SCHEDULED",
  "created_at": "2026-02-16T10:30:00+00:00"
}
```

#### Validation Rules

- Session date must fall within activity's start/end date range
- Cannot create duplicate sessions on the same date (one session per date)
- Registration close date must be at least 1 day before earliest session
- Activity must exist

---

### Update Session

📍 **PATCH** `/api/activities/{activity_id}/sessions/{session_id}`

Updates an existing session. Only future sessions (start_time > current_time) can be modified.

#### Parameters

| Name | Type | Location | Required | Description |
|------|------|----------|----------|-------------|
| `activity_id` | integer | Path | Yes | Activity ID |
| `session_id` | integer | Path | Yes | Session ID to update |

#### Request Body

```json
{
  "session_date": "2026-02-20",
  "start_time": "2026-02-20T10:00:00Z",
  "end_time": "2026-02-20T18:00:00Z"
}
```

#### Request Schema

| Field | Type | Required | Constraints | Description |
|-------|------|----------|-------------|-------------|
| `session_date` | date | Yes | Must be within activity's start/end date range | The date this session occurs (YYYY-MM-DD) |
| `start_time` | datetime | Yes | Must be ISO 8601 UTC format | When session starts (UTC timezone) |
| `end_time` | datetime | Yes | Must be >= start_time, ISO 8601 UTC format | When session ends (UTC timezone) |

#### Response

**Status Code**: `200 OK`

```json
{
  "id": 3,
  "activity_id": 1,
  "session_number": 1,
  "session_date": "2026-02-20",
  "start_time": "2026-02-20T10:00:00+00:00",
  "end_time": "2026-02-20T18:00:00+00:00",
  "status": "SCHEDULED",
  "created_at": "2026-02-16T10:30:00+00:00"
}
```

#### Validation Rules

- **Session must be in the future** (start_time > current UTC time)
- Activity must exist
- Session must exist and belong to the specified activity
- New session date must fall within activity's start/end date range
- Cannot create duplicate sessions on the same date (excluding current session)

---

### Delete Session

📍 **DELETE** `/api/activities/{activity_id}/sessions/{session_id}`

Deletes a session from an activity. Only future sessions (start_time > current_time) can be deleted.

#### Parameters

| Name | Type | Location | Required | Description |
|------|------|----------|----------|-------------|
| `activity_id` | integer | Path | Yes | Activity ID |
| `session_id` | integer | Path | Yes | Session ID to delete |

#### Response

**Status Code**: `200 OK`

```json
{
  "session_id": 3,
  "activity_id": 1,
  "status": "deleted",
  "message": "Session 3 deleted successfully"
}
```

#### Validation Rules

- **Session must be in the future** (start_time > current UTC time)
- Activity must exist
- Session must exist and belong to the specified activity

---

### Get Activity with Sessions

📍 **GET** `/api/activities/{activity_id}`

Retrieves complete activity details including all sessions and stamp rules.

#### Parameters

| Name | Type | Location | Required | Description |
|------|------|----------|----------|-------------|
| `activity_id` | integer | Path | Yes | Activity ID |

#### Response

**Status Code**: `200 OK`

```json
{
  "id": 1,
  "org_id": 1,
  "created_by": "user-uuid-123",
  "title": "Annual Conference 2026",
  "description": "Our flagship annual event",
  "location": "Convention Center",
  "category": "CONFERENCE",
  "type": "GENERAL",
  "max_participants": 500,
  "has_waitlist": true,
  "waitlist_max": 100,
  "registration_open": "2026-02-01T00:00:00+00:00",
  "registration_close": "2026-02-19T00:00:00+00:00",
  "start_date": "2026-02-20T00:00:00+00:00",
  "end_date": "2026-02-22T23:59:59+00:00",
  "status": "PUBLISHED",
  "created_at": "2026-02-01T10:00:00+00:00",
  "updated_at": "2026-02-16T10:30:00+00:00",
  "sessions": [
    {
      "id": 1,
      "activity_id": 1,
      "session_number": 1,
      "session_date": "2026-02-20",
      "start_time": "2026-02-20T09:00:00+00:00",
      "end_time": "2026-02-20T17:00:00+00:00",
      "status": "SCHEDULED",
      "created_at": "2026-02-16T10:00:00+00:00"
    },
    {
      "id": 2,
      "activity_id": 1,
      "session_number": 2,
      "session_date": "2026-02-21",
      "start_time": "2026-02-21T09:00:00+00:00",
      "end_time": "2026-02-21T17:00:00+00:00",
      "status": "SCHEDULED",
      "created_at": "2026-02-16T10:00:00+00:00"
    }
  ],
  "stamp_rules": [
    {
      "id": 1,
      "activity_id": 1,
      "rule_type": "ALL_SESSIONS",
      "name": "Perfect Attendance",
      "description": "Attend all sessions",
      "required_sessions": null,
      "from_session_number": null,
      "to_session_number": null,
      "dependent_on_rule_id": null,
      "display_order": 1,
      "created_at": "2026-02-16T10:05:00+00:00"
    }
  ]
}
```

---

## Data Models

### Session Response

```typescript
interface SessionResponse {
  id: number;                    // Unique session ID
  activity_id: number;           // Parent activity ID
  session_number: number;        // Sequential session number (1, 2, 3, ...)
  session_date: string;          // Session date (YYYY-MM-DD)
  start_time: string;            // ISO 8601 UTC datetime
  end_time: string;              // ISO 8601 UTC datetime
  status: "SCHEDULED" | "LIVE" | "COMPLETED" | "CANCELLED";
  created_at: string;            // ISO 8601 UTC datetime
}
```

### Session Create Request

```typescript
interface SessionCreateRequest {
  session_date: string;          // YYYY-MM-DD
  start_time: string;            // ISO 8601 UTC datetime
  end_time: string;              // ISO 8601 UTC datetime
}
```

### Session Update Request

```typescript
interface SessionUpdateRequest {
  session_date: string;          // YYYY-MM-DD
  start_time: string;            // ISO 8601 UTC datetime
  end_time: string;              // ISO 8601 UTC datetime
}
```

### Delete Response

```typescript
interface DeleteResponse {
  session_id: number;
  activity_id: number;
  status: "deleted";
  message: string;
}
```

---

## Error Handling

All errors follow a consistent response format:

```json
{
  "error": "Error Type",
  "message": "Detailed error description",
  "timestamp": "2026-02-16T10:30:00Z"
}
```

### Common Error Codes

| Status | Error Type | Cause | Solution |
|--------|-----------|-------|----------|
| `400` | `ValidationError` | Invalid request data (date out of range, duplicate session, etc.) | Check request payload against constraints |
| `401` | `AuthenticationError` | No valid JWT token | Login and include token in Authorization header |
| `403` | `AuthorizationError` | User doesn't have permission | Must be president/admin of the activity |
| `404` | `NotFoundError` | Activity/session doesn't exist | Verify activity_id and session_id are correct |
| `409` | `ConflictError` | Session is live/past and cannot be modified | Wait until after session ends, or choose different session |
| `422` | `ValidationError` | Malformed request body | Ensure all required fields are present and properly formatted |
| `500` | `InternalServerError` | Unexpected server error | Retry request; contact support if persists |

### Specific Session Error Messages

#### Cannot Modify Live/Past Session
```json
{
  "error": "ValidationError",
  "message": "Cannot modify a session that is live or has already occurred"
}
```

#### Session Not Found
```json
{
  "error": "NotFoundError",
  "message": "Session with id 999 not found"
}
```

#### Duplicate Session Date
```json
{
  "error": "ValidationError",
  "message": "A session already exists for 2026-02-20. Cannot have duplicate sessions on the same date."
}
```

#### Date Out of Range
```json
{
  "error": "ValidationError",
  "message": "Session date must be between 2026-02-20 and 2026-02-22"
}
```

#### Insufficient Permissions
```json
{
  "error": "AuthorizationError",
  "message": "You do not have permission to modify this activity"
}
```

---

## Business Rules

### Session Creation

✅ **Allowed on**:
- DRAFT activities
- PUBLISHED activities (before registration closes)

✅ **Constraints**:
- Session date must be within activity's start/end date range
- One session per date (no duplicate dates)
- Registration close must be at least 1 day before earliest session
- Activity must exist

### Session Modification (Update/Delete)

✅ **Allowed if**: `start_time > current_time` (session is in the future)  
❌ **Blocked if**:
- Session is currently live (`now` between `start_time` and `end_time`)
- Session is in the past (`end_time < now`)

💡 **Why**:
- Prevents disruption during live attendance marking
- Protects historical attendance data from accidental changes
- Ensures data integrity for stamp eligibility calculations

### Session Numbering

- Automatically assigned sequentially (1, 2, 3, ...)
- Based on `session_date` order
- Cannot be manually set or changed
- Used for stamp rule calculations (e.g., "attend sessions 1-3")

---

## Examples

### Example 1: Create a 3-Day Activity with Sessions

**1. Create Activity** (POST `/api/activities`)
```json
{
  "org_id": 1,
  "title": "3-Day Workshop",
  "description": "Professional development workshop",
  "location": "Room 101",
  "category": "WORKSHOP",
  "type": "GENERAL",
  "max_participants": 50,
  "has_waitlist": true,
  "registration_open": "2026-02-10T00:00:00Z",
  "registration_close": "2026-02-19T00:00:00Z",
  "start_date": "2026-02-20T00:00:00Z",
  "end_date": "2026-02-22T23:59:59Z"
}
```

**2. Add Day 1 Session** (POST `/api/activities/1/sessions`)
```json
{
  "session_date": "2026-02-20",
  "start_time": "2026-02-20T09:00:00Z",
  "end_time": "2026-02-20T17:00:00Z"
}
```

**3. Add Day 2 Session** (POST `/api/activities/1/sessions`)
```json
{
  "session_date": "2026-02-21",
  "start_time": "2026-02-21T09:00:00Z",
  "end_time": "2026-02-21T17:00:00Z"
}
```

**4. Add Day 3 Session** (POST `/api/activities/1/sessions`)
```json
{
  "session_date": "2026-02-22",
  "start_time": "2026-02-22T09:00:00Z",
  "end_time": "2026-02-22T17:00:00Z"
}
```

**Response** (All three sessions created with session_number 1, 2, 3)

---

### Example 2: Modify a Future Session

**Request** (PATCH `/api/activities/1/sessions/2`)
```json
{
  "session_date": "2026-02-21",
  "start_time": "2026-02-21T10:00:00Z",
  "end_time": "2026-02-21T18:00:00Z"
}
```

**Response**
```json
{
  "id": 2,
  "activity_id": 1,
  "session_number": 2,
  "session_date": "2026-02-21",
  "start_time": "2026-02-21T10:00:00+00:00",
  "end_time": "2026-02-21T18:00:00+00:00",
  "status": "SCHEDULED",
  "created_at": "2026-02-16T10:00:00+00:00"
}
```

---

### Example 3: Try to Delete a Live Session (Error)

**Current Time**: `2026-02-21T14:30:00Z` (Session is currently live)

**Request** (DELETE `/api/activities/1/sessions/2`)

**Response** (400 Bad Request)
```json
{
  "error": "ValidationError",
  "message": "Cannot delete a session that is live or has already occurred"
}
```

---

### Example 4: Delete a Future Session (Success)

**Current Time**: `2026-02-20T16:00:00Z` (Session 2 is still in future)

**Request** (DELETE `/api/activities/1/sessions/2`)

**Response** (200 OK)
```json
{
  "session_id": 2,
  "activity_id": 1,
  "status": "deleted",
  "message": "Session 2 deleted successfully"
}
```

---

## Integration Guide for Flutter

### Typical President Workflow

1. **Create Activity** with date range
2. **Add Sessions** for each day
3. **Publish Activity** to make visible to students
4. **Modify Sessions** (if needed) before they start
5. **Delete Sessions** (if needed) before they start
6. **Configure Stamp Rules** (separate endpoint)
7. **Students register** and attend via QR codes

### Error Handling Checklist

- [ ] Handle `404 NotFoundError` → Show "Activity not found" message
- [ ] Handle `403 AuthorizationError` → Show "You don't have permission"
- [ ] Handle `409 ConflictError` → Show "Session is live/past, cannot modify"
- [ ] Handle `400 ValidationError` → Parse error message and show validation details
- [ ] Handle `401 AuthenticationError` → Prompt user to login again
- [ ] Show `message` field to users for specific feedback

### UTC Timezone Notes

- All timestamps use ISO 8601 UTC format
- Your mobile app receives UTC times; convert to local timezone for display
- When sending requests, convert local time → UTC before sending
- Session date (YYYY-MM-DD) is assumed in UTC

### Rate Limiting

No explicit rate limits currently, but avoid:
- Rapid consecutive requests (> 10/sec)
- Batch operations (create 100 sessions in a loop)

---

## FAQs

**Q: Can I add sessions after publishing an activity?**  
A: Yes! You can add sessions to both DRAFT and PUBLISHED activities.

**Q: Can I modify a session that's currently happening?**  
A: No. You can only modify sessions that haven't started yet (start_time > current_time).

**Q: What happens if I delete a session? Are attendances deleted?**  
A: Currently, only future sessions can be deleted. Sessions with existing attendance cannot be deleted (system will block this in future versions).

**Q: How are session numbers assigned?**  
A: Automatically, based on session_date order (1, 2, 3, ...). You cannot set them manually.

**Q: Can two sessions be on the same date?**  
A: No. One session per date.

**Q: What's the relationship between sessions and attendance windows?**  
A: Attendance windows are time-bound periods WITHIN a session where students can mark attendance. Sessions are the larger container.

---

## Support & Feedback

For issues or feedback on this API:
- Email: backend-team@university.edu
- Status Page: https://status.cams.university.edu
- Slack: #cams-api-support

---

**Last Updated**: February 16, 2026  
**API Version**: 1.0.0  
**Maintained By**: Backend Engineering Team
