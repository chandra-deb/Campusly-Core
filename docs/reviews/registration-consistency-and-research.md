# Activity registration: consistency, fairness, and research questions

Reviewed **16 November 2026**, against backend `staging` at
`d4e390f91ae0c2f0910700aeb1b171c895be23cb` and H5 `main` at
`771cbfda8b79d0182164dd18f3b949b2b3fc5ae7`.

This is a source review and local experiment record, not a production incident
report or a deployment claim. The applicant reports that CAMS serves nearly
1,000 international students at NUIST; that is community size, not measured daily
or concurrent usage. The user describes visible status changes as rare at the
current scale. No production telemetry was inspected to estimate their frequency.
Million-user scenarios below are hypothetical workloads, not achievements.

**Primary focus: ordinary atomic registration.** The user's motivating workflow
is the path that immediately returns `REGISTERED` or `WAITLIST`. Its later
PostgreSQL persistence is asynchronous; its seat decision does not wait for a
priority-allocation job. F1–F4 and F6–F10 concern this direct path or shared
infrastructure. F5 is a separate, supplemental priority-cohort finding.

## What the implementation actually does

| Stage | Owning source | Current behavior |
| --- | --- | --- |
| Admission | [`register_atomic`](../../app/services/registration_service.py), lines 407–660 | Reads cached configuration; performs eligibility checks; invokes Lua. Ordinary warm-cache registration can avoid PostgreSQL, but priority snapshots, invites, block-cache misses, and cold starts can require database work. |
| Allocation and enqueue | [`lua_scripts.py`](../../app/core/lua_scripts.py), `ATOMIC_REGISTRATION_SCRIPT` | Checks for an existing receipt and the registration window, increments an active-total counter, assigns a lifetime ticket, writes a receipt and appends a stream event. Ordinary outcomes are `REGISTERED` or `WAITLIST`; priority intake returns `PENDING_PRIORITY` without applying the final seat/waitlist limits. |
| Immediate response | [`activities.py`](../../app/api/endpoints/activities.py), lines 686–733 | Returns HTTP 201 and the Redis outcome. This differs from the historical 202-and-polling design in `features/async-registration.md`. |
| Persistence | [`registration_worker.py`](../../app/workers/registration_worker.py), `process_message`, and `save_atomic_registration`, lines 680–765 | Consumer group, PostgreSQL activity-row lock, duplicate handling, commit, then acknowledgment. Exceptions retain events for reclaim after 30 seconds of idle time. Permanent rejection changes the Redis receipt to `CANCELLED`. |
| Reads | [`activities.py`](../../app/api/endpoints/activities.py), lines 351–582 | Uses cached details, Redis receipts, and database status. When the user states agree, database waitlist position is retained. After priority registration closes, reads skip receipt overrides and use PostgreSQL. |
| Priority allocation | [`scheduler_service.py`](../../app/services/scheduler_service.py), lines 313–387, and [`priority_policy.py`](../../app/services/priority_policy.py) | At close + 60 seconds, locks the activity and ranks **persisted** pending applications. Current precedence is member-invite tier, academic-level match, major match, accepted timestamp, ticket, ID. Outcomes and finalization marker commit together. |
| H5 display | [`activity-detail.vue`](../../../cams-h5/src/modules/student/pages/activity-detail.vue), `registerAction`, `loadActivityDetail` | Displays the POST outcome immediately, explicitly sets `isPending: false`, and disables actions locally. There is no registration-specific settlement poll in this handler. A later detail load replaces the local state. |

## The direct atomic path, without priority finalization

1. With no priority policy, Lua increments the active-total counter and returns
   `REGISTERED` if it falls within seat capacity, otherwise `WAITLIST` if allowed.
2. The script records that outcome in Redis and appends the same outcome to the
   stream. The API returns HTTP 201 immediately; H5 displays that outcome.
3. A worker later persists the outcome to PostgreSQL. It does not normally
   recalculate an accepted `REGISTERED` event into `WAITLIST`; invalidity or
   exhausted database capacity can instead cause rejection.
