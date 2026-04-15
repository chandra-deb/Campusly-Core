# President Member Management API

## Overview
Endpoints for organization member management by presidents.

All endpoints are mounted under:
- `/api/president/organizations/{org_id}/members`

These endpoints are scoped to the president's own organization through dependency checks.

## Endpoints

### GET /api/president/organizations/{org_id}/members
**Summary:** List members in my organization.

**Auth:** `president` of the target organization

**Query Parameters:**
| Field | Type | Required | Description |
|-------|------|----------|-------------|
| skip | integer | No | Rows to skip (default 0) |
| limit | integer | No | Max rows (1-200, default 50) |
| include_inactive | boolean | No | Include soft-deleted members |

**Response:** `200 OK` (`OrganizationMembersResponse`)

---

### POST /api/president/organizations/{org_id}/members
**Summary:** Add a member to my organization.

**Auth:** `president` of the target organization

**Request Body:**
| Field | Type | Required | Description |
|-------|------|----------|-------------|
| student_user_id | string | Yes | User UUID of the student to add |
| role | OrgRole | No | `MEMBER` or `VICE_PRESIDENT` (default `MEMBER`) |

**Important Rule:** `PRESIDENT` role cannot be assigned from this endpoint.

**Response:** `201 Created` (`OrganizationMemberResponse`)

---

### DELETE /api/president/organizations/{org_id}/members/{student_id}
**Summary:** Soft-delete a member in my organization.

**Auth:** `president` of the target organization

**Response:** `200 OK` (`OrganizationMemberResponse`)

## Core Response Models

### OrganizationMemberResponse (key fields)
| Field | Type | Description |
|-------|------|-------------|
| role_id | integer | Organization role row ID |
| org_id | integer | Organization ID |
| role | OrgRole | Assigned role (`MEMBER` or `VICE_PRESIDENT`) |
| is_active | boolean | Whether role assignment is active |
| student_id | string | University student ID |
| user_id | string | User UUID |
| name | string | Student full name |
| email | string | Student email |

### OrganizationMembersResponse (key fields)
| Field | Type | Description |
|-------|------|-------------|
| members | OrganizationMemberResponse[] | Member list |
| total | integer | Total count |
| skip | integer | Pagination offset |
| limit | integer | Pagination limit |

## Notes
- Member role update endpoint is currently not exposed in API routes.
- Presidency assignment remains an admin-only capability.

## Common Errors
- `400` - Invalid payload
- `401` - Missing/invalid access token
- `403` - Not president of the target organization
- `404` - Organization or student/member not found
- `409` - Membership conflict
