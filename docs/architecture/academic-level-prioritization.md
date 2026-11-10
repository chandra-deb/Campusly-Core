# Academic-level registration prioritization

Implementation date: 2026-11-10. Backend only; see the
[frontend integration contract](../api/academic-level-prioritization.md).
Decision: [ADR 0023](../decisions/0023-academic-priority-allocation.md).

## Existing architecture

`RegistrationService.register_atomic` reads Redis activity config, uses Lua for
capacity/ticket admission, and sends receipts through a Redis stream for DB
persistence. `ActivityService.warm_activity_cache` prepares config, detail,
participant and count keys. None uses the existing FCFS behavior. Major uses
`priority_departments`; its existing finalizer in `scheduler_service.py`
reorders at close using member-invite, department and time tiers. It can move
provisional admitted students to waitlists. This feature does not alter that
algorithm or its existing student contract.

Confirmed registrations are `ActivityRegistration` rows; waitlists are
`RegistrationWaitlist` rows. Attendance, participant listings, capacity counts
and stamps depend on confirmed rows. Manual questionnaire approval is another
existing path and is not combined with the new academic mode.

## Verified NUIST identification

Primary source: NUIST Network and Information Center,
[南京信息工程大学学号、专业、班级编码及名称编写规定和说明](https://nic.nuist.edu.cn/_upload/article/files/ae/18/6e1ffc24496898e9e33764fb8a7b/c4927b22-d8d5-4b04-b85f-08d9dc8bb2cd.pdf),
pages 1–2, accessed 2026-11-10. The document defines a 12-digit ID: positions
1–4 year, 5 category, 6 level, 7–8 major sequence, 9–12 student sequence.
Category 5 is international education. Level codes 1/2/3 mean doctoral,
master's and bachelor's respectively. Other defined levels include nondegree
programs and are outside this feature. The source covers international
education explicitly and supersedes the earlier 2011 rules; its publication
date is not stated in the PDF.

`infer_academic_level` accepts exactly 12 ASCII digits, a conservatively
supported year 1900–2099, and documented nonreserved categories. It returns
`PHD`, `MASTER`, `BACHELOR`, or null. No mapping is guessed for legacy,
malformed, reserved, language, deprecated exchange-level, nondegree or
unsupported formats. Null does not block registration; it receives the
nonpriority tier. `/me` exposes
the inferred value. The enrollment year and year-of-study field are not degree
levels. Synthetic examples in tests are format examples, not real students.

ID inference does not establish identity or validate enrollment. Existing
student-ID account ownership controls still apply; this change does not add an
institutional verification service. A snapshot at submission prevents profile
changes from changing a submitted application's rank.

## Configuration and persistence

Mode is derived from the nonempty configuration list, rather than persisted
twice: no list means `NONE`, departments means `MAJOR`, academic levels means
`ACADEMIC_LEVEL`. Requests accept an explicit matching mode; older clients can
continue sending departments alone. Mixed or mismatching input is rejected.
All nonempty subsets of the three levels are supported, with duplicates
normalized. A database check prevents two modes being configured together.

Migration `d82e4b17c902` adds `activities.priority_academic_levels` (JSON,
nonnullable, default empty), `activities.academic_priority_finalized_at`
(nullable timezone-aware datetime), and `academic_priority_applications`.
There is no legacy data rewrite or PostgreSQL registration-enum change.
Application rows store activity/student IDs, inferred level, priority snapshot,
submission timestamp, outcome, and immutable allocation rank. They have a unique
activity/student key, status check, activity/status/time queue index, and
activity/rank index for queue position queries.

`PATCH /api/activities/{id}/prioritization` is owner/admin authorized and
draft-only. Academic mode requires both registration timestamps, close after
open, close no later than the first-session withdrawal deadline (currently one
hour before start), and no manual approval. The existing close-time update API
rejects changes for published academic activities. Publish validates the
configuration again. Major close-time behavior stays as it was.

## Lifecycle and allocation

1. Submission locks the activity and checks publication, times, organization
   blocks and competition-profile prerequisites. Its durable state is
   `PENDING_PRIORITY`; no confirmed or waiting row exists yet.
2. At or after close, allocation locks the activity, checks its completion
   marker, and sorts pending applications by priority, time and ID.
3. Remaining seats become `REGISTERED`; the next applicants become
   `WAITLISTED` up to the configured waitlist limit. Overflow, including when
   waitlists are disabled, becomes `NOT_SELECTED`. Unlimited capacity confirms
   everyone. Unlimited waitlist accepts all remaining applicants.
4. The transaction commits all outcomes and the completion marker together.
   Failure rolls back the entire allocation. Retrying a committed allocation is
   a no-op. It never demotes a confirmed registration.
5. Pending applications can be withdrawn; they never consume a seat. Confirmed
   withdrawal/cancellation promotes the lowest remaining allocation rank before
   the waitlist deadline. Leaving the waitlist closes that application.
6. At the deadline waiting entries become `EXPIRED`. Recovery does not create
   expired waitlists, and never allocates seats after activity end. Read status
   and API retries/list responses also report overdue queues as expired even
   if housekeeping is delayed.

`REGISTERED` now always means an allocated seat **for academic activities**.
An allocation rank is an audit value, not a live queue position; public
waitlist positions count only remaining waiting entries in rank order. A
withdrawn/cancelled application cannot be resubmitted. A retry returns the
original application/outcome without a new timestamp or FIFO advantage.

## Transactions and recovery

The PostgreSQL activity row is the lock root. Requests reload that row after
locking to avoid stale ORM state after waiting. Uniqueness and fixed published
configuration prevent duplicate/bypass writes. The legacy stream worker rejects
academic receipts; the legacy synchronous registration helper also rejects this
mode. Academic requests never emit Redis registration tickets. Cached detail
reads and Redis receipt overrides are bypassed for academic student status.

One transaction covers removal and promotion. Promotion notification is queued
only after commit. The same fixed rank governs allocation, queue display and
promotion. Inference is never rerun to reorder a queue.

The date job and recovery sweep use existing APScheduler infrastructure with
separate `academic_priority_*` job IDs. The sweep starts immediately and repeats
every 60 seconds, covers overdue unfinalized published/active activities, and
retries each activity independently after logging failures. PostgreSQL is
authoritative; Redis remains necessary for the existing API's routing cache and
organization-block integration, but losing cached academic receipts cannot lose
applications or allocation results.

## Compatibility, rollout and operations

Existing rows get an empty level list and retain existing behavior. None/Major
allocation paths and the major finalizer are unchanged. New user-state enum
values and response fields are additive; clients must handle them before the
feature is enabled. There are no team/multi-track registration models in this
repository; this allocator currently handles individual activity registrations.

Deploy migration before starting the new backend. Update all API and worker
processes together before enabling academic activities; old backends would not
understand the dispatch mode and must not serve them. Roll out the frontend
contract before presidents can select the mode. Validate a draft with all three
levels, apply from different tiers, close it, and inspect final counts/order in
a disposable or staging environment. Do not run staging admin writes without
the user's approval. Monitor recovery error logs and overdue unpublished
allocation results, queue depth and lock latency.

Do not roll back to old code while academic activities accept applications.
Disable creation, finish/reconcile active allocations and export application
outcomes first. Migration downgrade refuses to discard any application rows.
The additive schema can remain in place during a code rollback after all new
mode traffic is disabled.

## Extension points

Future combined major/level prioritization should introduce an explicit
versioned policy and additional applicant snapshots, then rank pending
applications under that policy. It should preserve final allocations and queue
rank stability. Do not silently reinterpret the legacy department finalizer or
permit two active modes via the current API.

## Verification

Automated verification and exact results are recorded in
[academic priority verification](../testing/academic-priority-verification.md).
