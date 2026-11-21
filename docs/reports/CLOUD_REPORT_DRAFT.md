# Cloud Computing Course Report — Living Draft

**Working title:** Design and Experimental Evaluation of an Activity-Aware Messaging Architecture Using FastAPI, PostgreSQL, Redis and a Go WebSocket Gateway.

**Status:** DRAFT / NOT SUBMITTED / M4 DRAFT ASSEMBLED FROM MEASURED M1–M3 EVIDENCE / OWNER REVIEW, TEACH-BACK AND ACCEPTANCE PENDING

**Deadline:** 2026-12-08 (PDF and printed copy). **PENDING — page-count rule unverified:** earlier notes mention at least twenty five body pages excluding cover, abstract and references, but no course instruction or rubric file is present in this repository. The student-owner must confirm the actual rule from the course instructions before submission; it is not asserted here as confirmed.  
**AI use:** Instructor reportedly withdrew the previous prohibition; user must study, verify, revise and follow remaining assignment requirements.  
The figures use the [architecture diagram](../engineering/ARCHITECTURE.md) and [audited M3 results](../experiments/m3/results). Sections 4–7 derive from the [frozen manifest](../experiments/m3/manifest.json) and the [M3 evidence ledger](../engineering/M3_IMPLEMENTATION.md). The [reproducibility manifest](M4_REPRODUCIBILITY_MANIFEST.md) and [M4 evidence ledger](../engineering/M4_REPORT_EVIDENCE.md) collect commits, commands and artifact paths.

**Template: PENDING — template not obtained.** The university's official report template is not present in the repository. Markdown remains the source of truth; the student-owner must obtain the template and transfer the verified text before submission. No page count or template rule is claimed as confirmed.

**Print-ready files (prepared, not submitted or printed):** [A4 HTML](build/CLOUD_REPORT_DRAFT.html) and [PDF](build/CLOUD_REPORT_DRAFT.pdf), rebuilt from this Markdown by `docs/reports/build/build.sh`. The print build appends the committed Mermaid diagrams from [figures/](figures/README.md). The student-owner must still check the template, PDF and any printed copy.

## Abstract — DRAFT / OBSERVED M3 RESULTS

This draft reports a controlled comparison of two ways to terminate WebSockets for an activity-aware messaging prototype built with FastAPI, PostgreSQL, Redis and a Go gateway. Both configurations committed messages and outbox events transactionally in PostgreSQL and fanned out committed event metadata through Redis; the only changed variable was the WebSocket termination process (FastAPI in B0, a separate Go process in B1). A frozen crossed design covered 50, 200 and 500 sockets, one or two rooms, 1, 5 and 20 messages per second per room, and 128-byte and 1-KiB bodies, repeated three times per topology: 216 trials and 108 matched pairs. Per topology, all 4,212 writes were committed and verified in history and all 702,000 expected subscriber receipts were recorded, with zero duplicate or wrong-room receipts. At the heaviest two-room, 1-KiB condition, median HTTP acknowledgement p95 was 4.98 s for B0 and 3.51 s for B1, while median acknowledgement-to-receipt fanout p95 was 125.86 ms and 125.79 ms. Across matched pairs, B1 had lower fanout p95 in 75 of 108 pairs (median paired difference −12.08 ms) and lower summed application-process RSS in 108 of 108 pairs (median paired difference −249.60 MiB). These are three-second loopback bursts on one shared host; sustained capacity, queue saturation, production tail latency and statistical significance were NOT MEASURED. [Results](../experiments/m3/results/cells.csv) · [Paired differences](../experiments/m3/results/paired.csv) · [Manifest](../experiments/m3/manifest.json)

## 1. Background and Motivation — Initial draft (review and personalize)

Campus activity organizers need reliable communication around registration, attendance, announcements and student questions. General-purpose group chat makes activity data and communications difficult to coordinate. An activity-aware messaging system can integrate authorization, message history and future AI support with the existing Campusly activity management platform. The cloud-computing challenge is to support concurrent clients and recover from disconnections while separating durable state from ephemeral real-time delivery.

The study examines a conventional persistent messaging baseline and an independently runnable Go real-time gateway. It focuses on measured latency, resource use, failure recovery and engineering complexity rather than assuming microservice separation is intrinsically faster.

## 2. Scope and requirements of the prototype

- Students join by following the activity announcement link. The active organization president manages official notices and deletion.
- PostgreSQL stores durable, ordered messages; REST APIs validate and persist them.
- Live updates are delivered over authorized WebSockets; disconnected clients recover via history API.
- Redis fans out events in both configurations. The Go gateway isolates connection management in B1.
- Authentication, role validation and room membership are enforced across boundaries.
- AI agent design is excluded from the core Cloud benchmark; later AI is an event consumer.

