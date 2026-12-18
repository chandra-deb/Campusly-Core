# Resend daily-quota fallback to university SMTP — 2026-12-18

Date / milestone / ticket: 2026-12-18 / staging-behavior maintenance / user-authorized change (not a messaging research milestone).

Goal and hypothesis: extend the existing provider switch so CAMS keeps sending when the Resend free daily allowance approaches its ~100/day ceiling. Hypothesis: a Redis-backed daily counter (default limit 99) that routes auth and notification email to the university SMTP mailbox after the threshold, plus immediate fallback on a Resend rate-limit response, adds overflow capacity without adding an SMTP quota tracker.

State before change: commit `807653d` on `staging`. `EMAIL_PROVIDER` supported `sendcloud` and `resend`; Resend sends were uncounted and a `429` in the notification queue retried three times with exponential backoff then dropped. The university SMTP settings live in `find-masters/chandra` (`smtp.exmail.qq.com:465`, client-specific password) and send as an allowed alias.

What I changed:
- `app/core/config.py`: allowed `EMAIL_PROVIDER=smtp`; added `RESEND_DAILY_LIMIT` (default 99) and `SMTP_HOST`/`SMTP_PORT`/`SMTP_USER`/`SMTP_PASSWORD`/`SMTP_FROM_EMAIL`/`SMTP_FROM_NAME`.
- `app/services/email_service.py`: added atomic Redis Lua daily counter (UTC date key with TTL to next UTC midnight + 60s), process-local fallback when app Redis is absent, Resend-rate-limit pinning + immediate SMTP fallback, and stdlib `smtplib.SMTP_SSL` + `EmailMessage`/`formataddr`/`formatdate`/`make_msgid` delivery in a worker thread. Missing `RESEND_API_KEY` with SMTP configured routes directly to SMTP without consuming quota. SMTP 4xx responses (including `SMTPRecipientsRefused` with 4xx recipient codes) are retryable rate limits; 5xx/auth/connection failures are hard failures. Missing SMTP credentials log the body and return success, matching existing local-dev provider behavior. No SMTP quota tracking or categories. `EMAIL_PROVIDER` keeps its existing `sendcloud` default.
- `.env.example`, `.env.staging.example`, `.env.prod.example` and setup/auth/architecture docs updated with the new settings and routing behavior.
- Added `tests/test_notifications/test_email_provider_pool.py` (10 tests) and `docs/decisions/0028-resend-smtp-quota-fallback.md`.

Observed behavior (logs or evidence, redacted): targeted runs with the repo venv (Python 3.14.3, pytest 9.0.1):
- `.venv/bin/python -m pytest tests/test_notifications -q` → 81 passed in 1.58s.
- `.venv/bin/python -m pytest tests/test_notifications/test_email_provider_pool.py -q` → 10 passed in 0.31s.
- `.venv/bin/python -m pytest tests/test_notifications tests/test_auth -q` → 108 passed in 18.19s.
- Live SMTP self-test after creating the NUIST alias: `_send_email_smtp()` with `From: Campusly <campusly@nuist.edu.cn>` to `SMTP_USER` returned `SUCCESS` (SMTP server accepted the message; user inbox/sender rendering not captured here).

Failures / root cause / alternative explanations: no test failures. Known limitations: the counter counts reservation attempts rather than confirmed deliveries; Resend hard failures do not try SMTP (only quota/rate-limit does); the UTC reset assumption for Resend's real limit and live SMTP alias/delivery are not verified by these tests; the SMTP path intentionally has no daily cap per user decision.

How I verified the fix: unit tests use fake Redis (`fakeredis`) and patched provider calls to assert Resend is used up to the limit and SMTP afterwards for both auth and notification, a Resend rate limit immediately pins the day to SMTP, hard Resend failures do not fall back, Redis unavailable routes to SMTP, process-local fallback works without Redis, SMTP builds valid HTML with the configured sender/display name, and transient/auth/missing-credential SMTP outcomes classify correctly. Existing notification and auth suites still pass.

Before/after measurements (if any): none; this is a configuration/behavior change, not an experiment.

Diagram updated (path): `docs/decisions/0028-resend-smtp-quota-fallback.md` (Mermaid routing flowchart).

Review follow-up (PR #110): fixed the order-dependent test that relied on `caplog` after Alembic's `fileConfig` disabled existing loggers (test now captures the logger call directly); routed missing-`RESEND_API_KEY` pool sends straight to SMTP without consuming quota; restricted inline URL stripping to a trailing URL; added SMTP `Date`/`Message-ID` headers; restored the `sendcloud` config default and fixed the provider docs list; removed the unreachable missing-fallback branch; classified 4xx `SMTPRecipientsRefused` as transient; removed double-escaping of `APP_NAME`; added tests for direct `smtp` dispatch and these edge cases. Verified `tests/test_auth tests/test_notifications -q` in the previously failing order → 118 passed.

What remains unknown: real Resend reset semantics/timezone under live traffic, Exmail's actual daily limit and whether recipients see the alias sender cleanly (SPF/DKIM), outbound port 465 availability on the deployment host, and real provider 429/421 behavior. No live Resend email was sent during verification.

Next smallest test: configure staging `.env` with SMTP credentials and run `python scripts/test_sendcloud.py --to <test address>` with `RESEND_DAILY_LIMIT=0` to exercise the SMTP path end to end, then normal limit behavior with a synthetic low limit.