4. On refresh, `/for-student` combines the durable database view with Redis
   receipts. If their user states disagree, the endpoint assumes Redis is newer.
   If both say waitlisted, it keeps the database's active-queue position even
   when earlier accepted events are still missing there.

Thus the direct workflow has two distinct risks: **an incomplete queue view**
can alter the displayed rank, and **an inconsistent or replaced receipt** can
alter the displayed registration state. Neither requires priority finalization.
Keep the user's reported production experience separate from the controlled
failure scenarios below; matching an incident still requires its event history.

## Fairness has several different meanings

1. **Capacity safety:** confirmed registrations never exceed the seat limit.
2. **Identity safety:** retries do not allocate another place to the same student.
3. **Order fairness:** allocations follow a specified authority's acceptance order.
4. **Policy fairness:** priority tiers follow an explicitly agreed institutional rule.
5. **Presentation consistency:** a refreshed page does not show an older or incomplete
   version as if it were a new authoritative result.
6. **Liveness:** accepted requests eventually reach a durable, explainable outcome;
   available seats do not remain stranded while eligible students wait.

Atomic admission helps with the first two within its state boundary. It does not
prove the other four. The defensible arrival order is the order at a defined
admission authority, not each student's device click time. Network delay and
scheduling can reorder clicks before that boundary. Redis `TIME` provides a
server timestamp, not network-neutral fairness or a globally monotonic clock.
Within one allocation epoch, a monotonic acceptance sequence is a stronger
ordering primitive than a wall-clock timestamp alone. Current ordinary promotion
orders by `joined_at` without a ticket tie-break; displayed ordinary ranks use
`joined_at, id`. Unify these orders before claiming deterministic FIFO under ties.

## Findings and proposed fixes

### F1. A partial database queue can make position 1 become position 2

**Reproduced locally.** With one seat, A is admitted, B receives waitlist ticket 2,
and C receives waitlist ticket 3. Persist A and C before B, as separate consumers
can do. C's POST says position 2. Its first detail read says position 1 because
only C is yet in the durable queue. Once B persists, C's detail read says position 2.
Both stores say `WAITLIST`, so the read override does not mark the rank incomplete.

Sources: `registration_service.py:643–646,1807–1847`;
`activities.py:536–548`. A database lock serializes commits but does not guarantee
they acquire the lock in Redis admission order.

**Fix direction:** derive active waitlist ranks from one ordered authority that
includes accepted but unpersisted requests, or publish database ranks only after
a contiguous persistence watermark covers the relevant accepted prefix. Carry a
rank revision and an explicit provisional/settled indicator. A student's stable
ticket is different from their changing position among active waiters.

### F2. Lifetime tickets are not active waitlist positions

**Reproduced locally.** With one seat, A gets ticket 1, B gets ticket 2 and leaves,
then C gets ticket 3. C is told `3 - 1 = 2`, although C is the only active waiter
and the database calculates position 1. Withdrawals decrement the active-total
counter but never rewind the ticket sequence.

Sources: `lua_scripts.py`; `registration_service.py:643–646,1037–1148`.

**Fix direction:** keep immutable tickets for identity/order and maintain an
ordered active queue separately. An atomic queue insertion and rank lookup, with
departures removed or tombstoned consistently, can give a rank at a particular
revision. If the projection is incomplete, say “waitlisted; position updating.”
Do not advertise a mutable rank as a permanent promise.

### F3. Ordinary cache warming can destroy live admission state

**Reproduced locally.** Accept A without persisting its event; run the real
`warm_activity_cache` for an ordinary activity. It resets the count and ticket
sequence from the database and deletes the participants hash. A retry can append
a second event. Database uniqueness helps with final duplicates but cannot
preserve the original receipt, sequence, or admission decision that was erased.

Sources: `activity_service.py:1024–1055`. Reachable warming triggers include
read-through after detail invalidation, reviewer updates, and close-time edits in
`activities.py`. Priority warming already has a different, non-destructive merge;
that protection does not cover the ordinary branch.

**Direct `REGISTERED → WAITLISTED` display change also reproduced.** A second
experiment uses no priority settings or finalization job:

