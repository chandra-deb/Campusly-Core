# ADR-0028: Core Android FCM Push Notifications

**Status:** Implemented for owner review; real FCM delivery and Android device verification are pending.  
**Date:** 2026-12-18

## Context

Campusly already sends Core waitlist-promotion and three-hours-before reminder
notices through SMS, email and Webpushr browser push, and broadcasts newly
published activities through Webpushr. The Android app (`cams-h5`, package
`com.campusly.app`) had an earlier local FCM prototype but no backend token
storage, no login/logout lifecycle, no consent gate, and no tap/cold-start
routing. The backend runs five Gunicorn workers; every worker started
APScheduler and reconstructed the same pending jobs, which could send duplicate
email/SMS/browser pushes for one activity reminder.

Owner decisions for this change:

- Add FCM as an additional channel for Core notifications; keep email, SMS and
  Webpushr behavior unchanged.
- Exclude security-sensitive authentication verification/password-reset codes
  from push payloads and flows.
- Gate Android push behind a first-launch consent dialog plus a Me-page toggle;
  request Android `POST_NOTIFICATIONS` and initialize/register only when logged
  in and opted in.
- Send published-activity FCM pushes to every active user with a registered
  device token (matching the all-subscriber Webpushr broadcast intent).
- Use generic payloads with internal IDs only; tap-through opens existing app
  routes, with student home as fallback.
- Fix cross-worker notification duplication with a persistent delivery ledger
  and scheduled-job execution claims, without introducing a message queue.
- Read backend credentials from a mounted service-account file
  (`FCM_SERVICE_ACCOUNT_FILE`, default
  `/run/secrets/fcm-service-account.json`), disabled by default
  (`FCM_ENABLED=false`); never commit private keys.
- Accept the known China/Google-services delivery limitation by owner decision.

## Decision

### Backend token storage and API

- Migration `9f3a6c2e8b41` adds `push_devices`,
  `notification_deliveries` and `scheduler_job_claims`.
- `push_devices` stores one uniquely-keyed FCM token per physical install bound
  to `users.id` (UUID string). It stores no email, phone or student number.
- Authenticated endpoints:

| Task | Endpoint and body |
|---|---|
| Register/refresh token | `POST /api/notifications/devices` with `{"token": "<fcm>", "platform": "android", "previous_token"?: "<old fcm>"}` |
| Unregister on logout/opt-out | `POST /api/notifications/devices/unregister` with `{"token": "<fcm>"}` |

- `POST /devices` upserts by token; a stale token row from a previous account
  is reassigned to the newly authenticated owner. `previous_token` is deleted
  only when it belongs to the same user. Tokens are validated (10–512 printable
  non-whitespace ASCII characters); only `platform: "android"` is accepted.
- Unregister deletes only the current user's row and is idempotent.
- Tokens reported by FCM as invalid/unregistered are removed from storage.

### FCM sender

- `app/services/fcm_service.py` uses FCM HTTP v1:
  `POST /v1/projects/{project_id}/messages:send` with an OAuth 2.0 access token
  obtained from a service-account RS256 JWT assertion. Access tokens are cached
  in memory until shortly before expiry.
- `FCM_ENABLED=false` by default; missing/invalid credentials or provider
  failures are logged and returned as outcomes, never raised.
- `FCM_PROJECT_ID` overrides the service-account `project_id`.
- Messages are **data-only** (`type`, `activity_id`, `title`, `body`), with
  `android.priority: "HIGH"`. Title/body contain the activity title and short
  notice text; data values contain only the event type and internal numeric
  activity ID. No one-time codes, emails, phone numbers, student numbers or
  user PII are placed in FCM payloads.
- Both security-code email flows (verification and password reset) remain
  email-only and intentionally have no push counterpart.

### Notification event integration

- `notification_service.py` sends FCM alongside the existing channels:
  - `waitlist_promoted`: SMS + email + Webpushr + FCM;
  - `activity_reminder`: SMS + email + Webpushr + FCM;
  - `activity_published`: Webpushr broadcast + FCM fan-out to active users with
    registered Android tokens.
- Existing email/SMS/Webpushr contracts remain; `notify_waitlist_promoted` and
  `notify_activity_reminder` still return the SMS-based boolean and
  `notify_activity_published` still returns the Webpushr-queued boolean.
- All sends stay in fire-and-forget background tasks after the transaction
  commits; provider/network/FCM failures never break registration, withdrawal,
  cancellation, publishing or other request paths.

### Duplicate prevention across Gunicorn workers

- `notification_deliveries` stores one unique
  `event_type:activity_id:recipient_key:channel` row claimed with
  `ON CONFLICT DO NOTHING` before any channel provider call. Only the claiming
  worker sends; status is updated to `sent`/`failed`/`skipped`. The ledger fails
  closed (skips rather than risking duplicate sends) if the claim store is
  unavailable.
