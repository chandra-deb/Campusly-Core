# Why we pace notification emails — Campusly Engineering Diary

**Milestone:** M0 maintenance (no new milestone) · **Date:** 2026-11-27 · **Commit:** working tree on top of `9ec420a` (uncommitted) · **Status:** Draft

## The real problem

A promotion or a three-hours-before reminder sends one message per student. SMS
and browser push already had a safeguard: Webpushr allows roughly one request
per second, so pushes go through a single in-process queue that spaces sends and
retries a `rate_limit` response. Email did not. Each notification email was handed
to a fire-and-forget task and sent immediately, so a burst of promotions could
hit the provider all at once. A rate-limited provider would answer with failures
that were only logged — the student would never get the message.

The user asked to keep the same deliberate "slow down" for email too, and to
leave SMS alone.

## First principles

A rate limit is a capacity contract: the provider accepts at most N requests in
a time window. If you send faster, it rejects the excess. Two ways to handle
that:

1. Ignore it and lose messages (what email did).
2. Buffer sends locally, release them at or below the provider's rate, and retry
   the ones the provider still rejects as transient.

A queue with one worker implements option 2. Worked example: three promotions
arrive at once. The worker sends the first, sleeps one second, sends the second,
sleeps, sends the third. If the provider answers "rate limit" for the second, the
worker backs off (2s, then 4s, then 8s) and retries only that one. The student's
registration is unaffected because all of this happens after the database
commit in a background task.

## Before / after architecture

```mermaid
flowchart LR
    N[Notification service] -->|promotion / reminder| EQ[Email queue]
    N -->|per-user push| PQ[Webpushr queue]
    N -->|immediate| S[SMS provider]
    EQ -->|one send / interval| EW[Email worker]
    PQ -->|one send / interval| PW[Push worker]
    EW -->|retry on rate_limit| EP[Email provider]
    PW -->|retry on rate_limit| PP[Webpushr]
    A[Auth service] -->|verification / reset, immediate| EP
```

## Options and tradeoffs

| Option | Advantage | Disadvantage | Evidence |
|---|---|---|---|
| Send inline (old behavior) | Lowest latency | Burst exceeds provider rate; lost emails | Code before change: `notification_service` awaited `send_*_email` directly |
| In-memory paced queue (chosen) | Small change; mirrors push; retries transient limits | Per-process, lost on hard restart | `webpushr_service` precedent; unit tests in `test_email_rate_limit.py` |
| Durable PostgreSQL/Redis queue | Survives restart, shared across workers | New schema, workers, idempotency work | Not required by current staging behavior |
| Pace all emails including verification/reset | Uniform | Adds delay to user-triggered, low-volume auth mail | Auth emails left immediate by design |

## Implementation (and unexpected problems)

- Added five settings to `app/core/config.py` (interval, max retries, backoff
  base, queue size, shutdown drain).
- Split provider dispatch in `email_service.py` into `_send_email_detailed()`
  returning `SUCCESS` / `RATE_LIMITED` / `FAILURE`, and kept `_send_email() ->
  bool` as a wrapper so existing callers and tests are unchanged. SendCloud HTTP
  429 or a rate-limit body and Resend SDK 429 classify as retriable.
- Added `enqueue_waitlist_promoted_email()` / `enqueue_activity_reminder_email()`
  and switched `notification_service` to them. The worker starts and drains on
  app shutdown from `main.py`.
- No test failed; the main care point was keeping the old boolean contract and
  the channel-independence tests intact while changing the email boundary.

## Experiments and observed results

PENDING — no burst benchmark was run. Local verification only:
`tests/test_notifications` (71 passed), `tests/test_auth` (25 passed), full suite
643 passed / 1 skipped. The 1.0s interval is a configuration default copied from
the push queue, not a measured provider limit.

## Lessons and next milestone

The same safeguard should be applied consistently across bursty channels; the
gap was easy to miss because each channel had its own service module. What is
still unsettled: whether a shared, durable queue is worth it once multiple API
workers or restarts are in scope. No new milestone was opened for this change.

## How this updates my coursework

- Cloud report subsection updated: `docs/reports/CLOUD_REPORT_DRAFT.md` §3
  "Notification delivery pacing".
- Decision record: `docs/decisions/0026-rate-limited-notification-email.md`.
- Evidence: `docs/engineering-log/2026-11-27-notification-email-rate-limit.md`,
  `tests/test_notifications/test_email_rate_limit.py`.

## References

- Webpushr API rate-limit behavior: provider documentation (to be linked and
  verified before publication).
- SendCloud / Resend API error documentation (to be collected and verified).
