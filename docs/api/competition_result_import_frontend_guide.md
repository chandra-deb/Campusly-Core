# Competition Result Import Frontend Guide

## Purpose

This guide explains how the frontend should support importing competition results and mapping external platform handles back to CAMS students.

The intended mapping is:

```text
platform leaderboard row
  -> result.hacker / platform handle
  -> activity participant with the same platform handle
  -> CAMS student_id
  -> competition_results row
```

This is important because a handle existing in CAMS is not enough. The student must also be a registered participant of the target activity.

## Current Backend Status

The backend already has:

```http
GET /api/activities/{activity_id}/participants
POST /api/competitions/import-results
```

The current `/participants` endpoint is a public participant list. It is designed for student transparency and privacy, so it only returns basic display data such as participant name, department, and registration time. It does not return:

- `student_id`
- competition platform
- platform handle

Because of that, the frontend cannot safely perform result-to-student mapping using the existing public `/participants` endpoint.

## Recommended New API

Add an organizer/admin endpoint that returns registered participants for an activity together with their required competition platform handle.

Recommended route:

```http
GET /api/activities/{activity_id}/competition-participants
Authorization: Bearer <president_or_admin_access_token>
```

Alternative route if the team wants to keep competition APIs grouped:

```http
GET /api/competitions/activities/{activity_id}/participants
Authorization: Bearer <president_or_admin_access_token>
```

Use president/admin permissions only. This endpoint exposes student IDs and platform handles, so it should not replace the public `/participants` endpoint.

### Response Shape

```json
{
  "activity_id": 12,
  "activity_title": "HackerRank Qualifier",
  "required_platform": "HACKERRANK",
  "participants": [
    {
      "student_id": 101,
      "student_name": "John Doe",
      "student_department": "CST",
      "handle": "johndoe_123",
      "registered_at": "2026-04-29T03:10:21Z"
    },
    {
      "student_id": 102,
      "student_name": "Jane Tan",
      "student_department": "AI",
      "handle": null,
      "registered_at": "2026-04-29T03:12:01Z"
    }
  ],
  "participant_count": 2,
  "missing_handle_count": 1
}
```

### Field Notes

| Field | Notes |
|-------|-------|
| `activity_id` | CAMS activity ID used for import |
| `required_platform` | Must match the platform used in the import payload |
| `student_id` | CAMS student ID used by the backend import mapping |
| `handle` | Student's handle for `required_platform` |
| `missing_handle_count` | Should usually be zero for competition activities, because registration requires the handle |

## Frontend Import Flow

### 1. Select the activity

Load the activity detail and check:

```json
{
  "id": 12,
  "title": "HackerRank Qualifier",
  "required_platform_for_competition": "HACKERRANK"
}
```

Frontend behavior:

- If `required_platform_for_competition` is `null`, disable result import for that activity.
- If present, lock the import platform to that value.
- Show a clear message if the selected leaderboard file is from a different platform.

### 2. Load competition participants

Call the new participant-with-handles endpoint:

```http
GET /api/activities/12/competition-participants
Authorization: Bearer <president_or_admin_access_token>
```

Build a local lookup:

```dart
final participantsByHandle = {
  for (final p in participants)
    if (p.handle != null && p.handle!.trim().isNotEmpty)
      p.handle!.trim(): p,
};
```

If the platform treats handles as case-insensitive, normalize both keys and imported handles to lowercase.

### 3. Parse the platform leaderboard

For HackerRank imports, each parsed result row should match the backend request model:

```json
{
  "rank": 1,
  "score": 100,
  "time_taken": 2450,
  "index": 0,
  "hacker": "johndoe_123",
  "avatar": "https://example.com/avatar.png",
  "timestamp": 1777382400
}
```

Required fields:

| Field | Type | Notes |
|-------|------|-------|
| `rank` | number | Minimum `1` |
| `score` | number | Minimum `0` |
| `time_taken` | number | Minimum `0` |
| `index` | number | Original leaderboard row index, minimum `0` |
| `hacker` | string | Platform handle used for matching |
| `avatar` | string or null | Optional avatar URL |
| `timestamp` | number | Epoch timestamp |

### 4. Preview the mapping before import

Before calling `/import-results`, show an admin preview with:

- Total leaderboard rows.
- Matched participants.
- Unmatched handles.
- Registered participants missing from the leaderboard.
- Duplicate handles in the uploaded file.

Example preview rows:

| Status | Handle | Student | Department | Rank | Score |
|--------|--------|---------|------------|------|-------|
| Matched | `johndoe_123` | John Doe | CST | 1 | 100 |
| Unmatched | `guest_user_99` | Not found | - | 2 | 95 |
| Missing result | `janetan_ai` | Jane Tan | AI | - | - |

Recommended UI behavior:

- Allow import when there are unmatched handles, but warn that those rows will not map to CAMS students.
- Do not allow import when required fields are missing or invalid.
- Do not allow import when the activity platform and file platform do not match.
- Show duplicate handles clearly. The backend currently upserts by student, so duplicate rows can overwrite earlier values.

### 5. Submit import

Call:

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

Frontend behavior:

- Treat `total_imported > 0` as a successful partial import.
- Display `unmatched_handles` after import.
- Refresh any result table or activity result summary after success.
- Keep the parsed file state available until the admin leaves the page, so they can compare backend unmatched handles with the preview.

## Important Backend Note

The import endpoint should map only registered participants. The ideal backend rule is:

```text
payload.results[*].hacker
  -> competition_profiles.handle for payload.platform
  -> activity_registrations where activity_id matches and status is REGISTERED
  -> competition_results
```

If a handle exists in `competition_profiles` but the owning student is not registered for the activity, it should be returned in `unmatched_handles`.

This prevents importing results for students who have a valid platform profile but did not join the competition activity.


