# Campusly branded transactional emails — 2026-12-18

Date / milestone / ticket: 2026-12-18 / product email branding / user-authorized change (not a research milestone).

Goal and hypothesis: replace bare/old-blue transactional email HTML with the Campusly visual identity (signature gradient `#E63946 -> #FF8C42`, app icon logo, wordmark and tagline "Your campus life, one tap away") across verification, password reset, waitlist promotion and activity reminder emails, without changing SMS/push wording or provider behavior.

State before change: `app/services/email_service.py` built inline HTML per email with blue (`#2563eb`) or red (`#dc2626`) accents, no logo, no tagline and no shared footer; sender/app name had already been changed to Campusly in `.env`/`config.py`.

What I changed:
- Added `app/services/email_templates.py`: table-based branded shell containing gradient header, 50x50 logo (`EMAIL_LOGO_URL` or `FRONTEND_BASE_URL/static/icon-192.png`), Campusly wordmark/tagline, content card, "— The Campusly Team" signature, gradient bottom accent bar, footer, optional gradient CTA button.
- Updated `email_service.py`: verification and password-reset use `render_code_email()`; plain-text notification wrappers use `render_notice_email()` with escaped message, heading (`Registration update` / `Activity reminder`) and "Open Campusly" CTA. Auth/notification subjects and SMS/push text unchanged.
- Added `EMAIL_LOGO_URL` setting (default empty = derived frontend static path); updated env examples, setup guide, authentication feature doc, ADR-0029 and README index.
- Added `tests/test_notifications/test_email_branding.py`.

Observed behavior (logs or evidence, redacted):
- `.venv/bin/python -m pytest tests/test_notifications -q` → 85 passed in 1.16s.
- `.venv/bin/python -m pytest tests/test_notifications tests/test_auth -q` → 112 passed in 19.29s.
- Current settings resolve logo to `https://ncams.tech/static/icon-192.png` (curl earlier returned HTTP 200 image/png).
- Live SMTP preview email `Campusly — Email design preview` sent to `SMTP_USER` returned `success`; HTML preview saved at `/tmp/opencode/campusly-email-preview.html`.
- Follow-up user feedback: outer `#F5F5F5` panel looked like an off grey box in the mail client. Changed `BRAND_BACKGROUND` to `#FFFFFF` (white outer canvas, keeping the card border/gradient), added a test asserting no `#F5F5F5`, reran `tests/test_notifications` → 85 passed, and sent a refreshed preview `Campusly — Email design preview (white background)` → `success`.

Failures / root cause / alternative explanations: no test failures. Limitations: remote logo requires image loading in email client (alt text/wordmark fallback when blocked); client rendering beyond generic table/inline-style email HTML was not tested across all clients; CTA links point to `FRONTEND_BASE_URL`.

How I verified the fix: new branding tests assert verification, reset, notification and queued-promotion HTML contain Campusly/gradient/logo/tagline, escaped activity text, no "CAMS", and respect `EMAIL_LOGO_URL` override. Existing notification queue/provider tests still pass.

Before/after measurements (if any): none.

Diagram updated (path): `docs/decisions/0029-campusly-branded-transactional-emails.md` (Mermaid render flow).

What remains unknown: rendering in Gmail/Outlook/Foxmail in dark mode and with remote images blocked; whether user wants further design tweaks after seeing the preview.

Live use-case previews after white-background refinement: sent the real branded templates through SMTP to `SMTP_USER` for verification (`482917`), password reset (`731024`), waitlist promotion and activity reminder using sample activity "Campusly Launch Workshop" (runtime `RESEND_DAILY_LIMIT=0` only for the preview process); all four returned `True`/accepted by SMTP.

Follow-up: removed the inline frontend URL from notification email text (`_email_notice_text` strips only a trailing `FRONTEND_BASE_URL` and its separator) because the "Open Campusly" CTA covers navigation; SMS/push message builders still include the URL. Also stripped the leading `Campusly: ` prefix from email notices and ensured the visible notice ends with sentence punctuation. Added regression tests; `tests/test_notifications` → 92 passed.

Next smallest test: inspect the live preview email in the user's inbox and adjust colors/spacing/content if requested.
