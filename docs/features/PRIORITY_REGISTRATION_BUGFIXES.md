# Priority Registration Bugfix Notes

Last updated: 2026-04-26

This document explains two related bugs found in the priority registration and waitlist promotion flow:

1. Promoted waitlisted students lost their original FIFO timestamp.
2. After priority finalization, non-priority students could be promoted ahead of priority-department students.

The fixes live primarily in:

- `app/services/registration_service.py`
- `tests/test_registration/test_withdraw.py`
- `scripts/reproduce_priority_finalization_bug.py`

## Background

Priority activities let presidents choose departments that should rank higher at `registration_close`.

Example priority departments:

```text
CST, EIE, AI
```

For this activity, final ordering should be:

1. Member invite registrations, if any.
2. Students from CST/EIE/AI.
3. Students from non-priority departments such as OTHERS.
4. Within each group, earlier registration/waitlist time wins.

The Redis registration path intentionally does not solve department priority in real time. It assigns initial `REGISTERED` and `WAITLIST` statuses by capacity and ticket order, then `finalize_priority_registrations()` reorders students when registration closes.

That means there are two important phases:

```text
During registration window:
  Redis / worker records initial REGISTERED or WAITING state.

At registration_close:
  finalize_priority_registrations() reorders by:
    member invite > priority department > time

After finalization:
  withdrawals/cancellations still open seats and call _promote_from_waitlist().
```

The bugs were in the boundary between those phases.

## Bug 1: Promoted Waitlist Students Lost Their Original Time

### Symptom

The earliest waitlisted students could be promoted before finalization, but then demoted during finalization behind later waitlisted students.

Example:

```text
Capacity: 5
Priority departments: CST

Initial registered:
  REG-1  registered_at 09:00:01
  REG-2  registered_at 09:00:02
  REG-3  registered_at 09:00:03
  REG-4  registered_at 09:00:04
  REG-5  registered_at 09:00:05

Initial waitlist:
  WL-01  joined_at 09:00:06
  WL-02  joined_at 09:00:07
  WL-03  joined_at 09:00:08
  WL-04  joined_at 09:00:09
```

If `REG-1` and `REG-2` withdrew before finalization, the system correctly selected `WL-01` and `WL-02` for promotion by FIFO waitlist order.

The old promotion code then created registrations like this:

```python
registration = ActivityRegistration(
    activity_id=activity_id,
    student_id=next_in_queue.student_id,
    status=RegistrationStatus.REGISTERED,
    registered_at=datetime.now(timezone.utc),
)
```

This meant `WL-01` and `WL-02` lost their original `joined_at` times (`09:00:06`, `09:00:07`) and instead received a much later `registered_at`.

When finalization ran, it compared:

```text
Promoted WL-01 registered_at = promotion time, e.g. 15:11:21
Still-waiting WL-03 joined_at  = original time, e.g. 09:00:08
```

So later waitlisted students could appear earlier than the people who were actually first in the waitlist.

### Root Cause

`_promote_from_waitlist()` selected the correct waitlist entry but wrote the wrong timestamp to the new `ActivityRegistration`.

The system already has two timestamps with different meanings:

```text
RegistrationWaitlist.joined_at:
  The student's effective queue time.

RegistrationWaitlist.promoted_at:
  The moment the system moved the student from waitlist to registered.
```

The bug happened because `registered_at` was being used for `promoted_at` semantics.

### Fix

Promoted registrations now preserve the waitlist queue time:

```python
effective_registered_at = ensure_timezone_aware(next_in_queue.joined_at)

registration = ActivityRegistration(
    activity_id=activity_id,
    student_id=next_in_queue.student_id,
    status=RegistrationStatus.REGISTERED,
    registered_at=effective_registered_at,
)
```

The actual promotion moment is still recorded separately:

```python
next_in_queue.promoted_at = datetime.now(timezone.utc)
```

This keeps the two meanings clear:

```text
registered_at = effective ordering time
promoted_at   = audit timestamp for when the promotion happened
```

## Bug 2: Non-Priority Students Could Be Promoted After Finalization

### Symptom

A non-priority `OTHERS` student could appear as `REGISTERED` while many CST/EIE/AI students remained unregistered or waitlisted, even though:

- the activity prioritized CST/EIE/AI,
- no member invite was used,
- no department change happened,
- finalization had already run.

Under the intended rule, this should not happen. Without member invite, `OTHERS` should not beat CST/EIE/AI for a priority activity.

### Why This Could Happen

`finalize_priority_registrations()` correctly sorts the full pool by:

```python
(not reg.used_member_invite, not is_dept_priority, reg.registered_at)
```

So the finalizer itself is not supposed to let `OTHERS` outrank CST/EIE/AI.

The issue was the post-finalization promotion path.

After finalization, students can still withdraw before the withdrawal deadline. A withdrawal opens a seat and calls:

```python
RegistrationService._promote_from_waitlist(...)
```

Before the fix, `_promote_from_waitlist()` always selected the next student like this:

```text
ORDER BY joined_at ASC
```

That is correct for normal activities, but wrong for priority activities after finalization.

### Example

Suppose finalization produced this state:

```text
REGISTERED:
  CST-1
  CST-2

WAITING:
  OTHERS-1  joined_at 20:10:00
  CST-3     joined_at 20:20:00
  EIE-1     joined_at 20:25:00
```

Why would `OTHERS-1` have an earlier `joined_at`? One common reason is that they were initially registered by FCFS during the registration window, then finalization demoted them to the waitlist while preserving their original registration timestamp.

Now `CST-1` withdraws after finalization.

Old behavior:

```text
_promote_from_waitlist() picks earliest joined_at:
  OTHERS-1 wins because 20:10:00 is earlier than 20:20:00.
```

