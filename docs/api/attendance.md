# Attendance API

## Overview

Endpoints for managing QR-based attendance. Presidents create and manage attendance windows, students scan QR codes to mark attendance.

---

## President Endpoints

### POST /sessions/{session_id}/windows

**Summary:** Create a new attendance window for a session

**Auth:** President of organization that owns this activity

**Path Parameters:**
| Parameter | Type | Description |
|-----------|------|-------------|
| session_id | int | Activity session ID |

**Request Body:**
| Field | Type | Required | Description |
|-------|------|----------|-------------|
| is_live | bool | Yes | If true, window starts immediately |
| duration_minutes | int | If is_live | Duration in minutes (1-60) |
| opens_at | datetime | If not is_live | Scheduled open time |
| closes_at | datetime | If not is_live | Scheduled close time |

**Example Request (Live Window):**
```json
{
  "is_live": true,
  "duration_minutes": 10
}
```

**Example Request (Scheduled Window):**
```json
{
  "is_live": false,
  "opens_at": "2025-01-20T09:00:00Z",
  "closes_at": "2025-01-20T09:15:00Z"
}
```

**Response:** `201 Created`
```json
{
  "id": 1,
  "session_id": 5,
  "window_number": 1,
  "qr_token": "Abc123SecureToken456...",
  "opens_at": "2025-01-20T09:00:00Z",
  "closes_at": "2025-01-20T09:10:00Z",
  "is_active": true,
  "created_at": "2025-01-20T09:00:00Z"
}
```

**Errors:**
- `400` — Validation error (missing duration for live window, etc.)
- `403` — Not president of this organization
- `404` — Session not found

---

### GET /sessions/{session_id}/windows

**Summary:** List all attendance windows for a session

**Auth:** President of organization that owns this activity

**Path Parameters:**
| Parameter | Type | Description |
|-----------|------|-------------|
| session_id | int | Activity session ID |

**Response:** `200 OK`
```json
[
  {
    "id": 1,
    "session_id": 5,
    "window_number": 1,
    "qr_token": "Abc123...",
    "opens_at": "2025-01-20T09:00:00Z",
    "closes_at": "2025-01-20T09:10:00Z",
    "is_active": false,
    "created_at": "2025-01-20T09:00:00Z"
  },
  {
    "id": 2,
    "session_id": 5,
    "window_number": 2,
    "qr_token": "Def456...",
    "opens_at": "2025-01-20T10:30:00Z",
    "closes_at": "2025-01-20T10:40:00Z",
    "is_active": true,
    "created_at": "2025-01-20T10:30:00Z"
  }
]
```

---

### GET /windows/{window_id}

**Summary:** Get window details including QR token for display

**Auth:** President of organization that owns this activity

**Path Parameters:**
| Parameter | Type | Description |
|-----------|------|-------------|
| window_id | int | Attendance window ID |

**Response:** `200 OK`
```json
{
  "id": 1,
  "session_id": 5,
  "window_number": 1,
  "qr_token": "Abc123SecureToken456...",
  "opens_at": "2025-01-20T09:00:00Z",
  "closes_at": "2025-01-20T09:10:00Z",
  "is_active": true,
  "created_at": "2025-01-20T09:00:00Z"
}
```

**Errors:**
- `403` — Not president of this organization
- `404` — Window not found

---

### POST /windows/{window_id}/close

**Summary:** Manually close a window early (stop accepting scans)

**Auth:** President of organization that owns this activity

**Path Parameters:**
| Parameter | Type | Description |
|-----------|------|-------------|
| window_id | int | Attendance window ID |

**Response:** `200 OK`
```json
{
  "id": 1,
  "session_id": 5,
  "window_number": 1,
  "qr_token": "Abc123...",
  "opens_at": "2025-01-20T09:00:00Z",
  "closes_at": "2025-01-20T09:10:00Z",
  "is_active": false,
  "created_at": "2025-01-20T09:00:00Z"
}
```

**Errors:**
- `403` — Not president of this organization
- `404` — Window not found

---

### GET /activities/{activity_id}/windows/{window_id}/stats

**Summary:** Get attendance statistics for a specific window

