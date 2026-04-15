# Organizations API

## Overview
This API group handles the creation, management, and role assignment for Student Organizations. The primary actors here are `ADMIN` users who provision organizations and map `STUDENT` profiles to `PRESIDENT` roles.

## Endpoints

### GET /admin/organizations
**Summary:** Get a list of all organizations.

**Auth:** `admin`

**Response:** `200 OK`
```json
[
  {
    "id": 1,
    "name": "Computer Science Society",
    "description": "Tech club",
    "logo_url": "https://example.com/logo.png",
    "is_active": true,
    "created_at": "2026-04-01T10:00:00Z"
  }
]
```

**Errors:**
- `401 Unauthorized` — Invalid token.
- `403 Forbidden` — User is not an admin.

---

### POST /admin/organizations
**Summary:** Create a new student organization.

**Auth:** `admin`

**Request Body:**
| Field | Type | Required | Description |
|-------|------|----------|-------------|
| name  | string | Yes | Unique organization name (min 3 chars) |
| description | string | No | Organization description |
| logo_url | string | No | Public URL for the logo |

**Response:** `201 Created`
```json
{
  "id": 2,
  "name": "Photography Club",
  "description": "Student photography enthusiasts",
  "is_active": true
}
```

**Errors:**
- `400 Bad Request` — Validation error.
- `403 Forbidden` — Access denied.
- `409 Conflict` — Organization name already exists.

---

### POST /admin/organizations/{org_id}/president
**Summary:** Assign or update the president of an organization. This generates an `OrganizationRole` record for the student with `role = PRESIDENT`.

**Auth:** `admin` (Implicitly checked via `get_org_for_admin` ownership verification)

**Path Parameters:**
- `org_id` (integer) - ID of the organization to manage.

**Request Body:**
| Field | Type | Required | Description |
|-------|------|----------|-------------|
| student_id | integer | Yes | The internal `students.id` of the student to make president |

**Response:** `200 OK`
```json
{
  "id": 15,
  "student_id": 42,
  "org_id": 2,
  "role": "PRESIDENT",
  "assigned_at": "2026-04-02T12:00:00Z",
  "is_active": true
}
```

**Errors:**
- `403 Forbidden` — Admin does not own this organization.
- `404 Not Found` — Student or organization not found.

---

### GET /admin/organizations/{org_id}/president
**Summary:** Get detailed president information for an organization, including their name and student ID.

**Auth:** `admin` (Requires organization ownership)

**Path Parameters:**
- `org_id` (integer) - ID of the target organization.

**Response:** `200 OK`
```json
{
  "role_id": 15,
  "student_id": "STU12345",
  "name": "Jane Doe",
  "assigned_at": "2026-04-02T12:00:00Z"
}
```

**Errors:**
- `403 Forbidden` — Admin does not own this organization.
- `404 Not Found` — Organization found, but currently has no active president.

---

### GET /admin/students/search
**Summary:** Search for students by their university ID or name to seamlessly find their internal `students.id` for presidency assignment.

**Auth:** `admin` (or any authenticated user, mirrors `/api/students/search` rules)

**Query Parameters:**
| Field | Type | Required | Description |
|-------|------|----------|-------------|
| q | string | Yes | Search query (min 2 chars, checks name and student ID) |
| limit | integer | No | Max results to return (default 20, max 50) |

**Response:** `200 OK`
```json
{
  "results": [
    {
      "id": 42,
      "student_id": "STU12345",
      "name": "Jane Doe",
      "department": "CST"
    }
  ],
  "total": 1
}
```
