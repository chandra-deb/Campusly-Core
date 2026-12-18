# Core FCM push notifications — 2026-12-18

Date / milestone / ticket: 2026-12-18 / Core product maintenance (not a new messaging research milestone) / owner-authorized cross-repo feature.

Goal and hypothesis: add Android FCM push as an additional channel for Core waitlist-promotion, activity-reminder and published-activity notifications without changing email/SMS/Webpushr behavior, without exposing PII/one-time codes, and without duplicate sends across the five Gunicorn workers.

State before change (commit / environment): CAMS `staging` at `807653d`; `cams-h5` `origin/main` at `8142aaa` plus Android compatibility/native-scanner branch merged locally (`85eb2fe`). Backend notification channels were SMS/email/Webpushr; device tokens were not stored; each Gunicorn worker started APScheduler and rescheduled pending jobs, so reminders could duplicate. Local environment: Python `.venv` 3.14.3 / pytest 9.0.1, Node 24.14.1, Docker available, HBuilderX 5.34 CLI present but not running/logged in, no Android device attached.

What changed:

- **Backend CAMS branch `feat/core-push-notifications`:**
  - Models/migration `9f3a6c2e8b41`: `push_devices`, `notification_deliveries`, `scheduler_job_claims`.
  - Authenticated endpoints `POST /api/notifications/devices` and `POST /api/notifications/devices/unregister` with validation, token reassignment on stale owner, scoped `previous_token` cleanup and idempotent unregister.
  - `app/services/fcm_service.py`: FCM HTTP v1 data-only sender, OAuth RS256 service-account JWT + cached access token, `FCM_ENABLED=false` default, `FCM_SERVICE_ACCOUNT_FILE=/run/secrets/fcm-service-account.json` + optional `FCM_PROJECT_ID`, invalid/unregistered token classification, failure-safe logging. `.env.example`, `.env.staging.example`, `.env.prod.example` placeholders added.
  - `notification_service.py`: FCM added alongside existing channels for waitlist promotion, activity reminder and published-activity fan-out (all active users with tokens); auth verification/password-reset codes explicitly excluded; delivery ledger claims prevent duplicate email/SMS/Webpushr/FCM sends per event/channel/recipient.
  - `scheduler_service.py`: stable per-run claim keys for attendance reminders, waitlist expiration, priority finalization, block consumption and block-sweeper ticks; claims stored in `scheduler_job_claims`; priority retries release their claim. No SMQ introduced.
  - Tests added: `tests/test_notifications/test_fcm_service.py`, `test_fcm_notifications.py`, `test_push_devices.py`, `test_delivery_ledger.py`, `tests/test_scheduler/test_job_claims.py`; existing notification/scheduler tests updated for claims and stable job args.
  - Docs: ADR-0028, this log, blog 004, Cloud report section, architecture diagram, milestone note.
- **Android cams-h5 branch `feat/core-push-notifications`:**
  - Merged `fix/android-webview-compat-native-scanner` `83446fe` into the feature branch with non-Android conflict resolved to main behavior; added local commit `610d705` with FCM plugin `src/uni_modules/cams-fcm/**`, `src/nativeResources/android/google-services.json`, `fcm.service.ts`, consent/lifecycle services, notification API client, APP-PLUS wiring, Android manifest `POST_NOTIFICATIONS`, Me-page toggle, first-launch consent dialog, token refresh/logout cleanup, tap/cold-start routing, static config and lifecycle tests.
  - Dependencies pinned `firebase-messaging:24.1.2`, `core-ktx:1.13.1`, `google-services:4.4.3` for compatibility with minSdk 21 and HBuilderX compile toolchain (firebase-messaging 25+ raised minSdk to 23; 26+ requires minSdk 24/Kotlin 2+).
  - 520 client tests pass; type-check passes; H5 build and Webpushr build regression pass.

Observed behavior (logs or evidence):

