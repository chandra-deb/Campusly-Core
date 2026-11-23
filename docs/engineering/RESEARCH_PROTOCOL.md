# Campusly Research Protocol — Phase-Gated Study

## Authority and timing of work

**Current work is local end-to-end messaging development and correctness**, not formal performance measurement or report drafting. No benchmark matrix, Kubernetes cluster or Docker credit use is authorized before the owner manually accepts the local feature **and separately authorizes research**. Old M3 experiments in the supplied ledgers are historical; re-audit the branch, raw data, methods and reproducibility before reusing those numbers.

There is no internal schedule or arbitrary page target. Official course instructions and the owner's academic verification remain binding. Research results are not fabricated to complete an outline.

## Cloud study — after authorization only

**RQ1:** With Redis fanout held constant, how does the integrated FastAPI WebSocket baseline (B0) compare with a dedicated Go WebSocket gateway (B1) in write latency, fanout tail latency, resource use and recovery?

**RQ2:** For B1 with 1/2/4 gateway instances, how does replica count change sustainable concurrent subscriptions, tail latency, delivery/privacy correctness, failure isolation and cost? Compare **equal total budget** and **equal per-replica budget** separately.

**RQ3:** Under equivalent workload and resources, what changes when fixed-replica workloads are orchestrated in Kubernetes rather than a simpler container deployment? Which effects are orchestrator effects and which reflect host/network differences?

**RQ4 (conditional):** Does autoscaling meaningfully change service-level violations, recovery or resource spending? Use an appropriate metric, not CPU as an unexamined proxy for connected sockets.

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

Keep only future seams for a least-privilege bot account, scoped membership, authorized application API posting and a durable/idempotent worker hook. Public group membership does **not** authorize private inquiry access. No models, prompts, response policy, datasets, LLM evaluation or ML report drafting now. Reopen only when the owner decides after the local messaging work and Cloud phase.