## 3. Architecture and implementation — M1 and M2 draft for owner review

**IMPLEMENTED.** The persistent baseline uses FastAPI and PostgreSQL. The activity creation transaction records a pending discussion request for a president-created activity. A second transaction creates the unique room and clears the request. Recovery checks these records under a lock, so a failed provisioning attempt leaves an activity available and a repeated request can discover an earlier successful commit.

A student redeems the opaque token using an authenticated request. A message write checks room membership and allocates its sequence under a lock on that room. The sender supplies a UUID that stays the same across retries. The message, sequence advance and versioned outbox records commit together. A disconnected client can read the next page using its last durable sequence. One cost of this design is serialization of simultaneous writes to a busy room.

**TESTED.** Synthetic HTTP requests exercised two senders, concurrent retries, outbox failure and a fresh API process reading committed history. The automated restart test kept PostgreSQL running. A separate manual run restarted the PostgreSQL container with its volume retained and recovered the same single message after restarting the API. The tests covered access and persistence correctness. At M1, latency, throughput and fanout were still pending; those were measured later and are reported in §§4–6. PostgreSQL crash recovery remains unmeasured. [M1 evidence and reproduction](../engineering/M1_IMPLEMENTATION.md) · [Sequence diagram](../engineering/ARCHITECTURE.md)

**IMPLEMENTED.** Both configurations use the same outbox worker, which publishes committed event metadata to a room-specific Redis channel. Retry scheduling preserves the original event timestamp. The comparison protocol and measured results belong in later sections.

**IMPLEMENTED (admission).** FastAPI checks active student identity and room membership before issuing a 60-second subscription ticket. It carries the activity, room and student identifiers. A dedicated signing key isolates gateway verification from login credentials.

**IMPLEMENTED (B0).** FastAPI accepts an initial authentication frame with a five-second deadline, subscribes to Redis, then confirms readiness. Each connection has a 64-event queue. Overflow, a five-second write timeout or a deleted-room event ends the connection. A renewed Redis subscription also ends it because the intervening gap may contain a deletion.

**IMPLEMENTED (B1).** Go verifies the same scoped ticket and subscribes to the same Redis channel as B0. It applies the same per-connection queue capacity and write timeout. Health checks include a bounded Redis ping.

**IMPLEMENTED (reproduction).** The two start scripts allocate a disposable PostgreSQL database and Compose Redis service, then run the same single-worker API and dispatcher. A child command exercises synthetic clients on loopback. Each invocation generates fresh secrets that stay fixed throughout the run.

**IMPLEMENTED (instrumentation).** The generator saves send, acknowledgement and receive timestamps, correlated by the canonical message ID. Percentiles use nearest ranks, and a negative acknowledgement-to-receipt interval is retained. Missing deliveries use an explicit denominator. Before-and-after process samples cover the API, dispatcher and, in B1, the gateway. PostgreSQL and Redis resource costs require separate observation.

**IMPLEMENTED (admission race).** After Redis acknowledges the subscription, both servers recheck the signed ticket with FastAPI. A room erased before the subscription cannot admit a client with an unexpired ticket. A deletion after the recheck arrives on the subscribed channel.

**OBSERVED.** Denying Redis publication left a committed message pending in PostgreSQL. Restoring permission delivered its canonical ID to the connected subscriber on the next attempt. [Reproduction](../engineering/M2_IMPLEMENTATION.md)

## 4. Methodology — IMPLEMENTED and TESTED

We compared WebSocket termination in FastAPI (B0) with termination in a separate Go process (B1). Both used the same FastAPI REST writes and membership checks, PostgreSQL instance type, Python outbox dispatcher and Redis Pub/Sub topology. In each trial a socket subscribed to one room. Its Redis notification contained the canonical entity ID and sequence. The 128-byte and 1-KiB payload sizes refer to the text sent over HTTP. [Architecture](../engineering/ARCHITECTURE.md) · [ADR-0025](../decisions/0025-live-discussion-delivery.md)

The frozen design crossed 50, 200 and 500 sockets with 1, 5 and 20 scheduled messages per second per room, two payload sizes, and one or two active rooms. Each topology ran all 36 conditions three times. Order within a repetition was shuffled using matched seeds. Topology order alternated between repetitions as specified in the manifest. A repetition started a fresh disposable lab. Its six connection-count and room-count groups each enrolled 24 synthetic accounts. Conditions within a group reused its admitted sockets. [Frozen manifest, commit e2a4049](../experiments/m3/manifest.json) · [Generator, revision 6e5b5b9](../experiments/m3/run.py)

