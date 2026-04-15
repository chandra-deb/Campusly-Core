# Team Registration API

## Overview
Endpoints for team-based registration inside team-enabled activity tracks.

These endpoints are mounted under the activities domain:
- Base prefix: `/api/activities/{activity_id}`
- Student team flow: create/join/update answers/submit/view own team
- President/Admin review flow: list/approve/reject pending teams

## Team Lifecycle
- `FORMING` - Team is being assembled and can still edit answers
- `PENDING_APPROVAL` - Team submitted and awaiting review
- `WAITLISTED` - Team is in waitlist queue
- `APPROVED` - Team accepted
- `REJECTED` - Team rejected by reviewer
- `CANCELLED` - Team cancelled

## Endpoints

### POST /api/activities/{activity_id}/teams
**Summary:** Create a team in a team-enabled track.

**Auth:** `student`

**Request Body:**
| Field | Type | Required | Description |
|-------|------|----------|-------------|
| track_id | integer | Yes | Target registration track ID |
| team_name | string | Yes | Team name (2-120 chars) |
| team_answers | object | No | Team-level questionnaire answers |

**Response:** `201 Created` (`TeamResponse`)

---

### POST /api/activities/{activity_id}/teams/join
**Summary:** Join a team by token and submit member answers.

**Auth:** `student`

**Request Body:**
| Field | Type | Required | Description |
|-------|------|----------|-------------|
| join_token | string | Yes | Share token from team leader |
| answers | object | No | Member-owned questionnaire answers |

**Response:** `200 OK` (`TeamJoinResponse`)

---

### PATCH /api/activities/{activity_id}/teams/{team_id}/leader-answers
**Summary:** Update leader team-level answers.

**Auth:** `student` (team leader)

**Request Body:**
| Field | Type | Required | Description |
|-------|------|----------|-------------|
| answers | object | Yes | Updated team-level answers |

**Response:** `200 OK` (`TeamResponse`)

---

### PATCH /api/activities/{activity_id}/teams/{team_id}/members/me/answers
**Summary:** Update my team member answers.

**Auth:** `student` (team member)

**Request Body:**
| Field | Type | Required | Description |
|-------|------|----------|-------------|
| answers | object | Yes | Updated member answers |

**Response:** `200 OK` (`TeamMemberResponse`)

---

### POST /api/activities/{activity_id}/teams/{team_id}/submit
**Summary:** Submit team registration.

**Auth:** `student` (team leader)

**Response:** `200 OK` (`TeamResponse`)

---

### GET /api/activities/{activity_id}/teams/{team_id}/me
**Summary:** Get my team details.

**Auth:** `student` (leader or member of that team)

**Response:** `200 OK` (`TeamResponse`)

---

### GET /api/activities/{activity_id}/teams
**Summary:** List teams for an activity.

**Auth:** `president` or `admin` (activity owner context)

**Query Parameters:**
| Field | Type | Required | Description |
|-------|------|----------|-------------|
| track_id | integer | No | Filter by track |
| status | TeamStatus | No | Filter by team status |

**Response:** `200 OK` (`TeamListResponse`)

---

### GET /api/activities/{activity_id}/teams/pending
**Summary:** List pending teams.

**Auth:** `president` or `admin` (activity owner context)

**Query Parameters:**
| Field | Type | Required | Description |
|-------|------|----------|-------------|
| track_id | integer | No | Filter pending queue by track |

**Response:** `200 OK` (`TeamListResponse`)

---

### POST /api/activities/{activity_id}/teams/{team_id}/approve
**Summary:** Approve pending team.

**Auth:** `president` or `admin` (activity owner context)

**Request Body:**
| Field | Type | Required | Description |
|-------|------|----------|-------------|
| note | string | No | Optional reviewer note (max 500 chars) |

**Response:** `200 OK` (`TeamResponse`)

---

### POST /api/activities/{activity_id}/teams/{team_id}/reject
**Summary:** Reject pending team.

**Auth:** `president` or `admin` (activity owner context)

**Request Body:**
| Field | Type | Required | Description |
|-------|------|----------|-------------|
| reason | string | Yes | Rejection reason (3-500 chars) |

**Response:** `200 OK` (`TeamResponse`)

## Core Response Models

### TeamResponse (key fields)
| Field | Type | Description |
|-------|------|-------------|
| id | integer | Team ID |
| activity_id | integer | Activity ID |
| track_id | integer | Track ID |
| team_name | string | Team display name |
| status | TeamStatus | Team lifecycle status |
| join_token | string\|null | Share token (usually visible to leader) |
| members | TeamMemberResponse[] | Team member list |
| total_members_including_leader | integer | Computed team size |

### TeamMemberResponse (key fields)
| Field | Type | Description |
|-------|------|-------------|
| id | integer | Team member row ID |
| student_id | integer | Student ID |
| status | TeamMemberStatus | `COMPLETED` or `LEFT` |
| answers | object\|null | Member answers |

## Common Errors
- `400` - Validation failed or invalid team action
- `401` - Missing/invalid access token
- `403` - Not allowed for this activity/team
- `404` - Activity, track, or team not found
- `409` - Conflict (duplicate membership, invalid state transition)
