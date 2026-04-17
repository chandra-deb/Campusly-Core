# Volunteer API

## Overview
Endpoints for volunteer assignment and volunteer shift operations used in attendance verification.

This domain includes three route groups:
- Session-scoped volunteer management: `/api/sessions/{session_id}/...`
- Activity-level summary: `/api/activities/{activity_id}/volunteers/summary`
- Student search helper: `/api/students/search`

## Endpoint Groups

### 1. Student Search (Assignment Helper)

#### GET /api/students/search
**Summary:** Search students for volunteer assignment.

**Auth:** Any authenticated user (typically president/admin flow)

**Query Parameters:**
| Field | Type | Required | Description |
|-------|------|----------|-------------|
| q | string | Yes | Search term (min 2 chars) |
| limit | integer | No | Result limit (1-50, default 20) |

**Response:** `200 OK` (`StudentSearchResponse`)

---

### 2. President/Admin Volunteer Management

#### POST /api/sessions/{session_id}/volunteers
**Summary:** Assign volunteers to session.

**Auth:** `president` of owning org or `admin`

**Request Body:**
| Field | Type | Required | Description |
|-------|------|----------|-------------|
| student_ids | integer[] | Yes | Student IDs to assign (1-50 items) |

**Response:** `201 Created` (`AssignVolunteersResponse`)

---

#### GET /api/sessions/{session_id}/volunteers
**Summary:** List session volunteers.

**Auth:** `president` of owning org or `admin`

**Response:** `200 OK` (`VolunteerListResponse`)

---

#### DELETE /api/sessions/{session_id}/volunteers/{student_id}
**Summary:** Remove volunteer from session.

**Auth:** `president` of owning org or `admin`

**Response:** `200 OK` (`RemoveVolunteerResponse`)

---

#### GET /api/sessions/{session_id}/volunteers/stats
**Summary:** Get volunteer statistics for session.

**Auth:** `president` of owning org or `admin`

**Response:** `200 OK` (`SessionVolunteerStatsResponse`)

---

#### GET /api/activities/{activity_id}/volunteers/summary
**Summary:** Get activity-wide volunteer summary.

**Auth:** `president` of owning org or `admin`

**Response:** `200 OK` (`ActivityVolunteerSummaryResponse`)

---

### 3. Volunteer Shift Operations

#### GET /api/sessions/{session_id}/volunteer/start
**Summary:** Start volunteer shift.

**Auth:** `student` (must be assigned as volunteer)

**Notes:**
- Returns `secret_key` used for rotating volunteer token generation.
- Returns server time to help client time calibration.

**Response:** `200 OK` (`StartShiftResponse`)

---

#### POST /api/sessions/{session_id}/volunteer/end
**Summary:** End volunteer shift.

**Auth:** `student` (assigned volunteer)

**Response:** `200 OK` (`EndShiftResponse`)

---

#### GET /api/sessions/{session_id}/volunteer/scans
**Summary:** Poll your recent scans.

**Auth:** `student` (assigned volunteer)

**Query Parameters:**
| Field | Type | Required | Description |
|-------|------|----------|-------------|
| window_id | integer | Yes | Attendance window ID |
| since | datetime | No | Return scans after this timestamp |
| limit | integer | No | Max items (1-100, default 50) |

**Response:** `200 OK` (`VolunteerScansListResponse`)

---

#### GET /api/sessions/{session_id}/volunteer/status
**Summary:** Get your shift status.

**Auth:** `student` (assigned volunteer)

**Response:** `200 OK` (`VolunteerShiftStatusResponse`)

---

#### POST /api/sessions/{session_id}/volunteer/time-check
**Summary:** Check device clock synchronization.

**Auth:** `student`

**Request Body:**
| Field | Type | Required | Description |
|-------|------|----------|-------------|
| client_timestamp | integer | Yes | Client Unix timestamp (UTC) |

**Response:** `200 OK` (`TimeSyncInfo`)

## Core Response Models

### StartShiftResponse (key fields)
| Field | Type | Description |
|-------|------|-------------|
| assignment_id | integer | Session volunteer assignment row ID |
| student_id | integer | Volunteer student ID |
| secret_key | string | Secret for rotating token generation |
| active_windows | ActiveWindowInfo[] | Currently active windows |
| server_time | integer | Server Unix timestamp |

### VolunteerScansListResponse (key fields)
| Field | Type | Description |
|-------|------|-------------|
| scans | VolunteerScanResponse[] | Recent scan events |
| total_count | integer | Total scans for this shift |
| has_more | boolean | Whether more data exists |
| server_time | datetime | Server timestamp for next incremental poll |

## Common Errors
- `400` - Invalid input (search query too short, invalid timestamps, etc.)
- `401` - Missing/invalid access token
- `403` - Not authorized for the session/activity
- `404` - Session, volunteer assignment, or student not found
- `409` - Conflict in shift/session state