A warmup write per room and a one-second pause preceded each three-second burst. The generator allowed outstanding writes to finish and waited a further two seconds for deliveries. One client clock recorded send, HTTP acknowledgement and WebSocket receipt. API latency is acknowledgement minus send. Fanout latency is receipt minus acknowledgement for the same canonical ID and can be negative. Each expected delivery is one successful write paired with one subscriber in its room. A history read checked the canonical IDs against the durable record. The audit reconstructed nearest-rank p50, p95 and p99 from raw CSVs and matched trials by condition, repetition and seed. [Raw data](../experiments/m3/raw) · [Independent audit](../experiments/m3/analyze.py)

CPU is host process CPU time divided by elapsed time. Memory is resident set size (RSS) summed across the API, dispatcher and Go process when present. Incremental KiB per socket uses a baseline taken before admission. The shared Docker VM provided PostgreSQL and Redis. The manifest records versions, image IDs, host and VM limits, workload timing and the predeclared memory floor. [Manifest](../experiments/m3/manifest.json)

## 5. Experimental results — OBSERVED

Each topology completed 4,212 of 4,212 writes, recovered all 4,212 IDs from PostgreSQL and recorded 702,000 of 702,000 expected subscriber receipts during the measurement windows. The audit counted zero duplicate receipts, wrong-room receipts and write errors. All 108 pairs had matching configurations and seeds. [Per-trial results](../experiments/m3/results/trials.csv) · [Matched differences](../experiments/m3/results/paired.csv)

The table reports medians across the three repetitions of each illustrated condition. Rate is the offered load **per room**. Completed writes/s uses the actual elapsed write interval across all rooms. The full 72-cell table includes the minimum and maximum for each metric. [Cell summaries](../experiments/m3/results/cells.csv)

| Sockets / rooms / rate / bytes | Endpoint | API p95 ms | Fanout p95 ms | Completed writes/s | CPU cores | RSS MiB |
|---|---|---:|---:|---:|---:|---:|
| 50 / 1 / 1 / 128 | FastAPI | 83.34 | 42.14 | 1.00 | 0.13 | 517.00 |
| 50 / 1 / 1 / 128 | Go | 46.88 | 27.28 | 1.00 | 0.13 | 336.16 |
| 200 / 2 / 5 / 1024 | FastAPI | 72.12 | 65.16 | 10.00 | 0.40 | 543.66 |
| 200 / 2 / 5 / 1024 | Go | 94.85 | 49.16 | 10.00 | 0.33 | 414.57 |
| 500 / 2 / 20 / 1024 | FastAPI | 4,979.73 | 125.86 | 15.17 | 0.80 | 856.33 |
| 500 / 2 / 20 / 1024 | Go | 3,506.98 | 125.79 | 19.59 | 0.76 | 564.32 |

![HTTP send to acknowledgement, with a logarithmic latency axis](../experiments/m3/results/api_p95_ms.png)

![Acknowledgement to receipt, with a linear latency axis](../experiments/m3/results/fanout_p95_ms.png)

**Fault injection.** In the final fresh labs, resubscribing after killing the socket process took 3,465 ms for FastAPI and 125 ms for Go. B0 also restarted its REST process. B1 kept REST running while its gateway restarted. Both subsequently delivered the probe and recovered its durable ID. Restarting Redis at a stable address allowed a write during the interruption in both topologies. From issuing the stop to confirming history recovery took 1,301 ms for B0 and 1,250 ms for B1. Each duration is one observation from the final procedure. [B0 fault records](../experiments/m3/failures/b0-attempt3) · [B1 fault records](../experiments/m3/failures/b1-attempt2)

An offline client recovered its missed ID in 59 ms on B0 and 67 ms on B1, including ticket issuance, resubscription and history read. Duplicate REST sends returned 201 then 200, one canonical ID, one history record and one live event. In a fresh room, a paused application reader subsequently received all 24 target IDs in both configurations. The continuously reading peer also received all 24. Queue saturation and the disconnect threshold remain unmeasured. The retained attempts document a changed Redis port and a delayed prior-phase event that affected the first slow-reader count. [Fault driver](../experiments/m3/faults.py) · [Attempt history](../engineering/M3_IMPLEMENTATION.md)

## 6. Analysis and discussion — OBSERVED

Go had a lower fanout p95 in 75 of 108 matched pairs. The median paired difference, Go minus FastAPI, was −12.08 ms. API p95 was lower in 58 pairs. At 500 sockets, two rooms, 20 messages/s/room and 1 KiB, both median fanout p95s rounded to 126 ms. Meanwhile the median HTTP p95 reached several seconds in both configurations. At the 40 writes/s aggregate offered rate, completed writes took longer than the three-second scheduling window. The timing split shows where the client waited. Identifying the cause within the API, database or shared host would require profiling. [Paired differences](../experiments/m3/results/paired.csv) · [Cell ranges](../experiments/m3/results/cells.csv)