1. A's initial POST returns `REGISTERED`; its stream event has not yet persisted.
2. Ordinary cache warming rebuilds from the incomplete database, erasing A's
   receipt and resetting the active total and sequence.
3. B's POST now returns `REGISTERED` against the rebuilt counter.
4. A retries. The erased receipt cannot deduplicate this request; Lua returns
   `WAITLIST` and stores that as A's new receipt.
5. Persist A's original event. PostgreSQL correctly records A as `REGISTERED`,
   but a detail refresh overrides that with A's Redis receipt and displays
   `WAITLISTED`, with `is_pending=True`.

This is a specific recovery/retry interleaving, not a consequence of ordinary
concurrency alone and not a normal worker demotion. A refresh by itself does not
execute another registration POST. The observation test explicitly injects the
rewarm, competing request, retry and persistence order; production attribution
would require evidence of those events.

**Fix direction:** separate rebuildable metadata caches from live allocation
state. Rebuild allocation state only under a recovery protocol: pause/fence
admission, reconcile a durable snapshot with all accepted events after its cutoff,
restore tickets and terminal records, then publish a new epoch atomically. A
merge that merely preserves existing hashes cannot recover Redis-only requests
after total Redis data loss. Prevent simultaneous cold-start rebuilds too.

### F4. Early withdrawal can leave seats empty while people wait

**Reproduced locally.** Accept A into a one-seat activity and B onto the waitlist,
before persistence. A withdraws. The durable withdrawal tombstone correctly
prevents A's delayed event from resurrecting it, but `was_registered` is false
because A had no database registration. Promotion is skipped. Persist B's
waitlist event; a later C is also waitlisted because the Redis total includes B.
The seat can remain empty in this path.

Sources: `registration_service.py:997–1021,1032–1033`;
`lua_scripts.py` capacity decision. A combined registered-plus-waiting count
cannot fully represent seat occupancy and queue order after churn.

**Fix direction:** handle withdrawal and choosing the next eligible accepted
waiter in the same authoritative state machine, including pending persistence.
Track seat ownership separately from active queue length. Retain durable
tombstones and make release/promotion idempotent; reconciliation must detect
“free seat + active eligible waiter” as well as oversubscription.

### F5. Supplemental: priority intake's buffer does not prove persistence is complete

**Partly reproduced here and covered by an existing regression test.** At close
+ 30 seconds, an accepted but unpersisted priority application is shown as
`NOT_REGISTERED`: the read endpoint has switched to PostgreSQL and ignored its
valid Redis receipt. At close + 60 seconds the finalizer sees only persisted
applications. The existing
`test_late_application_retained_without_rerunning_allocation` confirms that a late
event remains `PENDING_PRIORITY`, logs a reconciliation need, and does not rerun
the finalized allocation. Preserving the request is good; logging alone does not
provide a terminal user outcome or include it in the original decision.

Sources: `activities.py:388–393,504–511`;
`scheduler_service.py:313–375`; `registration_service.py:721–730`.

**Fix direction:** atomically close admission and record a per-activity cutoff
sequence/event. Finalize only once every accepted request through that cutoff
has a durable application or a recorded terminal resolution. Multiple consumers
need a **contiguous** watermark or a complete outstanding-event set; observing
the largest committed ID is insufficient. Neither `XPENDING == 0` nor an empty
worker batch proves that unread entries have been processed. Until ready, return
“application received; allocation delayed,” with a bounded operational escalation.
Define reconciliation and user communication before enabling automatic repair
of already published allocations.

### F6. Database transactions and Redis writes have different commit boundaries

**Promotion commit failure reproduced locally; other crash windows are
source-derived.**
Withdrawal and cancellation commit PostgreSQL and then update Redis and decrement
its counter. Failure between those steps leaves stale cache state. Conversely,
`_promote_from_waitlist(auto_commit=False)` writes the promoted Redis receipt
before its caller commits PostgreSQL. A subsequent rollback can leave Redis
claiming a promotion that never committed. Read logic equates differing states
with “Redis is newer,” without comparing a version.