**Auth:** President of organization that owns this activity

**Path Parameters:**
| Parameter | Type | Description |
|-----------|------|-------------|
| activity_id | int | Activity ID |
| window_id | int | Attendance window ID |

**Response:** `200 OK`
```json
{
  "window_id": 1,
  "window_number": 1,
  "opens_at": "2025-01-20T09:00:00Z",
  "closes_at": "2025-01-20T09:10:00Z",
  "is_active": false,
  "is_expired": true,
  "activity_id": 10,
  "activity_name": "Leadership Workshop",
  "session_number": 1,
  "total_registered": 45,
  "total_scanned": 42,
  "students": [
    {
      "student_id": 123,
      "student_number": "2024001",
      "name": "Alice Johnson",
      "scanned": true,
      "scanned_at": "2025-01-20T09:05:23Z"
    },
    {
      "student_id": 124,
      "student_number": "2024002",
      "name": "Bob Smith",
      "scanned": false,
      "scanned_at": null
    }
  ]
}
```

---

### GET /activities/{activity_id}/sessions/{session_id}/stats

**Summary:** Get aggregate attendance statistics for a session

**Auth:** President of organization that owns this activity

**Path Parameters:**
| Parameter | Type | Description |
|-----------|------|-------------|
| activity_id | int | Activity ID |
| session_id | int | Session ID |

**Response:** `200 OK`
```json
{
  "session_id": 5,
  "session_number": 1,
  "session_date": "2025-01-20",
  "location": "Room 101",
  "start_time": "2025-01-20T09:00:00Z",
  "end_time": "2025-01-20T12:00:00Z",
  "activity_id": 10,
  "activity_name": "Leadership Workshop",
  "total_registered": 45,
  "total_windows": 3,
  "completion_stats": {
    "completed_all": 38,
    "completed_partial": 5,
    "completed_none": 2
  },
  "windows": [
    {
      "window_id": 1,
      "window_number": 1,
      "opens_at": "2025-01-20T09:00:00Z",
      "closes_at": "2025-01-20T09:10:00Z",
      "is_active": false,
      "is_expired": true,
      "total_scanned": 43,
      "scan_percentage": 95.6
    }
  ]
}
```

---

## Student Endpoints

### GET /attendance/check (Recommended)

**Summary:** Check if student can mark attendance for a QR token

**Auth:** Any authenticated student

**Query Parameters:**
| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| token | string | Yes | The QR token (short or JWT format) |

**Response:** `200 OK`
```json
{
  "status": "ready",
  "marked_at": null,
  "message": null
}
```

**Status Values:**
| Status | Meaning | UI Action |
|--------|---------|-----------|
| `ready` | Can mark attendance | Show "Mark Attendance" button |
| `completed` | Already marked | Show success state with `marked_at` timestamp |
| `window_closed` | Window has ended | Show error message |
| `window_not_open` | Window not started yet | Show "Please wait" message |
| `not_enrolled` | Not registered for activity | Show error message |
| `invalid_token` | QR code invalid/expired | Show error message |

---

### POST /attendance/mark (Recommended)

**Summary:** Mark attendance after solving the math puzzle

**Auth:** Any authenticated student

**Request Body:**
| Field | Type | Required | Description |
|-------|------|----------|-------------|
| token | string | Yes | The QR token from QR code |

**Example Request:**
```json
{
  "token": "Abc123SecureToken456..."
}
```

**Response (Success):** `200 OK`
```json
{
  "success": true,
  "marked_at": "2025-01-20T09:05:23Z",
  "message": "Attendance marked successfully!"
}
```

**Error Responses:**
| Condition | HTTP | Message |
|-----------|------|---------|
| Invalid/expired token | 400 | "Invalid QR code." |
| Window closed | 400 | "This attendance window has been closed." |
| Not registered | 403 | "You are not registered for this activity." |
| Already marked | 409 | "You have already marked attendance for this window." |

---

### POST /attendance/scan (Legacy, Deprecated)

**⚠️ DEPRECATED**: Use `GET /attendance/check` + `POST /attendance/mark` instead.