Go had lower combined application-process RSS in all 108 pairs, with a median paired difference of −249.60 MiB. At the 500-socket condition above, incremental RSS per connection was 647.68 KiB for B0 and 219.40 KiB for B1, using the medians across repetitions. Go adds a process to build, start, configure, health-check and restart. B0 shares its process lifetime with REST. Both use a dedicated subscription signing key and consult the same admission endpoint. [Per-trial samples](../experiments/m3/results/trials.csv) · [Deployment and recovery record](../engineering/M3_IMPLEMENTATION.md)

## 7. Limitations — OBSERVED and PENDING

All trials ran on one shared four-core desktop through loopback, with a Docker Desktop VM for Redis and PostgreSQL. Each burst lasted three seconds and the three repetitions share hardware and software. At one message/s in one room there are only three HTTP acknowledgements per trial, so its p95 equals its maximum. Figures show observed ranges. Production tail latency, sustained capacity, mobile networks and statistical significance remain unmeasured. [Design and environment](../experiments/m3/manifest.json)

Resource samples exclude the database, Redis, client, VM and kernel network buffers. Earlier groups can affect allocator state. RSS deltas are therefore sensitive to run order and memory reclamation. Delivery success describes the recorded window and its admitted synthetic clients. Redis remains at-most-once live fanout, while PostgreSQL history enables recovery. [Raw evidence](../experiments/m3/raw) · [Delivery contract](../decisions/0025-live-discussion-delivery.md)

## 8. Conclusion — draft for owner review

Both configurations met the measured delivery and persistence checks. The separate gateway typically used less application-process memory and often reduced the post-acknowledgement fanout tail. Under the heaviest two-room, 1-KiB condition, most of the observed delay was already present by HTTP acknowledgement. These results support treating durable writes, live delivery and reconnect recovery as separate operational measurements. [Results](../experiments/m3/results/cells.csv)

## References

These are background and terminology sources for the technologies used. Measured results in this draft come only from the repository artifacts linked in each section, not from these references. Every URL below was checked on 2026-11-21 and returned HTTP 200 with a page title matching the entry. Access date for all entries: **2026-11-21**. No citation is listed that could not be checked.

| Ref | Title | Organization / author | URL | Used for |
|---|---|---|---|---|
| R1 | FastAPI documentation | FastAPI contributors | https://fastapi.tiangolo.com/ | §§2–4 REST writes, WebSocket endpoints |
| R2 | PostgreSQL Documentation | PostgreSQL Global Development Group | https://www.postgresql.org/docs/ | §3 durable messages and outbox |
| R3 | Redis Pub/sub | Redis | https://redis.io/docs/latest/develop/pubsub/ | §§3–4 at-most-once live fanout |
| R4 | RFC 6455: The WebSocket Protocol (published December 2011) | IETF | https://www.rfc-editor.org/rfc/rfc6455 | §§2–4 WebSocket terminology |
| R5 | The Go Programming Language | Go authors | https://go.dev/ | §3 B1 gateway runtime |
| R6 | websocket package — github.com/gorilla/websocket | Gorilla web toolkit | https://pkg.go.dev/github.com/gorilla/websocket | §3 B1 socket implementation |
| R7 | Docker Docs | Docker, Inc. | https://docs.docker.com/ | §4 reproducible disposable lab |
| R8 | time — Time access and conversions | Python Software Foundation | https://docs.python.org/3/library/time.html | §4 single-clock `perf_counter_ns` timing |
| R9 | pytest documentation | pytest developers | https://docs.pytest.org/ | verification commands and counts |
| R10 | Matplotlib — Visualization with Python | Matplotlib developers | https://matplotlib.org/ | §5 generated figures |
| R11 | SQLAlchemy 2.0 Documentation | SQLAlchemy authors | https://docs.sqlalchemy.org/en/20/ | §3 persistence layer |
| R12 | Alembic documentation | SQLAlchemy authors | https://alembic.sqlalchemy.org/ | §3 schema migrations |

## Student review / comprehension gate

- [ ] I can explain why persistent messaging needs durable state, an outbox and reconnection protocol.
- [ ] I can interpret every diagram and metric included in the final report.
- [ ] I have inspected implementation, run scripts and raw data for all reported results.
- [ ] I have revised the text and checked the official template, PDF and printed copy.
- [ ] No `PENDING` unverified result is presented as a finding.