- Backend targeted notifications/scheduler run: `.venv/bin/python -m pytest tests/test_notifications tests/test_scheduler -q` → **104 passed** (25.13s) after implementing all new tests; earlier baseline run was 77 passed before new tests.
- Migration verification (disposable PostgreSQL): upgrade to `head` (`9f3a6c2e8b41`), downgrade to `7c1f2d9e4a6b`, then upgrade to `head` again → `migration upgrade/downgrade/upgrade ok`; all three new tables present, absent after downgrade, present again after re-upgrade.
- Backend regression coverage (split because one uninterrupted run hit the shell's 15-minute timeout at 53% with no failures observed under high desktop/Docker load):
  - `.venv/bin/python -m pytest tests/test_teams/test_team_registration.py -q` → **38 passed** (104.97s).
  - `.venv/bin/python -m pytest tests/test_teams/test_timer_and_mode_guards.py tests/test_volunteer_current_assignment.py tests/test_walk_in_attendance.py -q` → **44 passed** (41.56s).
  - `.venv/bin/python -m pytest tests/test_writing -q` → **235 passed, 1 skipped** (304.83s; skipped browser test is pre-existing).
  - Rest-of-suite run (all other test files) → **367 passed** (446.20s).
  - Combined regression coverage: **684 passed, 1 skipped** across all 685 collected tests; warnings are existing SQLModel/Pydantic/SQLAlchemy deprecation notices plus the new `session.execute` deprecation warnings from the ledger/claim services (no failures).
- Client: `npm test` → **520 passed, 0 failed** (166.5s, Node 24.14.1). `npm run type-check` → exit 0. `npm run build:h5` → DONE; `node --test tests/webpushr-build.test.mjs` → **9 passed**.
- Client app-plus build attempt: `npm run build:app-plus` first failed with `Cannot find module: @dcloudio/uni-uts-v1` due missing optional local native binding `@dcloudio/uts-linux-x64-gnu`; after a local non-committed forced install attempt (npm libc platform check), build failed with `createUniXKotlinCompilerOnce is not a function`. No APK, Kotlin compilation or device verification was claimed.
- `adb devices` reported no attached devices; HBuilderX CLI was installed at `/home/chandra/opt/HBuilderX/cli` but not open/logged in.

Failures / root cause / alternative explanations:

- Existing smoke tests initially failed because Gunicorn-worker duplication was real in code: each worker scheduled the same attendance reminder with no shared claim; fixed by persistent delivery ledger + scheduler job claim tests.
- One uninterrupted `pytest -q` attempt was terminated by the shell's 15-minute timeout at 53% under high machine load (few/no failures observed before termination); the suite was then split into the four commands above covering all 685 collected tests with 684 passed and 1 pre-existing skip. No test failure was caused by the change.
- Existing fake-session notification unit tests failed when ledger claims touched the DB; updated test harnesses to patch claim/mark boundaries for pure unit tests, while new integration tests exercise the real PostgreSQL ledger.
- App-plus build remains blocked by local UTS native compiler binding/toolchain issues, not by an observed TypeScript/test failure; H5 build is independent and passed.
- Client merge conflict in `activity-detail.vue` was Android-compat related (`getPublicWebOrigin` adapter import); resolved keeping Android-related branch import and main template (which does not render the old reflections component). A profile test mock needed `sessionHydrationError` after the merged branch cleared it; fixed in `aa5446b`.

How verified:

- New automated tests cover: token registration/reassignment/unregister isolation and validation; migration/ledger unique claims; FCM OAuth assertion signing + mocked HTTP send payload/headers/error classification/invalid token removal; notification channel independence + duplicate suppression; scheduler job claims; client first-launch consent/login gating/Me toggle, permission check/request, token refresh/logout cleanup, failure handling, route mapping incl. cold-start tap; static Android plugin/config/wiring guardrails; H5 Webpushr regression.
- Not verified: real Firebase service-account OAuth/FCM delivery, Android native compile/APK, real-device notification display/tap/cold start (no credentials/device/build toolchain).

Diagram updated (path): `docs/decisions/0028-core-fcm-push-notifications.md` and `docs/engineering/ARCHITECTURE.md` (core notification flow Mermaid diagram).

What remains unknown / next smallest test:

- Mount a real service-account secret file at `FCM_SERVICE_ACCOUNT_FILE`, set `FCM_ENABLED=true` on a staging-like environment, register a synthetic Android token and trigger a waitlist promotion/reminder/publish; confirm FCM HTTP response, invalid-token cleanup and one notification on device.
- Produce a real app-plus APK in a working HBuilderX/UTS environment and verify POST_NOTIFICATIONS on Android 13+, foreground/background display, tap deep link and cold start on a real device.
- Verify mainland-China Google-services reachability limitation remains an explicit owner-accepted exclusion (no workaround implemented).
- Team scheduler jobs are protected by database idempotency and the delivery ledger, not individual job claims; if future measurements demand it, extend claims to team reconciliation.

Remaining real-device / custom-base build steps (not performed here):

1. Install a matching HBuilderX/UTS native compiler toolchain (this environment had HBuilderX 5.34 CLI but the local npm `@dcloudio/uts-linux-x64-gnu` binding was missing/incompatible; `npm run build:app-plus` did not complete). Run `npm run build:app-plus` and/or open HBuilderX and package with `hbuilderx/android-pack.json` (`package com.campusly.app`), ensuring the `cams-fcm` plugin's `google-services` project plugin and `src/nativeResources/android/google-services.json` are applied to a custom base/APK.
2. Install the APK on an Android device with Google Play services; on first launch verify the consent dialog appears before login, then after login/opt-in verify Android 13+ `POST_NOTIFICATIONS` prompt, `POST /api/notifications/devices` registration in backend logs, foreground/background notification display once, tap navigation to activity detail, and cold-start tap navigation. Test logout unregister + native token deletion.
3. On the backend host/container mount the Firebase service-account JSON at `/run/secrets/fcm-service-account.json` (or set `FCM_SERVICE_ACCOUNT_FILE`), set `FCM_ENABLED=true`, and verify FCM HTTP v1 acceptance/invalid-token cleanup on staging with synthetic accounts and test activities only.

Commit hashes: CAMS backend implementation/tests `ab0644e` (this documentation commit follows on `feat/core-push-notifications`); cams-h5 feature commit `610d705` and build-doc commit `9105067` on `feat/core-push-notifications` (merge commit `85eb2fe`, based on `origin/main` `8142aaa`).