The added failure-injection experiment starts with A registered and B waitlisted
in an ordinary one-seat activity. A withdraws; the helper writes B's promotion
to Redis, then an injected database commit failure rolls the transaction back.
A detail read shows B as `REGISTERED` from Redis, although B remains waitlisted
in PostgreSQL. Rewarming from PostgreSQL makes a later detail read show
`WAITLISTED` again. This confirms a second direct-workflow display reversal;
the database never committed the intermediate promotion.

Sources: `registration_service.py:1020–1033,1205–1233,1338–1358`;
`activities.py:536–542`.

**Fix direction:** for database-owned transitions, insert an outbox event in the
same transaction as the state change. An idempotent consumer projects committed
versions into Redis; reject older versions with compare-and-set. Include event
ID, application ID, allocation epoch, and per-application transition version.
Read endpoints should resolve authority and version explicitly. An outbox
written only after the initial admission reaches PostgreSQL does **not** by
itself make the earlier Redis acceptance durable.

### F7. Atomic script execution does not roll back earlier writes on command error

**Reproduced with FakeRedis and independently with disposable Redis 8.6.1.**
Inject a wrong-type value for the event-stream key, then run the actual script.
`XADD` fails after the counter, sequence and receipt have been written. A
`REGISTERED` receipt can exist without its persistence event. This is an injected
failure scenario, not evidence of a production key collision.

