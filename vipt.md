## 11. Current System Cons (As-Is)

1. High: Track-aware registration is not using Redis atomic path.
   - The atomic Lua path is activity-level only.
   - Track-aware registration intentionally bypasses Redis and uses DB locking.
   - Under high traffic on track-specific activities, scalability is limited by DB locks.

2. High: Worker acknowledges stream messages even when DB save reports failure.
   - Current worker flow `XACK`s regardless of `save_atomic_registration` success.
   - Failed events are not retried via pending-entry claim flow.
   - This can lose events on transient DB failures.

3. High: Redis and DB can diverge after scheduler-based priority finalization.
   - Priority finalization updates DB registrations/waitlist.
   - It does not currently refresh Redis participants hash/counters.
   - Student status endpoint may prefer Redis override when mismatch is detected.

4. High: Member-invite metadata can be dropped in atomic stream persistence path.
   - Atomic Lua script emits one payload.
   - Invite flow appends a second updated payload with `used_member_invite=true`.
   - First payload may be persisted first, and duplicate second payload may be ignored.
   - Result can undercount invite usage and lose analytics accuracy.

5. Medium: Lock granularity is activity-level in some internal operations.
   - Worker save and waitlist promotion paths lock activity row, not track row.
   - Multi-track activities may face unnecessary contention.

6. Medium: Contract mismatch on status typing.
   - `RegistrationAtomicResponse.status` is string and may return `PENDING_PRIORITY`.
   - This is outside `RegistrationStatus` enum and requires careful frontend handling.

7. Medium: Team and priority workflows have weak automated test coverage.
   - Existing tests heavily cover individual registration and waitlist flows.
   - Team lifecycle and scheduler priority finalization do not have equivalent depth.

8. Medium: Worker operability features are minimal.
   - No dead-letter strategy.
   - No reclaim logic for pending consumer-group messages.
   - Logging is mostly print-based rather than structured/observable.

9. Low: Invite priority constant is defined but not used in ranking calculation.
   - `MEMBER_INVITE_PRIORITY_BOOST` exists.
   - Actual ranking is boolean-based (`used_member_invite` first), not numeric boost.

---

## 12. Further Considerations

### 12.1 Immediate Stabilization (Recommended First)

1. Make worker acknowledgment conditional on durable save success.
2. Add pending message recovery (`XPENDING` + `XCLAIM`/`XAUTOCLAIM`).
3. Refresh Redis activity keys after priority finalization job.
4. Ensure invite metadata is persisted exactly once in atomic pipeline.

### 12.2 Throughput And Correctness

1. Introduce track-aware Redis keys and Lua script variant:
   - per-track counters,
   - per-track participant receipts,
   - per-track waitlist limits.
2. Move remaining activity-level lock points to track-level lock where safe.

### 12.3 API Contract Hardening

1. Replace free-string status in atomic response with explicit union/enum contract.
2. Publish explicit error-code matrix for all registration endpoints.
3. Add versioned API docs for frontend clients.

### 12.4 Data And Analytics Integrity

1. Persist invite usage consistently for registered and waitlisted users.
2. Add audit trail events for promotion/demotion decisions during priority finalization.
3. Track reconciliation metrics:
   - Redis count vs DB count drift,
   - stream lag,
   - failed persistence rate.

### 12.5 Testing Strategy Upgrades

1. Add test suite for team-mode edge cases:
   - partial team not allowed,
   - waitlisted team promotion,
   - approval + capacity race.
2. Add integration tests for scheduler jobs (priority finalization + waitlist expiration).
3. Add chaos tests for worker restart, duplicate delivery, and Redis outages.

---

## 13. Mentor Notes

Why this architecture is still strong despite the cons:
- It already separates hot-path throughput from relational correctness paths.
- It has explicit status modeling for lifecycle transitions.
- It supports advanced domain features (approval + team + waitlist + priority).

Main engineering lesson:
- The next maturity jump is not adding more features.
- It is hardening consistency boundaries between Redis, worker, scheduler, and PostgreSQL.

---

## 14. Execution Plan (Issue-Ready)

This section translates the findings into implementation tickets with clear acceptance criteria.

### 14.1 Recommended Implementation Order

1. REG-001: Worker ACK Reliability Contract
2. REG-002: Stream Retry, Reclaim, And DLQ
3. REG-003: Priority Finalization Redis Reconciliation
4. REG-004: Member Invite Metadata Persistence Fix
5. REG-005: Track-Aware Atomic Registration Path
6. REG-006: Lock Granularity Refactor (Activity -> Track)
7. REG-007: Atomic Status Contract Hardening
8. REG-008: Test Coverage Expansion For Team/Scheduler/Worker
9. REG-009: Observability And Operations Runbook

### 14.2 Ticket Definitions

#### REG-001: Worker ACK Reliability Contract

Goal: prevent message loss on transient DB failures.

Scope:
- `app/workers/registration_worker.py`
- `app/services/registration_service.py`

Implementation notes:
- Replace boolean save result with a typed outcome (`SUCCESS`, `DUPLICATE`, `RETRYABLE_FAILURE`, `PERMANENT_REJECT`).
- `XACK` only for success/duplicate/permanent reject.
- Keep message pending for retryable failure.

Acceptance criteria:
- Retryable DB failure does not `XACK` stream message.
- Permanent business reject does `XACK` and logs reason.
- Duplicate delivery is treated as success and does `XACK`.

Definition of done:
- Unit tests for all result branches.
- Integration test proving no loss on simulated transient DB outage.

Dependencies:
- None.

#### REG-002: Stream Retry, Reclaim, And DLQ

Goal: make worker resilient to crashes and poisoned messages.

Scope:
- `app/workers/registration_worker.py`

