# Cloud Computing Course Report — Living Draft

**Working title:** Design and Experimental Evaluation of an Activity-Aware Messaging Architecture Using FastAPI, PostgreSQL, Redis and a Go WebSocket Gateway. **Subject to change if experiments are narrower.**

**Status:** DRAFT / NOT SUBMITTED / ALL MEASUREMENTS PENDING  
**Deadline:** 2026-12-08 (PDF and printed copy, at least five body pages excluding cover, abstract and references per prior course instructions).  
**AI use:** Instructor reportedly withdrew the previous prohibition; user must study, verify, revise and follow remaining assignment requirements.  
**Source of figures:** `docs/engineering/ARCHITECTURE.md` and reproducible `docs/experiments/` records (to be created when experiments run).  
**Template:** Transfer to the university's official report template during final preparation.

## Abstract — PENDING

Complete only after implementation and evaluation. Include research problem, implemented configuration, controlled comparisons, actual findings and limitations. **Do not supply numbers before experiments.**

## 1. Background and Motivation — Initial draft (review and personalize)

Campus activity organizers need reliable communication around registration, attendance, announcements and student questions. General-purpose group chat makes activity data and communications difficult to coordinate. An activity-aware messaging system can integrate authorization, message history and future AI support with the existing Campusly activity management platform. The cloud-computing challenge is to support concurrent clients and recover from disconnections while separating durable state from ephemeral real-time delivery.

The study examines a conventional persistent messaging baseline and an independently runnable Go real-time gateway. It focuses on measured latency, resource use, failure recovery and engineering complexity rather than assuming microservice separation is intrinsically faster.

## 2. Scope and Requirements — Proposed, to verify against code

- Students join by following the activity announcement link. The active organization president manages official notices and deletion.
- PostgreSQL stores durable, ordered messages; REST APIs validate and persist them.
- Live updates are delivered over authorized WebSockets; disconnected clients recover via history API.
- Redis fans out events in both configurations. The Go gateway isolates connection management in B1.
- Authentication, role validation and room membership are enforced across boundaries.
- AI agent design is excluded from the core Cloud benchmark; later AI is an event consumer.

## 3. Architecture and implementation — M1 and M2 draft for owner review

**IMPLEMENTED.** The persistent baseline uses FastAPI and PostgreSQL. The activity creation transaction records a pending discussion request for a president-created activity. A second transaction creates the unique room and clears the request. Recovery checks these records under a lock, so a failed provisioning attempt leaves an activity available and a repeated request can discover an earlier successful commit.

A student redeems the opaque token using an authenticated request. A message write checks room membership and allocates its sequence under a lock on that room. The sender supplies a UUID that stays the same across retries. The message, sequence advance and versioned outbox records commit together. A disconnected client can read the next page using its last durable sequence. One cost of this design is serialization of simultaneous writes to a busy room.

**TESTED.** Synthetic HTTP requests exercised two senders, concurrent retries, outbox failure and a fresh API process reading committed history. The automated restart test kept PostgreSQL running. A separate manual run restarted the PostgreSQL container with its volume retained and recovered the same single message after restarting the API. The tests covered access and persistence correctness. Latency, throughput, crash recovery of PostgreSQL itself and fanout delivery remain unmeasured. [M1 evidence and reproduction](../engineering/M1_IMPLEMENTATION.md) · [Sequence diagram](../engineering/ARCHITECTURE.md)

**IMPLEMENTED.** Both configurations use the same outbox worker, which publishes committed event metadata to a room-specific Redis channel. Retry scheduling preserves the original event timestamp. The comparison protocol and measured results belong in later sections.

**IMPLEMENTED (admission).** FastAPI checks active student identity and room membership before issuing a 60-second subscription ticket. It carries the activity, room and student identifiers. A dedicated signing key isolates gateway verification from login credentials.

**IMPLEMENTED (B0).** FastAPI accepts an initial authentication frame with a five-second deadline, subscribes to Redis, then confirms readiness. Each connection has a 64-event queue. Overflow, a five-second write timeout or a deleted-room event ends the connection. A renewed Redis subscription also ends it because the intervening gap may contain a deletion.

