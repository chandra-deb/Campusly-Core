# Competition Profiles Frontend Guide

## Overview
Competition activities can require a student to link an external platform handle before registering. The frontend should treat this as a pre-registration requirement, similar to completing a profile field.

Supported platforms:

```text
HACKERRANK
LEETCODE
CODEFORCES
CODECHEF
CUSTOM
```

Base URL examples below assume `/api`.

## Student Flow

### 1. Detect whether an activity requires a platform

Activity responses include:

```json
{
  "id": 12,
  "title": "Hackathon Qualifier",
  "type": "COMPETITION",
  "required_platform_for_competition": "HACKERRANK"
}
```

Frontend behavior:

- If `required_platform_for_competition` is `null`, show the normal registration UI.
- If it has a value, check whether the student has a linked handle for that platform before enabling registration.

### 2. Load the student's linked handles

```http
GET /api/me/competition-profiles
Authorization: Bearer <student_access_token>
```

Response:

```json
[
  {
    "platform": "HACKERRANK",
    "handle": "johndoe_123",
    "added_at": "2026-04-28T10:00:00Z"
  }
]
```

Recommended UI logic:

- Store profiles by `platform`.
- For a required platform, show the linked handle near the register button.
- If missing, replace or disable the register button with a clear action such as "Add HackerRank Handle".

### 3. Add or update a platform handle

```http
POST /api/me/competition-profiles
Authorization: Bearer <student_access_token>
Content-Type: application/json
```

Request:

```json
{
  "platform": "HACKERRANK",
  "handle": "johndoe_123"
}
```

Response:

```json
{
  "platform": "HACKERRANK",
  "handle": "johndoe_123",
  "added_at": "2026-04-28T10:00:00Z"
}
```

Frontend behavior:

- Trim whitespace before sending `handle`.
- Send platform values exactly as uppercase enum values.
- After success, refresh or update the local profile cache.
- Then allow the user to continue registration.

Common errors:

```json
{
  "detail": "Hackerrank handle 'wrong_name' does not exist."
}
```

```json
{
  "detail": "Handle 'johndoe_123' on HACKERRANK is already claimed by another student."
}
```

### 4. Register for the competition activity

```http
POST /api/activities/{activity_id}/register
Authorization: Bearer <student_access_token>
```

If the linked handle is missing, the API returns a validation error:

```json
{
  "detail": "This activity requires a HACKERRANK profile. Please link your account in your profile settings before registering."
}
```

Frontend behavior:

- If this error appears, route the student to the handle form for that platform.
- Do not retry registration automatically until the handle is saved.
- Continue to respect the existing registration response and `registration_status.actions` rules.

## Admin Result Import Flow

Admins import external leaderboard results after a competition ends.

### Important platform rule

The import platform must match the activity's `required_platform_for_competition`.

Examples:

- Activity requires `HACKERRANK`, import payload must use `"platform": "HACKERRANK"`.
- Activity has no required platform, import is rejected.
- Activity requires `HACKERRANK`, but payload uses `CODEFORCES`, import is rejected.

### Import endpoint

```http
POST /api/competitions/import-results
Authorization: Bearer <admin_access_token>
Content-Type: application/json
```

Request:

```json
{
  "activity_id": 12,
  "platform": "HACKERRANK",
  "results": [
    {
      "rank": 1,
      "score": 100,
      "time_taken": 2450,
      "index": 0,
      "hacker": "johndoe_123",
      "avatar": "https://example.com/avatar.png",
      "timestamp": 1777382400
    }
  ]
}
```

Response:

```json
{
  "total_imported": 1,
  "unmatched_handles": []
}
```

Field notes:

| Field | Type | Required | Notes |
|-------|------|----------|-------|
| `activity_id` | number | Yes | CAMS activity ID |
| `platform` | string | Yes | Must be one supported platform enum |
| `results` | array | Yes | Maximum 5000 rows |
| `rank` | number | Yes | Minimum 1 |
| `score` | number | Yes | Minimum 0 |
| `time_taken` | number | Yes | Minimum 0 |
| `index` | number | Yes | Platform leaderboard index |
| `hacker` | string | Yes | Platform handle used for matching |
| `avatar` | string/null | No | Avatar URL |
| `timestamp` | number | Yes | Epoch timestamp |

### Handling unmatched handles

`unmatched_handles` means the backend could not find a student profile with that platform and handle.

Recommended UI:

- Show `total_imported`.
- If `unmatched_handles` is not empty, show a review list.
- Allow admins to download or copy unmatched handles for follow-up.
- Do not treat unmatched handles as a total failure; matched rows are still imported.

Example:

```json
{
  "total_imported": 42,
  "unmatched_handles": ["guest_user_99", "missing_handle"]
}
```

### Import validation errors

Invalid platform enum:

```json
{
  "detail": [
    {
      "type": "enum",
      "loc": ["body", "platform"],
      "msg": "Input should be 'HACKERRANK', 'LEETCODE', 'CODEFORCES', 'CODECHEF' or 'CUSTOM'"
    }
  ]
}
```

Activity has no competition platform:

```json
{
  "detail": "This activity does not have a required competition platform configured."
}
```

Platform mismatch:

```json
{
  "detail": "Imported result platform does not match this activity's required platform."
}
```

## Frontend Checklist

- Display `required_platform_for_competition` on competition activity detail screens.
- Fetch `/api/me/competition-profiles` for logged-in students.
- Require a matching linked handle before calling `/api/activities/{id}/register`.
- Provide an add/update handle form using `/api/me/competition-profiles`.
- For admin result import, lock the platform selector to the activity's required platform when possible.
- Show unmatched handles after import instead of hiding partial import results.
