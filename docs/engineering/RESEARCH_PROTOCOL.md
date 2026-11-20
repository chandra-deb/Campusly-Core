# Research Protocols — Cloud and ML

The experiments are **proposals, not completed results**. Use approved synthetic/anonymized data. Document deviations before running tests.

## Cloud Computing: messaging and WebSocket gateway

**Working question:** Under controlled client workloads, how do an integrated FastAPI WebSocket baseline (B0) and a FastAPI + Redis + Go gateway deployment (B1) differ in latency, resource utilization, recovery and operational complexity? Direction of improvement is unknown before measurement.

**Configurations:**
- B0: FastAPI REST + PostgreSQL + FastAPI WebSocket (document process counts and concurrency model).
- B1: Same persistence APIs/data and a Go WebSocket gateway with Redis fanout.
- B2 stretch: two Go gateway instances, controlled resource budgets and consistent event distribution.

**Proposed workload:** 50/200/500 client connections, 1/5/20 messages per second per active room, 128 B/1 KiB text payloads, one/multiple rooms, ≥3 trials when feasible. Adjust to available hardware, use identical workload generators.

**Record:** Git commit, OS/hardware/network, Docker version/limits, dependencies, warm-up and run duration, seeds, test clients/rooms, clock synchronization, CPU/memory, persistence latency, p50/p95/p99 fanout/ack latency, successful delivery, duplicates, error rate, reconnect recovery, failure injection (gateway/Redis restart), and resource usage per connection. Distinguish write API latency from delivery latency.

**Do not claim:** delivery exactly once, guaranteed live delivery via Pub/Sub, throughput improvement, statistical significance, or successful production deployment without evidence.

**Fallback — withdrawn by owner 2026-11-21.** The Go WebSocket gateway is mandatory for M2. Do not report a B0-only comparison or narrow the title/hypothesis because the gateway is late without a new explicit owner decision. If the gateway is blocked, record the concrete blocker and stop; do not fabricate a comparison. Original fallback retained for traceability: "If Go is late, report a smaller B0 system and fault/reconnect tests with an honest revised title; do not fabricate a comparison."

## Machine Learning: activity question-answering

**Working question:** Does giving an LLM authorized activity information and read-only tools improve accuracy and proper escalation over static rules or generic LLM prompts?

- M0: Deterministic FAQ/keyword baseline.
- M1: LLM with supplied static published activity description.
- M2: LLM with authorized read-only activity/registration tools, reference-grounded answers, abstention/escalation policy.
- M3 stretch: summarize or retrieve prior approved content.

**Evaluation design:** 60–100 draft question cases to start, with representative known facts, missing data, conflicting rules, private statuses, unsafe requests, out-of-scope chat and prompt-injection cases; separate development and held-out samples. Record model/API version, temperature, prompts, costs, latency, correct references, error examples, escalation ground truth, privacy violations and confidence limits.

**Measures:** answer correctness and groundedness, hallucination rate, appropriate abstention, escalation precision/recall and false escalations, p50/p95 latency and cost per question. An assistant demo is not a valid substitute for a controlled comparative evaluation.

**Research integrity:** Keep the original data, metric definitions, scripts and references for all evidence; no private student chat transcripts in third-party tools or public artifacts without authorization.