**IMPLEMENTED (B1).** Go verifies the same scoped ticket and subscribes to the same Redis channel as B0. It applies the same per-connection queue capacity and write timeout. Health checks include a bounded Redis ping.

**IMPLEMENTED (reproduction).** The two start scripts allocate a disposable PostgreSQL database and Compose Redis service, then run the same single-worker API and dispatcher. A child command exercises synthetic clients on loopback. Each invocation generates fresh secrets that stay fixed throughout the run.

**IMPLEMENTED (instrumentation).** The generator saves send, acknowledgement and receive timestamps, correlated by the canonical message ID. Percentiles use nearest ranks, and a negative acknowledgement-to-receipt interval is retained. Missing deliveries use an explicit denominator. Before-and-after process samples cover the API, dispatcher and, in B1, the gateway. PostgreSQL and Redis resource costs require separate observation.

**IMPLEMENTED (admission race).** After Redis acknowledges the subscription, both servers recheck the signed ticket with FastAPI. A room erased before the subscription cannot admit a client with an unexpired ticket. A deletion after the recheck arrives on the subscribed channel.

**OBSERVED.** Denying Redis publication left a committed message pending in PostgreSQL. Restoring permission delivered its canonical ID to the connected subscriber on the next attempt. [Reproduction](../engineering/M2_IMPLEMENTATION.md)

## 4. Methodology — PROPOSED; not run

**Instrumentation note.** Each WebSocket process logs a cumulative counter on queue overflow. A slow-reader experiment must distinguish buffered traffic from an observed overflow.

The workload client measures send-to-ack and ack-to-WebSocket receipt separately. Both use the same host monotonic clock. The raw recorder check exercises the CSV and JSON outputs. [M2 evidence](../engineering/M2_IMPLEMENTATION.md)

See `docs/engineering/RESEARCH_PROTOCOL.md` for baseline conditions, workloads, metrics and failure injection. Add exact code revision, machine specifications, software versions, run commands, warmup, repetitions, variable controls, timing method and measurement uncertainty before running.

## 5. Experimental Results — PENDING / NOT MEASURED

| Condition | Trial count | API p95 (ms) | Fanout p95 (ms) | Delivery success | CPU/RAM | Notes |
|---|---:|---:|---:|---:|---|---|
| B0: FastAPI baseline | — | — | — | — | — | Not run |
| B1: Go gateway + Redis | — | — | — | — | — | Not run |

Add chart source files and raw-data path before interpreting results. Never put estimated numbers in this table as if observed.

## 6. Analysis and Discussion — PENDING

Analyze changes relative to baseline, tradeoffs, failure behavior, scalability limits, permissions and deployment burden. Explicitly distinguish correlation from causality and state variability across runs.

## 7. Limitations — PENDING

Address hardware/network scope, synthetic workloads, short run lengths, measurement bias, small sample sizes, missing production tests and any unimplemented comparison.

## 8. Conclusion — PENDING

Summarize only what the implemented system and data support.

## References — TO COLLECT

Gather official documentation and academic sources used. For each technical claim, record title, author/organization, URL or DOI, access/publication date and citation location. Verify references before submission.

## Student review / comprehension gate

- [ ] I can explain why persistent messaging needs durable state, an outbox and reconnection protocol.
- [ ] I can interpret every diagram and metric included in the final report.
- [ ] I have inspected implementation, run scripts and raw data for all reported results.
- [ ] I have revised the text and checked the official template, PDF and printed copy.
- [ ] No `PENDING` unverified result is presented as a finding.

**PROPOSED M3 trial protocol (frozen before collection).** The paired experiment crosses connection count, per-room rate, payload size and room count. It uses three repetitions, identical scheduling on the two topologies and single-client monotonic timestamps. A 1,200 MiB available-memory floor applies before each group. [Frozen environment, workload, resource boundaries and run order](../experiments/m3/manifest.json)

**IMPLEMENTED (failure protocol).** Each topology gets a separate fresh lab for faults. The driver retains HTTP retry status, history equality, unique and duplicate deliveries, and monotonic recovery intervals. It kills only the socket process confirmed to be a sibling created by its launcher. It verifies the Compose labels and loopback port before restarting the disposable Redis container. A slow application reader pauses while a second subscriber keeps reading.