- `scheduler_job_claims` stores a unique key per scheduled occurrence. The
  attendance-reminder, waitlist-expiration, priority-finalization, block
  consumption and block-sweeper jobs pass a stable per-run key and skip when
  another worker already claimed it. Priority-finalization retries release the
  claim before scheduling their retry. Team reconciliation remains
  database-lock/idempotent and its promotions are protected by the delivery
  ledger.
- No SMQ or new queue service was introduced; the existing in-process paced
  email/Webpushr queues remain as documented in ADR-0026.

### Android client (`cams-h5`)

- `src/uni_modules/cams-fcm` is an Android app-plus-only UTS plugin with a Kotlin
  hybrid `FirebaseMessagingService`; web stub keeps H5 safe. Dependencies are
  pinned to the newest line compatible with this app's `minSdkVersion 21` and
  HBuilderX compile toolchain: `firebase-messaging:24.1.2`,
  `core-ktx:1.13.1`, `google-services:4.4.3` (Firebase Messaging 25+ requires
  minSdk 23+). Client config reuses
  `src/nativeResources/android/google-services.json` (project
  `campusly-bc142`, package `com.campusly.app`).
- First-launch consent dialog before login stores the choice locally. The Me
  page exposes an Activity notifications toggle for later changes. Android
  `POST_NOTIFICATIONS` (Android 13+ / API 33+) is requested and FCM initialized
  only when the user is signed in and opted in; there is no launch-time OS
  permission prompt before consent.
- `fcm.service.ts` wraps permission check/request, native init, token fetch,
  token deletion, foreground/background message callbacks and notification-tap
  callbacks. `push-notifications.service.ts` owns consent, login sync, token
  refresh upload with `previous_token`, graceful registration failures, logout
  cleanup (unregister using the captured access token + delete native FCM
  token), and payload routing.
- Native `CamsFcm` creates notification channel
  `cams_activity_notifications`, displays one system notification through
  `NotificationCompat` (data-only messages are never auto-displayed, avoiding
  duplicate app/system display), and uses a broadcast `PendingIntent` receiver
  to hand taps to JS. Cold-start taps are persisted in SharedPreferences and
  consumed on app show/launch; foreground-resumed taps use a registered tap
  callback.
- Routing accepts `type` in `waitlist_promoted`, `activity_reminder`,
  `activity_published` plus numeric `activity_id` -> existing student activity
  detail route (`?id=...`). A validated generic resolver also supports
  `route: home`, `route: activity` (numeric id) and `route: attendance`
  (`attendance-scan`). Missing/invalid/external targets fall back to student
  home; raw URLs are never navigated.
- H5 browser push (Webpushr) and H5 builds are unchanged; FCM registration and
  plugin wiring are inside `#ifdef APP-PLUS`.

## Alternatives considered

| Option | Verdict |
|---|---|
| FCM legacy HTTP API/server key | Rejected: deprecated; HTTP v1 service-account OAuth chosen. |
| FCM `notification` + `data` payload | Rejected for current app: system-handled background display makes custom cold-start deep links and duplicate-display control harder; data-only + native `NotificationCompat` gives a single displayer. |
| Me-page-only notification preference | Rejected by owner: first-launch consent dialog before login plus Me toggle chosen. |
| Separate scheduler service / leader election | Rejected for this scope: job claim table preserves existing startup recovery and worker topology. |
| Durable notification queue/SMQ | Rejected by owner/scope: ledger gives per-event idempotency without expanding service infrastructure. |
| Push notifications for verification/password-reset codes | Rejected: codes and sensitive auth flows stay email-only. |

## Consequences and limitations

- **Implemented and locally tested:** token endpoints, migration, FCM sender
  with synthetic key + mocked HTTP, notification channel integration and
  dedupe, scheduler claims, Android adapter/lifecycle/payload tests, static
  plugin config tests, TypeScript type-check and H5 build/Webpushr regression.
- **Pending / not verified:** real FCM delivery requires a real service-account
  secret mounted at `FCM_SERVICE_ACCOUNT_FILE` and `FCM_ENABLED=true`; no real
  credential or device test was performed. Android native compilation/APK and
  on-device notification/tap/cold-start verification remain pending because the
  local app-plus build could not run (missing/incompatible UTS native compiler
  binding) and no Android device is attached. Owner accepted that Google
  services/FCM may be unreachable in mainland China.
- Data-only high-priority FCM delivery is not guaranteed if the user
  force-stops the app or under aggressive OEM battery restrictions; this is
  documented rather than claimed as guaranteed delivery.
- The delivery ledger treats a claimed-but-failed send as consumed (best-effort
  channels do not retry non-rate-limit failures); rate-limit retries inside
  the existing email/Webpushr queues remain unchanged.
- Team scheduler jobs are not individually claimed; database row locks,
  idempotent reconciliation and the delivery ledger prevent duplicate user
  notifications.
