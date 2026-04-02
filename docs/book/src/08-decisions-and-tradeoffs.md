# Decisions And Trade-Offs

## Why this chapter matters

Students, presidents, and admins do not experience architecture diagrams. They experience outcomes: who gets a seat, whether a scan works, whether attendance data is trusted, and whether the dashboard reflects reality.

This chapter explains the highest-impact CAMS decisions as user-facing consequences, not just backend implementation choices.

## User goals and UX pain points

- Students want fair seat allocation and clear status after every action.
- Students want attendance scans to work quickly in real rooms with real connectivity constraints.
- Presidents want anti-cheat controls that do not force manual policing all session long.
- Admins want dashboard numbers they can trust for institutional decisions.

Main pain points this chapter addresses:

- Speed versus consistency during high-concurrency registration.
- Security strictness versus scan usability in attendance.
- Delegation scale versus trust and auditability in volunteer operations.
- Real-time accuracy versus long-term scalability in analytics.

## User journey and key states

The same user journey can pass through multiple decision boundaries:

1. Student submits registration and immediately sees one of: `REGISTERED`, `WAITLISTED`, or `PENDING_APPROVAL`.
2. Student opens activity detail and may temporarily see `is_pending = true` while Redis and PostgreSQL converge.
3. For priority activities, final standing is re-evaluated at registration close using deterministic ranking.
4. Student scans attendance and receives explicit outcomes (`ready`, `completed`, `window_closed`, `invalid_token`, `not_enrolled`).
5. In volunteer mode, verification depends on volunteer shift state, rotating token validity, and window/session scope.
6. Admin opens dashboard and sees live aggregate counts sourced directly from transactional tables.

These moments are where decision trade-offs become visible.

## How CAMS solves it (feature and API behavior)

### Registration fairness under load

CAMS keeps one student entry endpoint and routes execution mode by request shape.

- Atomic Redis path for burst intake (`POST /api/activities/{id}/register` without body).
- Transactional PostgreSQL path for track-aware policy logic (`track_id` present).
- Redis receipt overlay on student detail to reduce stale post-action UX (`is_pending = true` when needed).

UX impact:

- What became easier: students keep one registration entry point even with mixed policy complexity.
- What became safer: policy-heavy flows still run under relational transactions.
- What remains constrained: immediate response can be ahead of durable relational state in atomic mode.

### Priority fairness at registration close

Priority-enabled activities use deterministic close-time finalization.

Ranking precedence:

1. `used_member_invite = true`
2. student department in `priority_departments`
3. earliest registration timestamp (FCFS in tier)

UX impact:

- What became easier: outcomes are reproducible and explainable under high demand.
- What became safer: close-time allocation avoids ad hoc manual seat decisions.
- What remains constrained: a student can be demoted at close, which requires clear status communication.

### Attendance safety with scan practicality

Attendance token validation uses a dual-path strategy:

- Primary: short random DB token lookup.
- Compatibility fallback: signed JWT decode.

UX impact:

- What became easier: shorter QR payloads scan more reliably in classrooms.
- What became safer: duplicate prevention and strict window-time checks remain enforced on both paths.
- What remains constrained: maintaining two token paths increases documentation and maintenance burden.

### Volunteer trust model for crowded sessions

Volunteer verification uses shift-scoped rotating HMAC tokens with explicit key lifecycle controls.

- New key issued at shift start.
- Key cleared at shift end.
- 5-second rotation with one previous-interval grace.

UX impact:

- What became easier: presidents can scale attendance verification beyond a single projector point.
- What became safer: replay and off-shift misuse risk is reduced with short-lived, shift-bound tokens.
- What remains constrained: clock drift and slow scanners can produce stricter failure edges.

### Admin analytics: simple and truthful now

Dashboard overview currently uses live SQL `COUNT()` queries at request time.

UX impact:

