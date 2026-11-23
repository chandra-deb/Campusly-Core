# Campusly Research Protocol — Phase-Gated Study

## Authority and timing of work

L5/L50 is OWNER_ACCEPTED. The owner reviewed local messaging through L4, including real sender names and persistent My Discussions, on 2026-11-23. AI design comes next. Each implementation milestone needs explicit approval. Cloud work requires owner acceptance of the local AI slice and separate Cloud authorization. Historical M3 evidence needs provenance checks at C00.

There is no internal schedule or arbitrary page target. Official course instructions and the owner's academic verification remain binding. Research results are not fabricated to complete an outline.

## Cloud study — after authorization only

**RQ1:** With Redis fanout held constant, how does the integrated FastAPI WebSocket baseline (B0) compare with a dedicated Go WebSocket gateway (B1) in write latency, fanout tail latency, resource use and recovery?

**RQ2:** For B1 with 1/2/4 gateway instances, how does replica count change sustainable concurrent subscriptions, tail latency, delivery/privacy correctness, failure isolation and cost? Compare **equal total budget** and **equal per-replica budget** separately.

**RQ3:** Under equivalent workload and resources, what changes when fixed-replica workloads are orchestrated in Kubernetes rather than a simpler container deployment? Which effects are orchestrator effects and which reflect host/network differences?

**RQ4 (conditional):** Does autoscaling meaningfully change service-level violations, recovery or resource spending? Use an appropriate metric, not CPU as an unexamined proxy for connected sockets.

**RQ5 — API and combined scaling.** Hold gateway count at one while testing 1/2/4 API instances where feasible. Hold API count at one for the gateway series. Add a matched 2×2 combined condition and a larger pair only with a justified budget. Compare fixed total and fixed per-replica resources separately. Hold AI load constant. Kill one API instance, one gateway and one claiming worker in separate trials. Measure readiness, pool waits, outbox lag, duplicate effects, reconnect gaps and time to recovery alongside throughput and tail latency.

### Mandatory research controls

- Preserve a fixed baseline path: FastAPI owns auth/REST/DB writes; PostgreSQL holds messages+transactional outbox; dispatcher pushes to Redis; FastAPI/Go sockets deliver only to authorized audiences; offline gaps recover via PostgreSQL.
- Reproduce original reference workload factors where feasible (50/200/500 connections, 1/5/20 messages/sec per active room, 128B/1KiB bodies, single/multiple rooms). Add a **separate** private-audience condition; do not mix it silently with the older public-only baseline.
- Freeze commit, hardware/OS, versions, process counts, DB/Redis config, limits, topology, seeds, warmup, trial duration and clocks **before** each run. Prefer 3+ repetitions where feasible; retain failed/discarded trials with reasons.
- Measure write API p50/p95/p99 latency, durable outcomes, realtime fanout p50/p95/p99, correct/duplicate/missing/wrong-room deliveries, per-client CPU/RSS and full-system resource boundaries, reconnect/history recovery, faults, service-level breaches and infrastructure consumption.
- Isolate the generator where possible and demonstrate it is not the bottleneck. When one physical host simulates many nodes, do not claim machine-level fault tolerance. A pod restart is not node failure.
- Test private-audience isolation under both one and multiple gateway replicas; a favorable throughput number cannot excuse leakage.
- Store raw rows and figures, audit pipeline, manifests, revisions, deviations and limitations. Every numerical claim links to actual observed evidence. Redis Pub/Sub does **not** provide guaranteed exactly-once delivery.

### Docker credit restriction

The owner reports a $250 Docker credit, but its exact entitlement/conditions must be verified. **Do not spend, redeem or provision against it** during product development. Obtain explicit approval before any research spending and establish billing limits/resource constraints. Do not assume the credit buys VPS or managed Kubernetes resources.

## ML / AI study — explicitly deferred

Future ML work belongs in the AI repository. Freeze synthetic held-out questions, source permissions, expected actions and labels. Measure grounding, unnecessary interruptions, abstention, integrity and cost separately from infrastructure capacity. Approval for local product testing grants no permission for formal experiments or real conversation processing.
