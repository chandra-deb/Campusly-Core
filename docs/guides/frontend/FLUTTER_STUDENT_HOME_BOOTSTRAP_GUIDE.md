# Student Home Bootstrap API Guide

Date: 2026-04-20

This guide explains how the student home page should load data after the new
home bootstrap endpoint.

## Goal

The student home page should make one API call for the first render:

```http
GET /api/me/home
Authorization: Bearer <access_token>
```

Use the response to render:

- the top activity banner
- the volunteer quick-access card
- the first page of the campus feed

When the user scrolls the campus feed, load more posts with:

```http
GET /api/posts?cursor=<next_cursor>&limit=20
Authorization: Bearer <access_token>
```

The old `skip` pagination is still supported, so existing feed code will not
break immediately. New home feed code should prefer `cursor`.

## New First-Render Flow

Replace the current home startup calls with one request:

```dart
final response = await api.get('/api/me/home');
```

The response shape is:

```json
{
  "generated_at": "2026-04-20T09:30:00Z",
  "banner": {
    "activity_id": 44,
    "registration_id": 91,
    "registration_status": "REGISTERED",
    "title": "Campus Cleanup Drive",
    "type": "VOLUNTEER",
    "status": "PUBLISHED",
    "organization": {
      "id": 12,
      "name": "Green Club",
      "logo_url": "https://cdn.example.com/orgs/12/logo.png"
    },
    "session": {
      "id": 301,
      "session_date": "2026-04-21",
      "start_time": "09:00:00",
      "end_time": "11:00:00",
      "location": "North Gate"
    },
    "participant_summary": {
      "participant_count": 86
    }
  },
  "volunteer_window": {
    "status": "ready",
    "session_id": 88,
    "student_id": 7,
    "activity_title": "Campus Cleanup Drive",
    "org_name": "Green Club",
    "session_number": 2,
    "session_title": "Morning Shift",
    "window": {
      "id": 99,
      "starts_at": "2026-04-20T09:00:00Z",
      "ends_at": "2026-04-20T11:00:00Z"
    },
    "message": null
  },
  "feed_preview": {
    "items": [],
    "total": 0,
    "skip": 0,
    "limit": 10,
    "next_cursor": null,
    "has_next": false
  }
}
```

## Field Mapping

Use `banner` for the top red activity banner.

If `banner` is `null`, hide the activity banner or show the empty state already
used by the current UI.

Map banner fields like this:

| UI field | API field |
|---|---|
| View details target | `banner.activity_id` |
| Activity title | `banner.title` |
| Activity type chip | `banner.type` |
| Date | `banner.session.session_date` |
| Time | `banner.session.start_time` and `banner.session.end_time` |
| Location | `banner.session.location` |
| Joined count | `banner.participant_summary.participant_count` |
| Organization logo | `banner.organization.logo_url` |
| Organization name fallback | `banner.organization.name` |

Use `volunteer_window` for the volunteer quick-access card.

The shape is the same as the existing:

```http
GET /api/me/volunteer-window
```

Statuses:

- `ready`: show the card as actionable now
- `upcoming`: show upcoming shift information
- `none`: hide the card or show the current no-shift state

Use `feed_preview.items` as the initial campus feed list.

Store `feed_preview.next_cursor` for the next page. If `has_next` is false or
`next_cursor` is null, do not show/load another page.

## Campus Feed Pagination

Preferred new pagination:

```http
GET /api/posts?cursor=<next_cursor>&limit=20
```

Response:

```json
{
  "items": [],
  "total": null,
  "skip": 0,
  "limit": 20,
  "next_cursor": "eyJ2IjoxLCJwdWJsaXNoZWRfYXQiOi...",
  "has_next": true
}
```

Cursor rules for frontend:

- Treat `next_cursor` as an opaque string.
- Do not parse it.
- Send it back exactly as received.
- Reset the cursor when refreshing the feed from the top.

Backward-compatible pagination is still available:

```http
GET /api/posts?skip=20&limit=20
```

This response includes `total` and `skip`, so older screens can keep working.
For the student home page migration, prefer cursor pagination because it is
more stable when new posts are published while the user is scrolling.

## Calls To Remove From Home Initial Load

The home page should no longer call these during first render:

- `GET /api/me/registrations`
- `GET /api/activities?status=PUBLISHED&limit=20&skip=0`
- `GET /api/activities?status=COMPLETED&limit=8&skip=0`
- `GET /api/activities/{activity_id}/for-student`
- `GET /api/activities/{activity_id}/participants`
- `GET /api/activities/organizations/{org_id}`
- `GET /api/me/volunteer-window`
- `GET /api/posts`

Use `GET /api/me/home` instead.

Keep standalone routes for other screens:

- activity details screen can still call `GET /api/activities/{activity_id}/for-student`
- participant list screen can still call `GET /api/activities/{activity_id}/participants`
- dedicated volunteer flows can still call `GET /api/me/volunteer-window`
- feed load-more can still call `GET /api/posts`

## Suggested Frontend State

Recommended home state model:

```dart
class StudentHomeState {
  final DateTime generatedAt;
  final HomeBanner? banner;
  final VolunteerWindow volunteerWindow;
  final List<Post> feedItems;
  final String? nextFeedCursor;
  final bool hasMoreFeed;
}
```

On initial load:

```dart
final home = await api.getStudentHome();

state = StudentHomeState(
  generatedAt: home.generatedAt,
  banner: home.banner,
  volunteerWindow: home.volunteerWindow,
  feedItems: home.feedPreview.items,
  nextFeedCursor: home.feedPreview.nextCursor,
  hasMoreFeed: home.feedPreview.hasNext,
);
```

On load more:

```dart
if (state.hasMoreFeed && state.nextFeedCursor != null) {
  final page = await api.getPosts(
    cursor: state.nextFeedCursor,
    limit: 20,
  );

  state = state.copyWith(
    feedItems: [...state.feedItems, ...page.items],
    nextFeedCursor: page.nextCursor,
    hasMoreFeed: page.hasNext,
  );
}
```

On pull-to-refresh:

```dart
final home = await api.getStudentHome();

state = state.copyWith(
  generatedAt: home.generatedAt,
  banner: home.banner,
  volunteerWindow: home.volunteerWindow,
  feedItems: home.feedPreview.items,
  nextFeedCursor: home.feedPreview.nextCursor,
  hasMoreFeed: home.feedPreview.hasNext,
);
```

## Error And Empty States

Recommended behavior:

- If `/api/me/home` fails, show the existing home error/retry state.
- If `banner` is null, do not make fallback activity calls.
- If `volunteer_window.status` is `none`, do not make a fallback volunteer call.
- If `feed_preview.items` is empty, show the campus feed empty state.
- If loading more posts fails, keep already-loaded posts and show a retry action for pagination only.

## Migration Checklist

- Replace home initial activity/volunteer/feed requests with `GET /api/me/home`.
- Render the top banner from `response.banner`.
- Render volunteer quick action from `response.volunteer_window`.
- Seed campus feed from `response.feed_preview.items`.
- Store `response.feed_preview.next_cursor`.
- Use `GET /api/posts?cursor=...&limit=20` for feed load-more.
- Keep old `skip` feed code only where other screens still depend on it.
- Remove home dependencies on `availableActivities` and `recentUpdates`.
