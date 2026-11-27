# Notification email rate limiting — 2026-11-27

Date / milestone / ticket: 2026-11-27 / ongoing M0 staging-behavior maintenance / user-authorized change (no new milestone opened).

Goal and hypothesis: apply the same deliberate "slow down" to notification email that browser push already has. Hypothesis: draining promotion/reminder emails through a single paced queue with rate-limit backoff prevents a burst from exceeding the provider's send rate, without changing registration logic or SMS.

State before change (commit / environment): `9ec420a`, local repo working tree. Push was already queued at ~1 send/sec via `webpushr_service`; email was sent inline by fire-and-forget background tasks with no pacing or `rate_limit` handling.

What I changed: added `EMAIL_SEND_INTERVAL_SEC`, `EMAIL_MAX_RETRIES`, `EMAIL_RETRY_BASE_DELAY_SEC`, `EMAIL_QUEUE_MAXSIZE`, `EMAIL_SHUTDOWN_DRAIN_SEC` to `app/core/config.py`; added a queue worker, outcome classification and enqueue helpers to `app/services/email_service.py`; switched `notification_service` promotion/reminder email calls to the enqueue helpers; started/stopped the worker in `app/main.py`; added `tests/test_notifications/test_email_rate_limit.py` and updated the two existing notification email tests to patch the new boundary. SMS untouched, auth emails untouched.

Observed behavior (logs or evidence, redacted): targeted runs with the repo venv (Python 3.14.3, pytest 9.0.1):
- `.venv/bin/python -m pytest tests/test_notifications -q` → 71 passed in 0.91s.
- `.venv/bin/python -m pytest tests/test_auth -q` → 25 passed in 16.22s.
- Full regression suite `.venv/bin/python -m pytest -q` → 643 passed, 1 skipped, 9 warnings in 426.00s (exit 0). Warnings are pre-existing Pydantic/SQLAlchemy deprecation notices in unrelated team tests.

Failures / root cause / alternative explanations: no test failures. Design risk identified rather than observed: provider rate-limit responses that do not use HTTP 429 / "rate limit"/"too many requests" wording will be logged as hard failures and not retried.

How I verified the fix: new tests assert in-order draining, rate-limit retry-then-success, drop after max retries, full-queue drop, SendCloud 429 classification and the preserved boolean wrapper contract; existing promotion/reminder tests assert email is now queued while SMS and push channels remain independent.

Before/after measurements (if any): none. The 1.0s interval is a configured default mirroring Webpushr, not a benchmarked provider limit. No experiment was run and no performance claim is made.

Diagram updated (path): `docs/decisions/0026-rate-limited-notification-email.md` (Mermaid flowchart of the two notification queues and the immediate auth-email path).

What remains unknown: real provider 429 behavior for SendCloud/Resend under a genuine burst; multi-worker-process behavior (each process still has its own 1/sec queue); durability across a hard restart (queue is in-memory, same limitation as push).

Next smallest test: with staging credentials and a synthetic burst, log provider responses and confirm the observed rate-limit body shape matches `_looks_rate_limited`; then re-evaluate whether a shared/durable queue is warranted.
