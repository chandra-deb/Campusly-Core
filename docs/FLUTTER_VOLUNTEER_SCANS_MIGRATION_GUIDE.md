# Flutter API Migration Guide: Volunteer Scan Polling (Window-Based)

## Scope
This guide covers the API contract change for volunteer scan polling only.

## Base URL
All paths below are under:

`/api`

---

## Breaking Change

### Endpoint
`GET /sessions/{session_id}/volunteer/scans`

### What changed
`window_id` is now **required** as a query parameter.

### Why
Scan list and `total_count` are now filtered by **window** (not by shift start time), so scans remain visible even if volunteer ends/restarts shift.

---

## New Request Spec

### HTTP
`GET /api/sessions/{session_id}/volunteer/scans?window_id={window_id}&since={iso_datetime?}&limit={1..100?}`

### Path Params
| Name | Type | Required | Notes |
|---|---|---|---|
| `session_id` | integer | Yes | Volunteer-assigned session |

### Query Params
| Name | Type | Required | Notes |
|---|---|---|---|
| `window_id` | integer | **Yes** | Attendance window to filter scans |
| `since` | ISO datetime | No | Return scans strictly after this timestamp |
| `limit` | integer | No | Default `50`, min `1`, max `100` |

### Headers
| Name | Value | Required |
|---|---|---|
| `Authorization` | `Bearer <token>` | Yes |

---

## Response Spec (200)

```json
{
  "scans": [
    {
      "student_name": "Jane Doe",
      "university_student_id": "STU-2023-0042",
      "scanned_at": "2026-02-16T10:01:20Z",
      "window_number": 2
    }
  ],
  "total_count": 17,
  "has_more": false,
  "server_time": "2026-02-16T10:01:23Z"
}
```

### Field Notes
| Field | Type | Meaning |
|---|---|---|
| `scans` | array | Newest-first scan items for the selected `window_id` |
| `total_count` | integer | Total scans for volunteer in the selected `window_id` |
| `has_more` | boolean | Indicates more results exist beyond `limit` |
| `server_time` | ISO datetime | Use as next poll `since` value |

---

## Error Spec

### 404 Not Found
Returned when:
- volunteer assignment does not exist for `{session_id}`
- `window_id` does not exist
- `window_id` does not belong to `{session_id}`

Example:
```json
{
  "detail": "Window not found for this session"
}
```

### 422 Validation Error
Returned when:
- `window_id` is missing
- query param types are invalid

---

## Frontend Migration Steps

1. Keep using `session_id` from `GET /api/me/volunteer-window`.
2. Add `window_id` (from `GET /api/me/volunteer-window` response `window.id`) to every scans poll request.
3. Keep poll strategy unchanged:
   - first call without `since`
   - subsequent calls with `since=previous.server_time`

---

## Before/After Example

### Before (no longer valid)
`GET /api/sessions/123/volunteer/scans?since=2026-02-16T10:00:00Z`

### After (required)
`GET /api/sessions/123/volunteer/scans?window_id=456&since=2026-02-16T10:00:00Z`
