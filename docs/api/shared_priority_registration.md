# Major and academic-level priority registration

## Configuration

Use the existing activity creation API. Both preference lists are optional and
can be selected together:

```json
{
  "priority_departments": ["AI", "CST"],
  "priority_academic_levels": ["MASTER", "PHD"],
  "registration_open": "2026-12-01T00:00:00Z",
  "registration_close": "2026-12-10T00:00:00Z",
  "requires_approval": false
}
```

Academic levels are `BACHELOR`, `MASTER`, `PHD`; selected values are equally
preferred. Lists are deduplicated and invalid values rejected. Activity responses
derive `priority_mode`: `NONE`, `MAJOR`, `ACADEMIC_LEVEL`, or `COMBINED`.
Department-only clients remain supported. Empty lists retain immediate ordinary
registration and its existing capacity limits.

Priority activities require valid opening/closing times. Closing must satisfy
the existing session lockdown rule and precede the withdrawal deadline.
Preferences cannot be edited after publication. Manual questionnaire approval is
a separate flow and cannot be combined with priority allocation. Supported edits
to closing time reschedule unfinished allocation; finalized priority activities
cannot reopen allocation through that endpoint.

`/me` student profiles expose nullable `academic_level`, inferred from the stored
university ID, never the database student ID. Inference requires 12 ASCII digits,
year 1900–2099, fifth digit in `1,2,3,4,5,7,8,9`, and sixth digit `1` (PHD), `2`
(MASTER), or `3` (BACHELOR). Anything else is unknown. This is classification,
not verification of identity or enrollment. Unknown levels can still apply and
receive major preference.

## Application and pending UI

Continue using `POST /api/activities/{id}/register`, including the existing
optional member invite parameter. Priority application acceptance returns:

```json
{
  "status": "PENDING_PRIORITY",
  "ticket_number": 42,
  "waitlist_position": null,
  "final_position_at": "2026-12-10T00:01:00Z",
  "allocation_finalized": false,
  "priority_finalized_at": null
}
```

This example omits the existing identity, timestamp, message and match fields.
Show **Application pending allocation**. Acceptance promises neither a seat nor
a waitlist position. All eligible students may apply until closing, regardless
of seat limits or whether a waitlist is enabled/full. Tickets and acceptance
timestamps are stable on duplicates. Reapplication after withdrawal is prohibited.

Use the existing status endpoint, `GET /api/activities/{id}/for-student`.
Its `registration_status.user_state` includes `PENDING_PRIORITY` and
`NOT_SELECTED`. `final_position_at` is the **scheduled** allocation time,
closing + 60 seconds. A countdown reaching zero does not mean allocation has
committed: use `allocation_finalized` and nullable `priority_finalized_at`.
Scheduler delays leave persisted applications pending. `is_pending` continues
to describe Redis-to-PostgreSQL persistence lag, independently of allocation.

The existing PostgreSQL authority after closing is retained, as requested.
Consequently, a Redis-only application can be temporarily absent from a
post-close read until the worker persists it. Before closing, receipt overrides
still show accepted queued applications. After allocation, stale receipts do
not override PostgreSQL outcomes.

Use `actions.can_withdraw` and the existing withdrawal endpoint for a pending
application, including before worker persistence. Pending applications appear in
registration lists with their status; they do not count as confirmed
participants or qualify for attendance. Student lists expose
`total_pending_priority`; president lists expose `pending_priority_count`.

## Allocation and later actions

Allocation preserves existing confirmed seats. Pending applications rank by:

1. Validated member invite (existing compatibility tier).
2. Selected academic-level match.
3. Selected major match, using existing department matching.
4. Original Redis acceptance time, then ticket number.

Match flags are snapshotted at acceptance. Later profile edits do not reorder
applications. Empty preference lists make their criterion neutral.

Final public states are `REGISTERED`, `WAITLISTED`, or `NOT_SELECTED`. The
underlying waitlist model still uses `WAITING`, and the ordinary immediate
registration response continues to use `WAITLIST`. `NOT_SELECTED` is allocation
overflow, distinct from voluntary withdrawal and manual-review rejection.
Unlimited seats confirm everyone; disabled waitlisting rejects overflow;
an unlimited waitlist admits every remaining applicant.

Continue using existing withdrawal, cancellation, leave-waitlist and expiry
flows. Waitlist positions and promotions retain the stored final allocation
order. List counts distinguish confirmed participants from pending applications.

## Operations and migration

Apply Alembic revision `d41c82f790ab` before running the updated API, scheduler,
and worker. It adds enum states `PENDING_PRIORITY`/`NOT_SELECTED`, academic-level
configuration, the shared completion timestamp, acceptance metadata and waitlist
rank. It does not convert existing confirmed registrations into pending ones.
Deploy the worker/API changes together; an old worker does not understand the
new pending state. No production or staging migration is run by this change.

The one-minute buffer deliberately assumes modest volume and a healthy worker.
It is not a worker-drain guarantee. Transient persistence failures remain in the
existing consumer group's pending list and are reclaimed in bounded batches
after 30 seconds of idleness. An application persisted after allocation commits
is retained as pending and logged for reconciliation. It neither silently gets
a seat nor triggers reallocation. Inspect these logs and durable pending records
on finalized activities when recovering from a worker/database outage.

Allocation commits outcomes and `priority_finalized_at` together under the
activity lock. Failures roll back and are retried; startup recovers unfinished
priority jobs, including jobs missed during downtime. The patch makes no
large-scale traffic or throughput guarantee.
