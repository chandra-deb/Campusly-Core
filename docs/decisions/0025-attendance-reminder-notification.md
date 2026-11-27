# ADR-0025: Three-Hours-Before Attendance Reminder

## Status
Accepted

## Context

Students who are registered for an activity but cannot attend often withdraw
too late. Withdrawals are locked at `start - 1 hour`
([`constants.py`](../../app/core/constants.py)), and the waitlist expires at the
same instant, so a late withdrawal cannot release the seat to someone else.
The app currently tells students about promotions but nothing before the event.

Requested behavior (user decision, 2026-11-27): an **informational** reminder
three hours before the activity starts, to **registered students only**, through
**SMS, email and browser push**, for **all activities**. The message must warn
that a withdrawal locks one hour before the start and that repeated no-shows
may affect future registration, and must include the app link.

## Decision

- Add `ATTENDANCE_REMINDER_HOURS_BEFORE = 3` to
  [`constants.py`](../../app/core/constants.py). The trigger is `start - 3h`,
  leaving a two-hour window before the existing lock and waitlist expiry.
- Add `notify_activity_reminder()` /
  `notify_activity_reminder_background()` to
  [`notification_service.py`](../../app/services/notification_service.py). It
  builds one plain-text notice and sends that same text by SMS and email, plus a
  shorter provider-limited browser push, using the existing provider adapters.
  A missing phone, user email or Webpushr tag skips only that channel; provider
  failures are logged and never raised. The boolean return stays SMS-based.
- Add `send_activity_reminder_email()` to
  [`email_service.py`](../../app/services/email_service.py), sharing the escaped
  HTML wrapper with the promotion email but using its own subject.
- Add an APScheduler `DateTrigger` job `attendance_reminder_{activity_id}` in
  [`scheduler_service.py`](../../app/services/scheduler_service.py). The job
  body queries only `ActivityRegistration.status == REGISTERED`, skips
  cancelled/non-published activities, and dispatches one background
  notification per student.
- Schedule at publish in
  [`activity_service.py`](../../app/services/activity_service.py) for every
  registration mode; cancel or re-schedule on team activity cancellation and
  schedule correction in
  [`team_activity_commands.py`](../../app/services/team_activity_commands.py);
  reconstruct future jobs on startup alongside the other jobs.

Alternatives considered:

| Option | Verdict |
|---|---|
| One-click "withdraw" link in the email | Rejected: needs a signed expiring token endpoint and new authorization surface. Informational only. |
| Automatically block no-shows | Rejected for now: a warning only. Blocks are currently president-initiated with an explicit reason, duration/count and audit trail ([`block_service.py`](../../app/services/block_service.py)). Auto-blocking needs an appeals policy and explicit human authorization. |
| A separate recipient/preference model | Rejected: not required; recipients are derived from current registration state, and no opt-out infrastructure exists yet. |
| Persisted, retryable job store | Rejected for this change: accept the same in-memory APScheduler limitation as waitlist expiration and priority finalization. Overdue reminders are not recovered after a restart. |

## Consequences

- Registered students get a timely, consistent three-channel reminder; students
  who are waitlisted, withdrawn, cancelled or rejected receive nothing.
- Delivery is best-effort, as with promotion: a successful job does not guarantee
  delivery, and a missing channel does not stop the others.
- Recipients are read at job execution time, so students who withdraw before the
  trigger are correctly excluded. Students who register after the trigger do not
  receive a retroactive reminder.
- Start-time changes outside the team correction path are not reflected in an
  already-scheduled job — the same limitation as the waitlist-expiration job.
- The warning says a block *may* follow repeated no-shows; the system does not
  apply one automatically.
- No schema, provider or configuration addition. The notification provider
  boundary and architecture diagrams are unchanged in shape.
- Tests cover message content, all three channels, channel independence,
  recipient selection, trigger time, past-trigger skipping and cancellation.
  Startup reconstruction reuses the same scheduling helpers but is not
  separately tested here.

Date: 2026-11-27