Source: `lua_scripts.py`, receipt write followed by `XADD`.
Redis documents script isolation and its blocking execution; that boundary must
not be confused with a PostgreSQL-style rollback guarantee.
[Redis scripting semantics](https://redis.io/docs/latest/develop/programmability/eval-intro/).

**Fix direction:** validate expected key types before mutation, control key
ownership, monitor receipt/event mismatches, and design explicit recovery for
partial failures. A durable authoritative log or stronger commit protocol may
be preferable if confirmations must survive all admitted failure modes. Merely
reordering writes changes which partial state is possible.

### F8. Acknowledgments and volumes do not establish a durability or retention policy

**Verified configuration/source gap; live configuration was not inspected.**
Checked Compose files mount Redis data but specify no explicit AOF/fsync or
replication policy. The event stream has no application trimming policy. The
worker acknowledges malformed envelopes after logging; no durable quarantine
record is written in that branch. Retryable failures remain recoverable, but
there is no bounded retry/quarantine policy for permanently malformed semantic
payloads that pass the initial envelope checks.

Sources: `docker-compose.yml`, `docker-compose.staging.yml`;
`registration_worker.py:71–121`.

**Fix direction:** document the actual tolerated loss and recovery boundary;
pin and test Redis persistence/failover settings, backups and restore. Preserve
unpersisted admissions through cache eviction policies and capacity planning.
Quarantine unusable events durably before acknowledging them, with alerting and
an explicit resolution path. Trim only below a safe replay/consumer/recovery
watermark. `XACK` removes a group's pending reference; it does not remove the
stream entry. Track unread group lag, pending age and accepted-to-commit latency,
not `XLEN` as “unfinished jobs.”
[Redis XACK](https://redis.io/docs/latest/commands/xack/),
[Redis persistence](https://redis.io/docs/latest/operate/oss_and_stack/management/persistence/).

### F9. More processes multiply coordination and connection costs

**Verified by configuration/source inspection.** The Dockerfile starts five
Gunicorn workers. Every API process starts an in-memory scheduler in its
lifespan, and each engine permits 20 pooled plus 30 overflow database
connections. A worker process has its own engine too. Rough configured ceiling:
`50 × (5 × backend replicas + stream-worker processes)`, before administrative
connections and other services. These are possible maxima, not measured usage.
`max_instances=1` and job IDs apply to one scheduler, not the whole deployment.
Priority finalization already uses a database lock and durable marker to protect
its main transition; other jobs need their own distributed idempotency audit.

Sources: `Dockerfile`, `app/main.py:47–84`, `app/core/database.py`,
`app/core/scheduler.py`. Persistence also locks the same activity row for every
event, so more consumers cannot make that activity's critical section parallel.

**Fix direction:** budget connections across all replicas, bound concurrency,
measure lock waits, and consider a compatible pooler. Separate scheduling from
API replicas or use a durable claim/leader mechanism with fencing and
idempotent jobs. Keep database transactions short. Partition independent
activities for worker parallelism before trying to split one scarce resource.

### F10. H5 has immediate presentation but no explicit settlement protocol

**Verified by source inspection; browser timing was not exercised.**
`registerAction` treats receipt presentation as `isPending: false`; this does
not prove PostgreSQL has committed. `loadActivityDetail` assigns the returned
detail without an operation/version guard. An older in-flight GET could replace
a newer local POST result. HTTP completion order is not state-version order.

Sources: H5 `activity-detail.vue:660–681,796–839,978–1022`.

**Fix direction:** model business outcome and durability independently; preserve
the latest operation/version across refresh and ignore older responses. Poll a
small operation-status endpoint or use push notifications plus a versioned GET
for reconciliation. Re-enable actions from a reconciled server response, and
stop polling on settlement, navigation, offline status or timeout.

## Deliberate delay: wait for evidence, then communicate it

`async def` allows cooperative waiting; it does not make several Redis commands,
a database transaction, and an HTTP response one atomic operation. Synchronous
confirmation means the request waits for a defined durable decision, even if
the implementation uses asynchronous I/O internally.

Three different waits deserve different designs:

| Wait | Purpose | Completion condition |
| --- | --- | --- |
| Short acknowledgment-to-confirmation wait | Avoid announcing an outcome before its required durability boundary | The exact admission operation has durably committed, or the wait budget expires |
| Projection/rank settlement wait | Avoid displaying an incomplete rank as settled | Projection covers the accepted cutoff relevant to that rank |
| Priority application window and allocation buffer | Apply an institutional allocation policy to a cohort | Intake closed, complete accepted cohort durable, allocation committed |

A proposed UX experiment could wait up to **200–500 ms**, subject to measurement,
for operation completion, then show “request received; confirming your place”
and reconcile with bounded, jittered polling. Those numbers are candidate
experimental settings, not CAMS measurements or universal recommendations.
If an authoritative durable admission already reserves the seat irrevocably,
confirmation need not wait for every downstream read model; define that contract
first. A 2-second sleep has no correctness property by itself and adds no
evidence. Avoid blocking `time.sleep` inside request handlers and avoid keeping
database locks while waiting on UI pacing or unrelated network I/O.

Possible **future** operation representation (not the current API):

```json
{
  "operation_id": "opaque-stable-id",
  "application_state": "WAITLISTED",
  "durability": "COMMITTED",
  "allocation_state": "FINALIZED",
  "application_version": 4,
  "queue_revision": 108,
  "waitlist_position": 2,
  "position_is_provisional": false
}
```

`FINALIZED` describes an allocation round, not a guarantee that rank can never
change after withdrawals or administrative actions. Return structured causes for
permitted changes. A timeout means the client lacks an answer; it does not prove
the operation failed. Retry or query with the same operation identity.

## A practical sequence of changes

1. **Define the contract and measure current behavior.** Specify admission order,
   priority policy, durability, allowed transitions, and rank semantics. Trace an
   operation from admission to durable write to display. Reproduce failures
   before changing architecture.
2. **Fix local correctness first.** Separate metadata warming from allocation
   state, unify active queue ranking/promotion, cover early withdrawal, introduce
   versioned reads, and replace the priority timer-only assumption with a drain
   barrier. Apply withdrawal/status/deadline rules consistently on every path.
3. **Make recovery explicit.** Durable transition/outbox records, receipt/event
   reconciliation, quarantine, retention, Redis persistence policy, alerts, and
   failure-injection tests. Define what happens when either store is unavailable.
4. **Compare simpler authority choices.** At today's workload, benchmark a short
   PostgreSQL transaction with durable operation identity against a hardened
   Redis admission log. Waiting on one row is lock contention; it is not itself
   a deadlock. Diagnose lock cycles from traces instead of attributing all
   timeouts to PostgreSQL's inability to handle concurrency.
   [PostgreSQL locking](https://www.postgresql.org/docs/15/explicit-locking.html).
5. **Scale with measured bottlenecks.** Add bounded API/worker capacity, spread
   independent activities, and only then consider more complex partitioning or
   regional allocation.

## What Docker, Kubernetes, and distribution contribute

Docker already packages the API and worker separately, making reproducible
environments and disposable fault experiments practical. It does not define the
registration commit point. Kubernetes could schedule replicas, replace failed
pods, and scale supported workloads using resource or custom metrics. It cannot
repair incorrect state transitions. Autoscaling reacts through a control loop;
pre-provisioning before a known registration opening can be more useful than
waiting for a surge to trigger it.
[Kubernetes HPA](https://kubernetes.io/docs/concepts/workloads/autoscaling/horizontal-pod-autoscale/).

For workers, queue age and database saturation may be better signals than CPU
alone. Bound maximum workers by database capacity; adding workers while the same
activity row is saturated can increase waiting. Graceful termination, reclaim,
compatible event-schema versions, readiness, scheduler ownership and migration
coordination become deployment concerns as replicas increase.

The current script touches `activity:42:count`, `activity:42:participants`,
`activity:42:ticket_seq`, and one global stream. A local hash-slot calculation
gives **15101, 11601, 14415, and 16084**, respectively. It cannot simply be moved
unchanged to Redis Cluster, whose multi-key operations require colocated keys.
An activity tag such as `activity:{42}:count` can colocate related state, but
the event stream must share the tag too, or use a partition-local event bridge
with an explicit recovery protocol. Keeping one global stream defeats a naive
per-activity tagging migration.
[Redis Cluster specification](https://redis.io/docs/latest/operate/oss_and_stack/reference/cluster-spec/).

Partitioning by activity scales independent demand. One activity with a million
simultaneous applicants remains a hot resource. Possibilities to **study** include
one authoritative sequencer per activity, a replicated durable log, a bounded
admission queue, and disjoint seat quotas/escrow. Quotas can preserve capacity
under appropriate ownership rules but introduce stranded seats, rebalancing,
and a different fairness policy. During network partitions, decide which
authority may still allocate; independently accepting against the full capacity
at every replica is unsafe. Strong global ordering requires coordination, and
its latency/failure costs should be evaluated rather than hidden.

“One million registered users,” “one million requests over an hour,” and “one
million attempts on the same activity in one second” are different workloads.
Measure burst shape and contention, not only account count.

## Research questions and experiments

These are learning/research directions, not novelty or expertise claims.

| Question | Baselines or intervention | What to measure |
| --- | --- | --- |
| How can fast acknowledgment preserve a user's confirmed outcome across refresh and failure? | PostgreSQL confirmation; Redis receipt; versioned durable operation + read-your-writes token | p50/p95/p99 acknowledgment and confirmation latency, stale regressions, lost accepted operations, recovery time |
| When is a waitlist rank reliable enough to display? | Immediate partial rank; cutoff/watermark; one active ordered queue | rank reversals caused by incomplete views, position error against a complete-prefix oracle, added waiting and poll load |
| How can cohort allocation include every request accepted before close? | Fixed 60-second buffer; explicit close-and-drain barrier | accepted requests omitted, unresolved applications, time to finalization under backlog/crash |
| How much coordination is needed for a hot scarce resource? | One sequencer; activity partitions; disjoint quotas | oversubscription, policy-order violations, seat utilization, tail latency, availability and rebalance cost |
| Can capacity scale without overwhelming the database? | Fixed workers; CPU scaling; queue-age scaling with a database concurrency cap | oldest-event age, lock waits, connections, latency, cost and recovery after a burst |
| Can interface wording communicate temporary uncertainty honestly? | Immediate final-looking success; explicit confirming state; bounded completion wait | task completion, refresh/retry behavior, misunderstanding and user-reported trust in a separately consented usability study |

Use independent activities and one highly contested activity; mixed network
delays; duplicate requests; worker crashes before/after commit and before ACK;
Redis failure; cache rebuilding during intake; deadline crossing with backlog;
withdrawal before persistence; and old responses arriving after newer ones.
Record versions, configuration and hardware. Check capacity, one application per
identity, policy order, no resurrection after terminal transitions, complete
cutoff coverage, and eventual terminal resolution. Add equal timestamps and
clock changes. Keep external SMS/email side effects mocked in experiments.

## Connections to IoT, robotics, and other applications

The transferable question is how a system distinguishes **accepted work,
committed state, observed state, and completed effects** across delayed messages.

- **IoT telemetry:** a gateway can acknowledge a reading before a cloud projection
  updates. Sequence numbers and freshness metadata help distinguish missing,
  delayed and duplicate readings. Event-time and processing-time order may differ.
- **Robot task dispatch:** a dispatcher receiving a command is different from a
  robot accepting it or physically completing it. Retries need operation identity;
  obsolete commands need validity rules. Repeating a physical action cannot be
  made safe merely by adding a database unique constraint.
- **Shared robot chargers or machines:** limited-resource scheduling resembles
  seats and waitlists, but adds travel time, task deadlines and physical safety
  constraints. This is a possible research analogy, not a validated controller.
- **Tickets, appointments and inventory:** reservation, payment/approval,
  expiration, cancellation and projections create comparable state boundaries.

ROS 2's design discussion distinguishes message deadlines, liveliness and
lifespan, providing a concrete reading lead for timing/freshness questions.
Its 2019 design text is not a current implementation guarantee for every ROS
middleware. CAMS experience does not establish robotics, embedded control,
real-time scheduling or ROS expertise.
[ROS 2 QoS design](https://design.ros2.org/articles/qos_deadline_liveliness_lifespan.html).

## Evidence and limits

- Existing checks: **50 passed** across `test_shared_priority.py`,
  `test_register_happy.py`, and `test_waitlist.py`, using disposable PostgreSQL 15
  and FakeRedis. These validate their covered cases, not absence of other races.
- Additional observation checks: **8 passed**, including two follow-up checks
  focused on direct ordinary-registration state reversals. Passing means the
  documented limitation was reproduced, not that the behavior is desirable. See
  [`evidence/test_registration_consistency_observations.py`](evidence/test_registration_consistency_observations.py).
- The Lua command-error scenario was independently reproduced using disposable
  Redis **8.6.1** with networking disabled. FakeRedis emits a different exception
  for that injected wrong-type case; both retained the earlier writes.
- Hash-slot values were computed locally with `redis.crc.key_slot`; a multi-node
  Redis Cluster was not deployed.
- No live server, logs, outreach records or selected CV were accessed; no
  registration fixes, deployment, email or scheduling actions were performed.
  Other crash windows, H5 stale-response timing and million-user behavior remain
  source-derived risks/hypotheses pending targeted experiments.

Run the saved observations **on their own**, from the backend checkout:

```bash
.venv/bin/python -m pytest -c pytest.ini docs/reviews/evidence/test_registration_consistency_observations.py -q
```

They use the repository's throwaway-database fixture; Docker access is required.
Do not point test configuration at an application database. Exact observations
may change as the implementation is fixed; update the record and outreach
language together. The independent real-Redis reproduction is also saved:

```bash
.venv/bin/python docs/reviews/evidence/observe_redis_script_failure.py
```

It starts and removes a uniquely named `redis:alpine` container, with networking
disabled and no application volumes attached. The image tag is mutable; the
script reports its actual version. The recorded run used Redis 8.6.1.

External documentation was checked on 16 November 2026;
verify version-specific behavior against the actual deployment before changes.

## Documentation conflicts to keep out of outreach

`decisions/0007-atomic-registration-vending-machine.md` uses “absolute fairness,”
microsecond guarantees, a ten-minute receipt/withdrawal model and performance
numbers that this review does not establish. `features/async-registration.md`
describes a historical 202/polling path and treats stream length as pending work.
`learning/topics/concurrency-patterns.md` records an earlier synchronous-design
preference. Preserve those as historical decisions, not interchangeable current
specifications. This review and the actual owning code take precedence for the
specific behavior inspected here.