Correct behavior for a priority activity:

```text
_promote_from_waitlist() should rank:
  priority department first, then joined_at.

So CST-3 should be promoted before OTHERS-1.
```

### Root Cause

The finalizer was priority-aware, but the later waitlist promotion helper was not.

That created two different ordering rules for the same activity:

```text
At finalization:
  member invite > priority department > time

After finalization, during withdrawal/cancellation:
  time only
```

The second rule could undo the first rule.

## The Fix

`_promote_from_waitlist()` now checks whether the activity has `priority_departments`.

For normal activities:

```text
FIFO remains unchanged:
  earliest joined_at wins.
```

For priority activities:

```text
priority department first,
then earliest joined_at within the same priority tier.
```

Conceptually:

```python
if activity.priority_departments:
    choose min(waiting_rows, key=(
        not is_student_priority(student.department, priority_departments),
        joined_at,
    ))
else:
    choose earliest joined_at
```

The implemented code also:

- preserves `joined_at` as the promoted registration's `registered_at`,
- sets `is_priority` on the new registration,
- updates the Redis participant receipt with the preserved timestamp.

## Before and After

### Normal Activity

No priority departments:

```text
WAITING:
  A joined 10:00
  B joined 10:05

Withdrawal opens one seat.

Promoted:
  A
```

This did not change.

### Priority Activity

Priority departments are `CST`, `EIE`, `AI`:

```text
WAITING:
  OTHERS-1 joined 10:00
  CST-1    joined 10:05
  AI-1     joined 10:06

Withdrawal opens one seat.
```

Old behavior:

```text
OTHERS-1 promoted because they joined earliest.
```

New behavior:

```text
CST-1 promoted because priority departments outrank OTHERS.
AI-1 remains behind CST-1 because both are priority-tier candidates and CST-1 joined earlier.
OTHERS-1 remains waiting.
```

## Regression Tests

### Timestamp Preservation

Test:

```text
tests/test_registration/test_withdraw.py
test_withdraw_promotes_earliest_waitlisted_student
```

The test now asserts:

```python
promoted_registration.registered_at == original_waitlist_entry.joined_at
```

This prevents the timestamp fairness bug from returning.

### Priority-Aware Promotion

Test:

```text
tests/test_registration/test_withdraw.py
test_priority_activity_withdraw_promotes_priority_department_before_earlier_non_priority
```

Scenario:

```text
Priority departments: CST, EIE, AI

WAITING:
  OTHERS student joined 10 minutes ago
  CST student joined 5 minutes ago

Withdrawal opens one seat.
```

Expected:

```text
CST student is promoted.
OTHERS student remains waiting.
```

This catches the exact class of bug where a non-priority student could sneak back into the registered list after finalization.

### Reproduction Script

Script:

```text
scripts/reproduce_priority_finalization_bug.py
```

Run:

```bash
uv run python scripts/reproduce_priority_finalization_bug.py
```

The script creates a temporary SQLite database and simulates:

1. A priority activity.
2. Some non-priority (OTHERS) students already registered before the activity filled.
3. Full capacity.
4. Waitlisted students including OTHERS entries at the front of the waitlist.
5. Pre-finalization withdrawals.
6. Pre-finalization promotions of OTHERS waitlist entries.
7. Priority finalization.

This scenario is intentionally more realistic than a pure priority-only repro: it includes non-priority students who registered early and then withdrew, which is exactly the kind of messy state that can expose stale promotion/order reconciliation bugs.

Expected fixed result:

```text
Fixed: non-priority waitlist entries were not retained as registered after finalization,
and priority CST waitlist entries replaced them correctly.
```

## Verification Commands

Run the focused withdrawal/promotion tests:

```bash
DEBUG=false uv run pytest tests/test_registration/test_withdraw.py -q
```

Run the standalone reproduction:

```bash
uv run python scripts/reproduce_priority_finalization_bug.py
```

## Operational Notes

### Existing Bad Production Rows

This code fix prevents future incorrect promotions, but it does not automatically repair already-finalized production data.

For an affected activity, developers should inspect:

```text
activity.priority_departments
activity_registrations.status
activity_registrations.registered_at
activity_registrations.used_member_invite
activity_registrations.is_priority
registration_waitlist.status
registration_waitlist.joined_at
students.department
```

Useful questions:

1. Are any non-priority students currently `REGISTERED` with `used_member_invite = false`?
2. Are any priority-department students still `WAITING`?
3. Did the non-priority student come from a `PROMOTED` waitlist entry?
4. Is their `registered_at` equal to an old queue/registration time?

Depending on the activity state, the safest repair is usually to rerun a priority-aware reconciliation for that one activity in a controlled admin script, after backing up the affected rows.

### Remaining Race to Consider

There is one related system risk not solved by this patch:

```text
finalize_priority_registrations() reads from Postgres,
but initial high-concurrency registration events arrive through Redis Stream.
```

If finalization runs before the worker has persisted every Redis event to Postgres, the finalizer can sort an incomplete candidate pool.

That is separate from the two bugs fixed here. A future hardening pass should make finalization either:

- drain/reconcile pending Redis stream events before sorting,
- delay briefly and verify worker lag is zero,
- or rerun reconciliation after worker sync.

## Mental Model for Future Developers

When changing this area, keep this invariant in mind:

```text
For priority activities, every path that fills a registered seat must use the
same ranking rule:

member invite > priority department > original queue time
```

That includes:

- finalization at `registration_close`,
- withdrawal promotion,
- admin cancellation promotion,
- any future manual "promote from waitlist" endpoint.

For normal activities, FIFO by `joined_at` is still the correct rule.

