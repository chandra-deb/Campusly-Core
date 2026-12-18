# ADR-0028: Resend Daily-Quota Fallback to University SMTP

## Status
Accepted

## Context

CAMS sends transactional authentication and notification email through the
provider selected by `EMAIL_PROVIDER` ([email_service.py](../../app/services/email_service.py)).
The Resend account is limited to roughly 100 emails per day. The university
mailbox has a higher daily allowance and supports sending as an allowed alias
(`campusly@nuist.edu.cn`), while the applicant's outreach campaign is finished
and no longer needs the mailbox budget.

Requested behavior (user decision, 2026-12-18): keep the design simple. Use
Resend until it has reached 99 sends for the day, then switch to university
SMTP (for the rest of that day) for both authentication and notification email.
Do not track or cap SMTP sends, and do not add categories, quota timezones, or
per-email expiry rules.

## Decision

- Add `smtp` as a provider (`EMAIL_PROVIDER=smtp`) using stdlib `smtplib` with
  `SMTP_SSL` on `SMTP_HOST:SMTP_PORT` (default `smtp.exmail.qq.com:465`) in a
  worker thread. HTML messages are built with `EmailMessage`/`formataddr`;
  `SMTP_FROM_EMAIL` selects the sender alias and defaults to `SMTP_USER`.
- When `EMAIL_PROVIDER=resend` and SMTP credentials are configured, route both
  auth and notification email through a Resend daily counter:
  - `RESEND_DAILY_LIMIT` (default `99`) is checked against a Redis key
    `email:resend:daily:{YYYY-MM-DD}` (UTC day) with a TTL to the next UTC
    midnight + 60s. A Lua script atomically rejects when the count is already
    at the limit, otherwise increments it. The shared key keeps multiple API
    worker processes from each spending 99 sends.
  - If the limit has been reached, send via SMTP with no SMTP counter.
  - If Resend returns a rate-limit outcome, pin today's key to the limit and
    fall back to SMTP for that email immediately.
  - If the quota store is unavailable (Redis error), route to SMTP rather than
    spend untracked Resend quota. When the app Redis client is absent (standalone
    script/tests), use a process-local daily counter. If `RESEND_API_KEY` is
    empty while SMTP is configured, route straight to SMTP without reserving
    quota.
  - SMTP messages include `Date` and `Message-ID` headers derived from the
    sender domain for RFC 5322/deliverability hygiene.
  - A Resend hard failure is returned as `FAILURE` without trying SMTP; the
    existing error/drop behavior and logs remain.
- When `EMAIL_PROVIDER=resend` and SMTP is not configured, Resend behavior is
  unchanged (no counter/fallback). Missing SMTP credentials retain the existing
  local-development behavior of logging the email body instead of sending.
- SMTP 4xx `SMTPResponseException` codes and all-4xx
  `SMTPRecipientsRefused` responses classify as retryable rate limits for the
  notification queue; 5xx/authentication/SMTP/connection errors classify as
  hard failures. No database migration is required.

```mermaid
flowchart LR
    E[Auth or notification email] --> R{EMAIL_PROVIDER=resend<br/>and SMTP configured?}
    R -->|no| P[Existing provider path]
    R -->|yes| Q{Resend daily count<br/>below RESEND_DAILY_LIMIT?}
    Q -->|yes| S[Send via Resend]
    S -->|rate limited| M[Pin day exhausted]
    M --> T[Send via SMTP]
    S -->|success/failure| D[Return outcome]
    Q -->|no / Redis unavailable| T
    T --> D
```

## Consequences

- Resend usage stops at 99 counter reservations per UTC day per shared Redis
  store; SMTP carries the rest for both auth and notification emails. SMTP
  usage is intentionally uncapped and untracked.
- The Resend counter counts reservation attempts, not confirmed provider
  deliveries; this is conservative and keeps quota enforcement atomic.
- The university mailbox's sender alias must be allowed by the mailbox setup.
  Staging/production must set `SMTP_USER`, `SMTP_PASSWORD` and
  `SMTP_FROM_EMAIL` (plus valid Redis access) to activate the fallback.
- Tests cover quota routing, auth sharing the pool, Resend rate-limit pinning,
  Redis-unavailable fallback, process-local fallback, SMTP message construction,
  transient/auth/missing-credential SMTP outcomes. A live SMTP self-test using
  `campusly@nuist.edu.cn` was accepted by the SMTP server; Resend live behavior
  and recipient-side SPF/DKIM rendering remain unverified here.
- Not part of a research milestone: no Cloud/ML report metric changed.
