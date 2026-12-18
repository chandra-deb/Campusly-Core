# Adding Android push without duplicating notifications — Campusly Engineering Diary

**Milestone:** Core product maintenance (not a new messaging research milestone) · **Date:** 2026-12-18 · **Status:** Draft / real device verification pending

## The real problem

Campusly already told students about waitlist promotions and three-hour activity reminders by SMS, email and Webpushr browser push. The Android app had no FCM token registration, so students using the APK could miss notifications when the browser/PWA was not active. An earlier prototype called FCM from the app but requested OS permission unconditionally at launch, never uploaded tokens to CAMS, and could not route a notification tap or cold start.

At the same time, the backend runs `gunicorn -w 5`. Every worker started the in-process APScheduler and reconstructed all pending jobs, so an activity reminder could be dispatched by all five workers. Adding a fourth channel would have multiplied that duplication unless delivery itself became idempotent.

## First principles

Two separate problems need two separate guarantees:

1. **Reach the device:** a device token belongs to an authenticated user and a physical app install. The client must only ask for OS permission after privacy consent and login, upload the token after login/refresh, and unregister/delete it on logout. A generic payload with an internal activity ID lets the app open the right existing page without putting email, phone or student numbers in push data.
2. **Send once per event:** a unique database row per `(event, activity, recipient, channel)` claimed before the provider call makes duplicate workers harmless. A second unique claim per scheduled job run stops five workers from executing the same due reminder in the first place.

Push delivery is best-effort outside the transaction critical path: provider failures are logged, never raised into registration/withdrawal/publish flows.

## Before / after architecture

```mermaid
flowchart LR
    W[Gunicorn worker pool] -->|job claim| J[(scheduler_job_claims)]
    W --> N[Notification service]
    N -->|claim per channel| L[(notification_deliveries)]
    L --> S[SMS]
    L --> E[Email queue -> provider]
    L --> P[Webpushr queue -> provider]
    L --> F[FCM HTTP v1 sender]
    F -->|OAuth service account| G[(Google FCM)]
    G --> A[Android cams-fcm plugin]
    A -->|one native notification| U[Notification tap / cold start]
    U --> R[Existing app route]
    D[Me toggle + first-launch consent] --> A
    D --> API[POST /notifications/devices]
    API --> T[(push_devices)]
```

## Options and tradeoffs

| Decision | Chosen | Why |
|---|---|---|
| FCM API | HTTP v1 + service-account OAuth | Current FCM API; no legacy server keys; private key lives in a mounted secret file, feature disabled by default. |
| Payload shape | Data-only + native `NotificationCompat` display | One displayer (no system/app duplicate), custom tap PendingIntent with numeric internal IDs, deep-link/cold-start control. |
| Android consent | First-launch consent dialog + Me toggle | No OS permission prompt before consent; later changes possible from Me; OS prompt and FCM init wait for login. |
| Published activity | FCM to all active users with devices | Matches existing all-subscriber Webpushr broadcast intent; uses internal activity ID only. |
| Duplicate prevention | Persistent delivery ledger + scheduled-job claims | Works across five Gunicorn workers and retries without introducing SMQ; ledger fails closed if unavailable. |
| Auth codes | Explicitly excluded from push | One-time verification/reset codes remain email-only; never put codes or sensitive PII in push payloads. |

## Implementation notes

- Migration `9f3a6c2e8b41` adds `push_devices`, `notification_deliveries` and `scheduler_job_claims`.
- `POST /api/notifications/devices` upserts/validates an FCM token for the current user and removes `previous_token` only for that user; `POST /api/notifications/devices/unregister` is idempotent and scoped to the current user.
- `notification_service.py` adds FCM beside SMS/email/Webpushr for waitlist promotions, activity reminders and published-activity fan-out. Existing return values and channel behavior stay unchanged.
- `fcm_service.py` signs an RS256 service-account JWT, caches the OAuth access token, sends data-only FCM HTTP v1 messages, and reports `UNREGISTERED`/invalid tokens so they can be deleted. Tests use a generated synthetic key and mocked HTTP; no private key is committed.
- Android `cams-fcm` UTS plugin (Android app-plus only) creates channel `cams_activity_notifications`, checks/requests `POST_NOTIFICATIONS` on API 33+, displays one notification, persists cold-start taps through a broadcast `PendingIntent` receiver and forwards foreground messages to JS without displaying a second notification.
- Client lifecycle (`push-notifications.service.ts`) stores consent locally, syncs only while logged in and opted in, uploads token refreshes with `previous_token`, tolerates network failures, and on logout unregisters with the captured access token then deletes the native FCM token. Payload navigation allows only existing internal routes and falls back to student home.
- Dependencies are pinned for compatibility with the app's minSdk 21/HBuilderX toolchain: `firebase-messaging:24.1.2`, `core-ktx:1.13.1`, `google-services:4.4.3`. Firebase project `campusly-bc142` / package `com.campusly.app` reuses the existing `google-services.json`.

## Verification evidence

- Backend: targeted notification/scheduler suite (including new token/API/FCM/ledger/claim tests) and full regression suite results are recorded in [`docs/engineering-log/2026-12-18-fcm-push-notifications.md`](../engineering-log/2026-12-18-fcm-push-notifications.md).
- Android/H5 client: `npm test` (520 tests), `npm run type-check`, `npm run build:h5` and the Webpushr build regression (`tests/webpushr-build.test.mjs`, 9 tests) passed locally. `npm run build:app-plus` could not complete in this environment (missing/incompatible UTS native compiler binding); no APK or device test was claimed.
- Decision record: [ADR-0028](../decisions/0028-core-fcm-push-notifications.md).

## Limitations and next smallest test

- No real Firebase service-account credential was available, so real FCM HTTP delivery is **PENDING**. Next step: mount a service-account secret, set `FCM_ENABLED=true`, run a synthetic student device registration + waitlist promotion on staging, and inspect FCM/Android logs.
- Android native compilation/APK and on-device foreground/background/tap/cold-start checks are **PENDING** a working HBuilderX/UTS build environment and a real Android device with Google Play services.
- Mainland China Google-services reachability is a known owner-accepted limitation; no external workaround was added.
- No latency or delivery-rate benchmark was run, so this note makes no performance claims.