- What became easier: admins get current-state numbers without snapshot lag.
- What became safer: there is no cache invalidation ambiguity in MVP.
- What remains constrained: repeated live aggregates can become expensive at larger scale.

## Design trade-offs and key decisions

| Decision | Status | User-visible win | Trade-off cost | Current mitigation |
|---|---|---|---|---|
| Hybrid registration architecture (ADR-0011) | Accepted | Fast intake plus policy-rich correctness | Mode-dependent complexity | Single entry endpoint and explicit state model |
| Redis pending overlay on student detail (ADR-0019) | Accepted | Less stale post-register UX | Temporary divergence from durable DB state | `is_pending` flag and authority fallback |
| Priority finalization ranking at close (ADR-0020) | Accepted | Deterministic fairness at deadline | Acceptance can change at close | Stable ranking policy and explicit transitions |
| Short DB token primary with JWT fallback (ADR-0017) | Accepted | Better QR scan reliability with backward compatibility | Dual validation path maintenance | DB-first precedence and compatibility-only fallback |
| Volunteer TOTP and shift key lifecycle (ADR-0018) | Accepted | Stronger in-person verification trust | More operational strictness | Time-sync checks and explicit token error semantics |
| Live admin overview aggregate strategy (ADR-0010) | Accepted | Real-time dashboard correctness | Scaling risk under heavy data volume | Indexed queries and future cache/materialization path |
| Registration consistency hardening roadmap (ADR-0012) | Proposed | Clear path to reduce consistency drift | Requires incremental implementation effort | Phased hardening backlog and ADR tracking |

## What can evolve next

- Convert the ADR-0012 hardening roadmap from proposed guidance into implemented safeguards for worker ACK, reconciliation, and replay handling.
- Add student-facing timeline copy that explains pending overlay and close-time ranking changes in plain language.
- Define attendance fallback deprecation criteria so JWT compatibility can be sunset safely when old clients are gone.
- Add analytics scale trigger thresholds (for example, p95 response time and row-count thresholds) that activate cache or materialized-read upgrades.
- Introduce periodic ADR freshness review to prevent accepted records from drifting away from runtime behavior.

## Read deeper

- [Decisions index](../../decisions/README.md)
- [Activity registration feature](../../features/activity-registration.md)
- [Priority finalization feature](../../features/priority-registration-finalization.md)
- [Attendance feature](../../features/attendance.md)
- [Volunteer operations feature](../../features/volunteer-operations.md)
- [Analytics feature](../../features/analytics.md)
- [Activity registration architecture](../../architecture/activity-registration.md)
- [Attendance token security architecture](../../architecture/attendance-token-security.md)
- [Volunteer TOTP architecture](../../architecture/volunteer-totp-attendance.md)
- [Admin analytics architecture](../../architecture/admin-analytics.md)
- [Hybrid registration decision (ADR-0011)](../../decisions/0011-hybrid-activity-registration-architecture.md)
- [Attendance token strategy decision (ADR-0017)](../../decisions/0017-attendance-token-strategy-short-db-token-primary-with-jwt-fallback.md)
- [Volunteer TOTP decision (ADR-0018)](../../decisions/0018-volunteer-totp-verification-and-shift-key-lifecycle.md)
- [Redis-first pending overlay decision (ADR-0019)](../../decisions/0019-redis-first-read-model-and-pending-state-overlay-for-student-activity-detail.md)
- [Priority finalization decision (ADR-0020)](../../decisions/0020-priority-finalization-ranking-policy-at-registration-close.md)
- [Admin analytics overview strategy (ADR-0010)](../../decisions/0010-admin-analytics-overview-query-strategy.md)
- [Registration consistency hardening roadmap (ADR-0012, proposed)](../../decisions/0012-registration-consistency-hardening-roadmap.md)


## Chapter Navigation

- Previous: [Volunteer Operations And Background Reliability](07-volunteer-and-operations.md)
- Next: [Roadmap And Next Steps](09-roadmap-and-next-steps.md)
