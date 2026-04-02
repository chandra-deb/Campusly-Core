# Priority Registration Finalization

## Summary

Priority registration finalization allows CAMS to keep high-speed registration intake while still applying policy-based ranking when registration closes.

For activities that define `priority_departments`, the system treats early registration as provisional and settles final seat allocation at `registration_close` using deterministic rules.

## Problem

Pure first-come-first-served registration is fast, but it cannot express policy needs such as:
- prioritizing selected departments,
- honoring organization member invite priority,
- producing a final, explainable ordering at the close of registration.

Running full prioritization on every click would add heavy database work to the hot path and weaken burst performance.

## Solution

CAMS uses a two-stage model:

1. **Fast intake stage (during open registration)**
   - Student registers through the normal registration endpoint.
   - Redis atomic flow protects concurrency and returns immediate feedback.
   - For priority activities, immediate `REGISTERED` intake is surfaced as `PENDING_PRIORITY` with a `final_position_at` timestamp.

2. **Finalization stage (at registration close)**
   - APScheduler runs one exact-time job: `priority_finalize_{activity_id}`.
   - The job reorders candidates using policy and persistence data.
   - Final states are written to PostgreSQL as the source of truth.

This keeps UX responsive during peak traffic while still enforcing priority policy before attendance begins.

## MVP Scope and Guardrails

- Priority finalization is supported for single-queue activity registration.
- For MVP, do not enable `priority_departments` on multi-track activities.
- Track waitlist and promotion behavior remains supported and is scoped by `track_id`.
- If priority is enabled on a multi-track activity, the current finalization job runs at activity level and may conflict with per-track capacity expectations. Treat that configuration as unsupported in MVP.

## User Flow

### President/Admin: Configure and publish

1. Create or edit a DRAFT activity.
2. Set `priority_departments`.
3. Publish the activity.
4. System schedules `priority_finalize_{activity_id}` to run at `registration_close`.

### Student: Register during open window

1. Student registers through the regular endpoint.
2. If the activity is priority-enabled and the intake result is accepted, response indicates pending final placement:
   - `status = PENDING_PRIORITY`
   - `is_priority_activity = true`
   - `final_position_at = registration_close`
3. Student can check status through the standard activity-for-student endpoint.

### System: Finalization at close time

1. Scheduler triggers finalization job.
2. Job loads all currently registered and waiting candidates.
3. Job applies ranking rules and capacity boundaries.
4. Job writes final registration/waitlist/cancellation outcomes.

### Student: Final result visibility

1. Student fetches activity status.
2. Final state reflects post-finalization outcome (`REGISTERED`, `WAITLISTED`, etc.).

## Technical Details

### Data model used by finalization

- `Activity.priority_departments` (JSON list)
  - Empty list means normal FCFS behavior.
- `ActivityRegistration.is_priority` (boolean)
  - Cached snapshot of whether the student's department is in priority list.
- `ActivityRegistration.used_member_invite` (boolean)
  - Indicates registration used org member invite priority.
- `RegistrationWaitlist.joined_at` and `status`
  - Used for FIFO ordering and waitlist state transitions.

### Scheduling lifecycle

- Job ID format: `priority_finalize_{activity_id}`.
- Scheduled when a priority-enabled activity is published.
- Skipped if `registration_close` is missing or already in the past.
- Re-scheduled on server startup by the global pending-job recovery flow.
- Can be cancelled if needed (for example, operational cancellation flow).

### Ranking and allocation rules

At finalization, candidates are sorted by:

1. `used_member_invite = true` first,
2. department in `priority_departments`,
3. earliest timestamp (FCFS inside each priority tier).

Then capacity is applied:

- Top `max_participants` -> final confirmed registration,
- Next waitlist segment (if enabled and within `waitlist_max`) -> waiting list,
- Overflow -> removed from active queue.

Current implementation note:

- Waitlist-origin candidates are materialized from `RegistrationWaitlist` rows that do not store `used_member_invite`.
- As a result, invite priority is most accurate for candidates with persisted registration metadata.

### State transitions performed

- Waitlist -> Registered
  - Create `ActivityRegistration`.
  - Mark waitlist row as `PROMOTED`.
- Registered -> Waitlist
  - Remove registration row.
  - Create or update waitlist row as `WAITING`.
- Registered overflow -> `CANCELLED` (with reason set).
- Waitlist overflow -> `EXPIRED`.
- Registered staying registered -> `is_priority` refreshed from current policy.

### API surface related to this feature

- Intake:
  - `POST /api/activities/{id}/register`
- Status read:
  - `GET /api/activities/{id}/for-student`

Key response fields:

- `status` may be `PENDING_PRIORITY` during intake for priority-enabled activities.
- `is_priority_activity` indicates policy mode is active.
- `is_student_priority` tells whether student's department is prioritized.
- `final_position_at` indicates when final placement is determined.

## Future Considerations

- Add explicit student notifications for promotion, demotion, and expiration after finalization.
- Reconcile Redis counters/receipts immediately after finalization to reduce drift risk.
- Persist invite-priority metadata for waitlist-only rows to preserve full priority semantics end-to-end.
- Add operational metrics and job dashboards for finalization observability.

## Related Documents

- Feature context: `docs/features/activity-registration.md`
- Scheduler behavior: `docs/features/background-jobs.md`
- Historical implementation plan: `docs/features/PRIORITY_REGISTRATION_IMPLEMENTATION_PLAN.md`
- ADR-0007: `docs/decisions/0007-atomic-registration-vending-machine.md`
- ADR-0011: `docs/decisions/0011-hybrid-activity-registration-architecture.md`
- ADR-0012: `docs/decisions/0012-registration-consistency-hardening-roadmap.md`