Implementation notes:
- Add `XPENDING` visibility and stale message reclaim using `XAUTOCLAIM`.
- Track attempt count in message metadata or side key.
- Introduce DLQ stream (for example `cams:registration:events:dlq`) after max retries.

Acceptance criteria:
- Worker restart reclaims unacked pending messages.
- Poison messages move to DLQ after configured attempt threshold.
- No infinite retry loop for permanent failures.

Definition of done:
- Tests for reclaim and DLQ transitions.
- Simple admin script or docs command for DLQ inspection.

Dependencies:
- REG-001.

#### REG-003: Priority Finalization Redis Reconciliation

Goal: remove Redis/DB drift after priority reordering.

Scope:
- `app/services/scheduler_service.py`
- `app/services/activity_service.py`

Implementation notes:
- After priority finalization commit, refresh Redis keys by activity using `warm_activity_cache`.
- Ensure reconciliation covers config, participants, count, and ticket sequence semantics.

Acceptance criteria:
- After finalization, Redis count equals DB count (`REGISTERED + WAITING`).
- Student status endpoint no longer shows stale pre-finalization state.

Definition of done:
- Integration test: run finalization then verify Redis/DB parity.

Dependencies:
- REG-001, REG-002 recommended first.

#### REG-004: Member Invite Metadata Persistence Fix

Goal: persist `used_member_invite` exactly once and correctly in atomic flow.

Scope:
- `app/services/registration_service.py`
- `app/workers/registration_worker.py`
- `app/services/member_invite_service.py`

Implementation notes:
- Avoid duplicate stream writes for one registration attempt.
- Make worker always hydrate payload from latest participants receipt for non-status metadata too.
- Keep source of truth for invite usage deterministic.

Acceptance criteria:
- Single atomic registration with invite produces DB registration with `used_member_invite = true`.
- No duplicate stream messages generated for invite flow.
- Invite usage count endpoint reflects real usage.

Definition of done:
- Regression tests for invite and non-invite atomic registrations.

Dependencies:
- REG-001.

#### REG-005: Track-Aware Atomic Registration Path

Goal: support high concurrency for track-based registration without DB lock bottleneck.

Scope:
- `app/core/lua_scripts.py`
- `app/services/registration_service.py`
- `app/services/activity_service.py`
- track config cache model and warm-up logic

Implementation notes:
- Introduce per-track Redis keys (`activity:{id}:track:{track_id}:...`).
- Add track-aware Lua script for direct-registration tracks (`requires_approval=false`, `team_mode_enabled=false`).
- Keep approval/team tracks on DB path.

Acceptance criteria:
- No oversell under concurrent load for per-track capacity.
- Non-approval track registration stays low-latency under burst.
- Team/approval tracks still route to DB path correctly.

Definition of done:
- Load test report for multi-track burst.
- Clear route matrix in docs for which path each track type uses.

Dependencies:
- REG-003.

#### REG-006: Lock Granularity Refactor (Activity -> Track)

Goal: reduce unnecessary contention across independent tracks.

Scope:
- `app/services/registration_service.py`
- `app/services/team_registration_service.py`

Implementation notes:
- Replace activity-wide `FOR UPDATE` with track-scoped lock where correctness permits.
- Keep activity-level lock only where globally required.

Acceptance criteria:
- Concurrent registrations on different tracks do not block each other unnecessarily.
- Waitlist promotion remains race-safe.

Definition of done:
- Concurrency tests demonstrating reduced cross-track lock contention.

Dependencies:
- REG-005.

#### REG-007: Atomic Status Contract Hardening

Goal: formalize response status contract for clients.

Scope:
- `app/schemas/registration.py`
- `app/services/registration_service.py`
- client-facing docs

Implementation notes:
- Replace free string status with dedicated enum/union for atomic responses.
- Explicitly model priority transitional status.

Acceptance criteria:
- OpenAPI schema clearly enumerates allowed atomic statuses.
- Frontend integration does not depend on undocumented string values.

Definition of done:
- Contract tests for response serialization.

Dependencies:
- REG-004, REG-005.

#### REG-008: Test Coverage Expansion For Team/Scheduler/Worker

Goal: close coverage gaps in highest-risk logic paths.

Scope:
- `tests/test_registration/` (new files)
- scheduler and worker integration tests
- team lifecycle tests

Implementation notes:
- Add tests for:
   - team waitlist and team promotion,
   - priority finalization reorder and reconciliation,
   - worker pending reclaim and DLQ behavior.

Acceptance criteria:
- New tests fail before fixes and pass after fixes.
- CI includes these tests in default registration suite.

Definition of done:
- Coverage report added to PR with changed-path focus.

Dependencies:
- REG-001 to REG-007.

#### REG-009: Observability And Operations Runbook

Goal: make incidents diagnosable and recoverable by operators.

Scope:
- worker logs/metrics
- scheduler logs/metrics
- docs runbook

Implementation notes:
- Add structured logs with correlation fields: `activity_id`, `track_id`, `student_id`, `message_id`, `attempt`.
- Add key metrics: stream lag, retry count, DLQ count, reconciliation drift.
- Add operational guide for replay, DLQ processing, and consistency checks.

Acceptance criteria:
- Operators can answer: "Are we dropping events?", "How far behind is worker?", "Is Redis in sync with DB?"
- Runbook includes concrete recovery commands and expected outputs.

Definition of done:
- Runbook published under docs and linked from this feature doc.

Dependencies:
- REG-001 to REG-008.

### 14.3 Suggested Milestone Cut

Milestone A (Stability): REG-001, REG-002, REG-003, REG-004

Milestone B (Scale): REG-005, REG-006

Milestone C (Contract + Confidence): REG-007, REG-008, REG-009
