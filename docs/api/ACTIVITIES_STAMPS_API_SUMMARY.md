# Activities & Stamps API Summary (Frontend)

| Endpoint | Method | Auth | Authorization | Description |
|---|---|---|---|---|
| `/api/activities/{activity_id}/stamp-rules` | `POST` | Bearer JWT | President/Admin activity owner | Create activity-wide stamp rule |
| `/api/activities/{activity_id}` | `GET` | Bearer JWT | Any authenticated user | Get activity details with sessions + stamp rules |
| `/api/activities/{activity_id}/for-student` | `GET` | Bearer JWT | Student only | Get activity details + personal registration status |
| `/api/activities/{activity_id}/progress` | `GET` | Bearer JWT | Student registered in activity | Get attendance progress + full stamp status |
| `/api/activities/{activity_id}/stamp-eligibility` | `GET` | Bearer JWT | President/Admin activity owner | Get organizer eligibility overview for all students |

## Business Rules Frontend Must Know

- Multiple `SESSION_RANGE` rules are supported.
- Overlapping ranges are supported (for example: `1-3 require 2`, and `2-6 require 3`).
- Only one `PER_SESSION` rule is allowed per activity.
- `MANUAL` rule creation is temporarily disabled (returns `400`).
- Rule names must be unique within one activity.

## Main Doc File

- OpenAPI spec: `docs/api/openapi_activities_stamps.yaml`
