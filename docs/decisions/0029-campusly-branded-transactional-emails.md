# ADR-0029: Campusly Branded Transactional Emails

## Status
Accepted

## Context

Transactional emails previously rendered bare HTML with a blue/red accent
(`#2563eb` / `#dc2626`) and no app icon, wordmark or footer. The frontend uses
the Campusly Prosperity Red palette (`#E63946` primary, `#FF8C42` secondary),
the signature gradient `linear-gradient(135deg, #E63946, #FF8C42)`, the
calendar mascot icon (`/static/icon-192.png`) and the tagline "Your campus life,
one tap away". The sender display name and app name were already renamed to
Campusly.

Requested behavior (user decision, 2026-12-18): all CAMS/Campusly transactional
emails should use the Campusly branding, including the signature gradient and
app logo, and must not include the old CAMS name.

## Decision

- Add `app/services/email_templates.py` with a table-based, inline-styled HTML
  shell shared by every transactional email:
  - gradient header banner (`#E63946 -> #FF8C42`, solid `#E63946` fallback),
  - app logo (`<img>` 50x50) with `alt="Campusly"`,
  - "Campusly" wordmark + tagline,
  - content card with title/body, "— The Campusly Team" signature,
  - gradient bottom accent bar,
  - footer with copyright and contextual note,
  - white outer background (no grey canvas box inside the mail client).
- `logo_url()` reads optional `EMAIL_LOGO_URL`; when empty it derives
  `FRONTEND_BASE_URL/static/icon-192.png` (verified reachable on the current
  frontend host). No attachment/API contract changes are needed.
- Verification and password-reset emails use `render_code_email()` with the
  one-time code in a highlighted card; notification emails (waitlist promotion,
  activity reminder) use `render_notice_email()` with the escaped SMS notice
  (minus the trailing `FRONTEND_BASE_URL`, which the "Open Campusly" gradient
  CTA already links to) and that CTA. SMS/push messages keep the URL.
- Subject prefixes and sender display names use `APP_NAME`/`*_FROM_NAME`
  (`Campusly`). No "CAMS" text appears in any email HTML or subject.
- Existing plain-text/SMS message bodies are preserved so SMS, push and email
  still communicate the same notice.

```mermaid
flowchart LR
    A[Auth email<br/>verification / reset] --> T[render_code_email]
    N[Notification email<br/>promotion / reminder] --> U[render_notice_email]
    T --> S[render_branded_email<br/>gradient header + logo + signature + footer]
    U --> S
    S --> P[Email provider<br/>SendCloud / Resend / SMTP]
```

## Consequences

- Every transactional email carries consistent Campusly branding and a
  clickable path back to the app.
- Logo is a remote HTTPS image, so recipients with remote images disabled see
  only the alt text/wordmark; logo availability depends on the frontend static
  URL (override with `EMAIL_LOGO_URL` if needed).
- No database migration or new dependency. Tests cover verification, password
  reset, notification wrapper, queued promotion wrapper, logo URL fallback /
  override, gradient presence, escaping and absence of CAMS text.
- Live verification sends a self-addressed preview through SMTP; rendering in
  every email client is not exhaustively tested.