**Summary:** Scan a QR code to mark attendance

**Auth:** Any authenticated student

**Request Body:**
| Field | Type | Required | Description |
|-------|------|----------|-------------|
| qr_token | string | Yes | Token from scanned QR code |

**Example Request:**
```json
{
  "qr_token": "Abc123SecureToken456..."
}
```

**Response (Success):** `200 OK`
```json
{
  "message": "Attendance recorded successfully!",
  "attendance_check_id": 42
}
```

**Error Responses:**

All errors are returned via HTTP status codes with exception details in the response body. The format follows the standard error response structure:

**Response (Already Scanned):** `409 Conflict`
```json
{
  "detail": "You have already scanned this QR code."
}
```

**Response (Not Registered):** `403 Forbidden`
```json
{
  "detail": "You are not registered for this activity."
}
```

**Response (Window Expired):** `400 Bad Request`
```json
{
  "detail": "This QR code has expired. Please contact the organizer."
}
```

**All Error Cases:**
| Condition | HTTP | Message |
|-----------|------|---------|
| Invalid QR token | 400 | "Invalid QR code. Please try again." |
| Not registered | 403 | "You are not registered for this activity." |
| Window closed | 400 | "This attendance window has been closed." |
| Too early | 400 | "This QR code is not yet active. Please wait." |
| Expired | 400 | "This QR code has expired. Please contact the organizer." |
| Already scanned | 409 | "You have already scanned this QR code." |

---

### GET /attendance/activities/{activity_id}/progress

**Summary:** View my attendance progress for an activity

**Auth:** Student registered for this activity

**Path Parameters:**
| Parameter | Type | Description |
|-----------|------|-------------|
| activity_id | int | Activity ID |

**Response:** `200 OK`
```json
{
  "activity_id": 10,
  "activity_title": "Leadership Workshop",
  "sessions": [
    {
      "session_id": 5,
      "session_number": 1,
      "session_date": "2025-01-20",
      "total_windows": 3,
      "attended_windows": 3,
      "is_complete": true,
      "windows": [
        {
          "window_id": 1,
          "window_number": 1,
          "attended": true,
          "scanned_at": "2025-01-20T09:05:00Z"
        },
        {
          "window_id": 2,
          "window_number": 2,
          "attended": true,
          "scanned_at": "2025-01-20T10:35:00Z"
        },
        {
          "window_id": 3,
          "window_number": 3,
          "attended": true,
          "scanned_at": "2025-01-20T11:55:00Z"
        }
      ]
    },
    {
      "session_id": 6,
      "session_number": 2,
      "session_date": "2025-01-21",
      "total_windows": 3,
      "attended_windows": 1,
      "is_complete": false,
      "windows": [
        {
          "window_id": 4,
          "window_number": 1,
          "attended": true,
          "scanned_at": "2025-01-21T09:03:00Z"
        },
        {
          "window_id": 5,
          "window_number": 2,
          "attended": false,
          "scanned_at": null
        },
        {
          "window_id": 6,
          "window_number": 3,
          "attended": false,
          "scanned_at": null
        }
      ]
    }
  ],
  "summary": {
    "total_sessions": 2,
    "completed_sessions": 1,
    "total_windows": 6,
    "attended_windows": 4
  }
}
```

**Errors:**
- `403` — Not registered for this activity
- `404` — Activity not found

---

## Data Models

### AttendanceWindowResponse

```json
{
  "id": "int",
  "session_id": "int",
  "window_number": "int",
  "qr_token": "string",
  "opens_at": "datetime",
  "closes_at": "datetime",
  "is_active": "bool",
  "created_at": "datetime"
}
```

### QRScanSuccessResponse

```json
{
  "message": "string",
  "attendance_check_id": "int"
}
```

**Note:** Error responses use standard FastAPI exception format with `detail` field.

### AttendanceProgressResponse

```json
{
  "activity_id": "int",
  "activity_title": "string",
  "sessions": "SessionAttendanceDetail[]",
  "summary": {
    "total_sessions": "int",
    "completed_sessions": "int",
    "total_windows": "int",
    "attended_windows": "int"
  }
}
```
