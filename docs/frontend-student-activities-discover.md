# Frontend Request: Migrate Student Activities List To Student Discover API

## Problem Statement

The student activities list screen still assembles its UI from multiple backend calls even though the backend now provides a dedicated student discover endpoint.

Today the screen loads data by combining:

1. `GET /api/activities?status=PUBLISHED`
2. `GET /api/me/registrations`
3. `GET /api/activities/organizations/{org_id}` for each unique organization

This means the screen still performs `1 + 1 + N` requests for a single feed, where `N` grows with the number of organizations shown in the list.

That creates:

- unnecessary initial load cost
- extra refresh cost
- more loading and partial-loading states
- redundant client-side stitching logic

The backend now exposes a student-specific collection endpoint designed to replace that flow:

- `GET /api/activities/discover/student`

## Requested Solution

Update the student activities list screen to load from the new single-request discover endpoint instead of stitching the UI from activities, registrations, and organization profile calls.

- Method: `GET`
- Path: `/api/activities/discover/student`
- Auth: required
- Intended caller role: authenticated student

## Screen / Flow

- `app/(student)/(tabs)/student/activities/index.tsx`

## Why Current Frontend Usage Should Change

- The discover response already embeds compact organization info for each activity row
- The discover response already embeds the authenticated student's current registration or waitlist state for each activity row
- The screen no longer needs a separate registrations lookup for CTA/badge state
- The screen no longer needs per-organization fan-out requests for name/logo display

## New API Shape

```json
{
  "items": [
    {
      "id": 44,
      "org_id": 12,
      "created_by": "user-id",
      "title": "Campus Blood Donation Drive",
      "description": "Donate blood and support the university hospital.",
      "category": "Community Service",
      "type": "VOLUNTEER",
      "max_participants": 150,
      "has_waitlist": true,
      "waitlist_max": 50,
      "registration_open": "2026-04-10T00:00:00Z",
      "registration_close": "2026-04-25T23:59:59Z",
      "start_date": "2026-04-28T00:00:00Z",
      "end_date": "2026-04-28T00:00:00Z",
      "status": "PUBLISHED",
      "created_at": "2026-04-09T09:30:00Z",
      "updated_at": "2026-04-18T14:15:00Z",
      "published_at": "2026-04-09T10:00:00Z",
      "priority_departments": [],
      "is_priority_activity": false,
      "current_participants": 84,
      "organization": {
        "id": 12,
        "name": "Red Cross Club",
        "logo_url": "https://cdn.example.com/orgs/12/logo.png"
      },
      "my_registration_status": {
        "user_state": "REGISTERED",
        "activity_state": "REGISTRATION_OPEN",
        "waitlist_position": null,
        "registration_id": 991,
        "track_id": 7,
        "actions": {
          "can_register": false,
          "can_withdraw": true,
          "can_join_waitlist": false,
          "can_leave_waitlist": false
        },
        "deadlines": {
          "withdrawal_deadline": "2026-04-27T23:00:00Z"
        },
        "is_pending": false,
        "is_priority_activity": false,
        "is_student_priority": false,
        "final_position_at": null
      }
    }
  ],
  "skip": 0,
  "limit": 20,
  "total": 143
}
```

## Frontend Requirements

The activities list should render directly from the discover payload for:

- activity title and date/time display
- organization name
- organization logo
- current participant count display
- CTA / badge state based on `my_registration_status`

The frontend should use:

- `activity.organization.name`
- `activity.organization.logo_url`
- `activity.current_participants`
- `activity.my_registration_status`

## Migration Tasks

1. Add a frontend API client method for `getStudentDiscoverActivities(...)`
2. Replace the current `GET /api/activities?status=PUBLISHED` list call on the student activities page
3. Remove the separate `getMyRegistrations()` dependency from this page
4. Remove the `getActivityOrganizationInfo(orgId)` fan-out requests from this page
5. Update row mapping to read embedded `organization` fields directly
6. Update CTA / badge logic to use `my_registration_status`
7. Keep list pagination compatible with the new `{ items, skip, limit, total }` response

## UI Behavior Notes

- `my_registration_status` may be `null`
  - treat this as no current registration/waitlist relationship
- CTA enable/disable behavior should prefer backend-provided action flags:
  - `actions.can_register`
  - `actions.can_withdraw`
  - `actions.can_join_waitlist`
  - `actions.can_leave_waitlist`
- The frontend should avoid re-implementing backend registration rules when `actions` already expresses the allowed behavior
- `registration_id` and `track_id` are now available in the embedded status object if later row actions need them

## Acceptance Criteria

- The student activities list screen loads from `GET /api/activities/discover/student`
- The screen no longer calls `GET /api/me/registrations` for this flow
- The screen no longer calls `GET /api/activities/organizations/{org_id}` for this flow
- Activity rows show organization name and logo from embedded `organization`
- Activity rows show correct CTA or badge state from `my_registration_status`
- Pagination works using `items`, `skip`, `limit`, and `total`
- Empty/null status states are handled safely when `my_registration_status` is `null`

## Expected Impact

- Reduce activities list loading from `1 + 1 + N` requests to `1`
- Remove client-side stitching logic for registrations and organizations
- Improve first-load and refresh behavior on weaker networks
- Make the student activities list simpler to maintain
