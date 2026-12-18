# Push Notification Device API

Authenticated FCM device-token lifecycle used by the Android app. All routes
require a current active-user Bearer access token (`Authorization: Bearer ...`).

## Register or refresh a device token

`POST /api/notifications/devices`

```json
{
  "token": "<FCM registration token>",
  "platform": "android",
  "previous_token": "<optional old FCM token>"
}
```

- `token`: required, 10–512 printable non-whitespace ASCII characters.
- `platform`: only `"android"` is accepted.
- `previous_token`: optional; removed only if it belongs to the same user.
- A token already present for a stale previous account is reassigned to the
  current authenticated user.
- Response `200`: `{"message": "Device registered"}`.
- Invalid body returns `422`; missing/invalid auth returns `401`/`403`.

## Unregister a device token

`POST /api/notifications/devices/unregister`

```json
{"token": "<FCM registration token>"}
```

- Deletes the token only when owned by the current user; repeated calls are
  idempotent.
- Response `200`: `{"message": "Device unregistered"}`.

## FCM payload contract (data-only server send)

Server notifications use data-only FCM messages; the Android native service
displays one notification and routes taps.

| Key | Value |
|---|---|
| `type` | `waitlist_promoted`, `activity_reminder` or `activity_published` |
| `activity_id` | internal numeric activity ID as string |
| `title` / `body` | short generic display text; activity title only |

No email addresses, phone numbers, student numbers, user IDs or one-time
verification/reset codes are included. Android resolves current events to the
existing student activity-detail route (`?id=<activity_id>`); unsupported or
missing targets fall back to student home. Authentication code emails remain
email-only and have no push flow.
