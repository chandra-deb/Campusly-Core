# ADR-0024: Email Channel for Waitlist-Promotion Notifications

## Status
Accepted

## Context

A waitlist promotion already notifies the student by SMS and browser push
through `notification_service.notify_waitlist_promoted`. Some students have no
usable phone number or no Webpushr subscription, so the same real registration
change can reach them through neither channel. The project already has a
provider-agnostic transactional email service (SendCloud / Resend) used for
verification and password-reset codes.

Goal: add email as a third channel for the **same** promotion notice, without
delaying the withdraw/cancel request or changing registration correctness.

## Decision

- `notification_service.notify_waitlist_promoted` builds the promotion notice
  once with `build_waitlist_promoted_message()` and passes that exact text to
  SMS and email. Browser push keeps its own shorter, provider-limited wording.
- The recipient is the email on the `User` row referenced by `Student.user_id`,
  fetched with a `session.get()` inside the notification's own DB session.
- `email_service.send_waitlist_promoted_email(to, message)` wraps the message
  in HTML (escaped, since the activity title is user-controlled) and delegates
  to the existing `_send_email` provider adapter. No new provider or config
  flag is introduced: email uses the same `EMAIL_PROVIDER` settings as the
  existing transactional emails.
- Email is best-effort and awaited inside the already-background notification
  task. A missing email, a provider failure or a missing `User` row skips only
  that channel. The function's boolean return remains SMS-based for backwards
  compatibility; no caller changes.
- All existing call sites (withdraw, admin cancellation, team promotion) invoke
  the same wrapper after commit, so they gain email without further edits.

Alternatives considered:

| Option | Verdict |
|---|---|
| Separate notification event/table with durable retry per channel | Rejected for now: larger change, no new requirement; existing channels are also fire-and-forget. |
| Build a new subject/body wording for email | Rejected: the requirement is the *same* message; duplicating wording invites drift. |
| Call `send_email_background()` from `notify_waitlist_promoted` | Rejected: that would spawn an untracked nested task from inside a task that is already backgrounded. |

## Consequences

- Students with a user email get a third, independent delivery path for a
  promotion; students without one are unaffected.
- Email delivery is not guaranteed: provider failures are logged only, matching
  SMS/push semantics. Registration success never depends on it.
- In local/dev configurations without provider credentials, `_send_email`
  already logs the message instead of sending it; this behaviour is reused.
- Message content contains the activity title and the app URL, so it stays
  non-sensitive; no participant data is added to the email.
- Tests cover provider payload/escaping and channel independence. No Mermaid
  diagram or milestone checklist change is required: the notification flow and
  its existing provider boundary are unchanged in shape.

Date: 2026-11-27
