# ADR-0026: Rate-Limited Notification Email Queue

## Status
Accepted

## Context

Waitlist promotions and three-hours-before reminders fan out one notification
per student ([ADR-0024](0024-waitlist-promotion-email-channel.md),
[ADR-0025](0025-attendance-reminder-notification.md)). Browser push already
respects Webpushr's ~1 request/second limit through a single in-process queue
(`webpushr_service._push_worker`), but notification email was sent inline: each
background task called the provider immediately, with no local pacing and no
retry handling for a provider `rate_limit` response. A burst of promotions
could therefore exceed the email provider's send rate and lose messages.

Requested behavior (user decision, 2026-11-27): apply the same deliberate
"slow down" to email that push already has. SMS is explicitly out of scope.

## Decision

- Add a second in-process queue in
  [`email_service.py`](../../app/services/email_service.py), mirroring the
  Webpushr worker: one worker drains jobs serially, spacing sends by
  `EMAIL_SEND_INTERVAL_SEC` (default 1.0s). Bounded by `EMAIL_QUEUE_MAXSIZE`
  (default 10000); a full queue drops and logs rather than blocking.
- Split provider dispatch into `_send_email_detailed() -> _EmailOutcome`
  (`SUCCESS` / `RATE_LIMITED` / `FAILURE`) and keep `_send_email() -> bool` as a
  compatibility wrapper, so existing direct callers and tests keep the old
  contract. SendCloud HTTP 429 / rate-limit bodies and Resend SDK 429 errors
  classify as `RATE_LIMITED`; other failures are not retried.
- `_deliver_email_with_retry()` retries only `RATE_LIMITED`, with exponential
  backoff (`EMAIL_RETRY_BASE_DELAY_SEC * 2^(attempt-1)`) up to
  `EMAIL_MAX_RETRIES` (default 3), then drops and logs.
- `notification_service` now calls `enqueue_waitlist_promoted_email()` and
  `enqueue_activity_reminder_email()` instead of the inline send helpers. The
  public inline helpers remain for direct/non-burst callers.
- The worker starts and stops with the app lifespan in
  [`main.py`](../../app/main.py), draining up to `EMAIL_SHUTDOWN_DRAIN_SEC` on
  shutdown, matching push behavior.
- Authentication emails (verification, password reset) stay immediate: they
  are user-triggered, low volume and latency-sensitive, and are not part of the
  notification burst.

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

Alternatives considered:

| Option | Verdict |
|---|---|
| Reuse `send_email_background()` for notification emails | Rejected: it still fires each provider call immediately; no pacing or rate-limit classification. |
| Persist jobs in PostgreSQL / Redis for durable retry | Rejected for now: larger change, no new durability requirement; matches the documented in-memory limitation already accepted for push. |
| Throttle all emails including verification/reset | Deferred: those are low-volume and latency-sensitive; only burst notifications need pacing. |
| Retry every provider failure | Rejected: only a rate limit is transient; hard failures would waste capacity and duplicate sends. |

## Consequences

- Notification emails are paced and retried the same way as push; a burst
  stacks up and drains instead of being dropped by the provider.
- The return value of `notify_waitlist_promoted` /
  `notify_activity_reminder` is still SMS-based, so this change does not alter
  registration behavior.
- The queue is in-memory and per-process: a hard restart loses queued emails,
  and multiple API worker processes each get their own 1/sec queue. This is
  identical to the Webpushr caveat and is unchanged by this decision.
- Provider rate-limit classification depends on SendCloud returning HTTP 429 or
  a body containing "rate limit"/"too many requests", or the Resend SDK
  exposing a 429 status. An unrecognized variant is treated as a hard failure
  and logged.
- Tests cover drain ordering, retry-then-success, drop-after-max-retries,
  full-queue behavior, provider classification and the boolean compatibility
  wrapper. No benchmark was run: the pacing interval is a configuration
  default, not a measured provider requirement.

Date: 2026-11-27
