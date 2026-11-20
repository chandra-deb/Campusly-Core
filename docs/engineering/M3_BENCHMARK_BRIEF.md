# M3 delegation brief — benchmark evidence

**Prepared:** 2026-11-21 · **Status:** Authorized to start when M2's engineering exit criteria are met. Internal timeline windows are ignored; run continuously, gated by evidence quality.  
**Scope:** M3 only. Do not perform M4 submission work in this task. When M3 exits, continue with [`M4_REPORT_BRIEF.md`](M4_REPORT_BRIEF.md).  
**Branch:** continue on the current feature branch; no push.

## Read first, in order

1. [`AGENTS.md`](../../AGENTS.md)
2. [`CONSTITUTION.md`](CONSTITUTION.md) — especially §F study design
3. [`MILESTONES.md`](MILESTONES.md)
4. [`RESEARCH_PROTOCOL.md`](RESEARCH_PROTOCOL.md) — the measurement contract
5. [`ARCHITECTURE.md`](ARCHITECTURE.md)
6. [`M2_ASTRA_BRIEF.md`](M2_ASTRA_BRIEF.md) and the M2 evidence ledger
7. [`CLOUD_REPORT_DRAFT.md`](../reports/CLOUD_REPORT_DRAFT.md) §4–§7

## Goal and non-goal

**Goal:** reproducible measurements comparing the two deployed configurations, with raw data, scripts, graphs, an experiment manifest, and honest limitations.

**Non-goal:** no performance conclusion without measured runs, no statistical significance claim without adequate trials, no production claim, no M4 finalization. The report sections are filled from real outputs; nothing is estimated.

## Fixed owner decisions inherited from M2

- Redis fanout for **both** B0 and B1; no in-process fanout. The only comparison variable is where WebSockets terminate (FastAPI process vs Go process).
- The Go gateway is mandatory; the B0-only fallback is withdrawn.
- The combined M1–M4 teach-back and acceptance happen after all work finishes, not before M3.
- Do not push, deploy, publish, edit Notion, or mark any milestone accepted.

## Commit rules (owner requirement)

Commit contextually, file by file — one logical change per commit (one file or a tightly related set such as script + raw-data manifest). Never batch the milestone into one commit. **Commit messages must read as human-written**: plain language describing what changed and why, easy for the owner to follow. Never mention Codex, Astra, GPT, any AI agent or tool, and never add AI co-author or generated-by trailers. Record commit hashes in the evidence ledger.

## Order of work

1. **Verify M2 prerequisites.** The dispatcher, subscription token, B0 baseline, Go gateway, start scripts and delivery instrumentation must exist and be runnable. If any is missing, stop and report the concrete blocker; do not substitute a simulated client for a missing component without labeling it.
2. **Freeze a configuration manifest before running.** Record git commit, OS/CPU/RAM, Docker/Go/Python/PostgreSQL/Redis versions, topology, container resource limits, network, payload sizes, room counts, warmup, trial duration, random seeds, clock method, and any background workload. Note clock synchronization; if hosts differ, use a loopback acknowledgment protocol rather than subtracting wall clocks.
3. **Run the identical workload generator against B0 and B1.** 50/200/500 connections, 1/5/20 messages per second per active room, 128-byte and 1-KiB payloads, one versus multiple rooms. Do not overload the machine. ≥3 trials when feasible; record every trial, including discarded ones with reasons.
4. **Failure injection.** Gateway restart, Redis restart, client disconnect/reconnect, duplicate sends, and a slow client. Record delivery success, duplicates, recovery duration and error rate.
5. **Persist raw evidence.** Per-trial CSV/JSON, generator scripts, graph source files and the manifest go in `docs/experiments/`. Never overwrite a failed run with a cleaner-looking one; keep it and explain it.
6. **Update the living documents in the same commits.** Cloud report §4 (methodology), §5 (results), §6 (analysis), §7 (limitations), §8 (conclusion); blog 004; the M3 evidence checklist in `MILESTONES.md`; diagrams in `ARCHITECTURE.md` if topology changed. Every number links to a commit, script, raw file and configuration.

## Metrics to record

API send latency p50/p95/p99; WebSocket delivery latency p50/p95/p99; throughput; persistence success; successful delivery; duplicate count; error rate; disconnect/reconnect duration; history recovery success; CPU/memory; resource use per connection; behavior after Redis or gateway restart; deployment complexity. **Keep API write latency separate from fanout delivery latency** and label each figure.

## Integrity rules

- Do not claim exactly-once delivery, guaranteed live delivery via Pub/Sub, throughput improvement, or statistical significance without evidence.
- If a condition cannot be run, write `PENDING / NOT MEASURED`, never an estimate.
- Synthetic data only; no private student messages.
- Distinguish `PROPOSED`, `IMPLEMENTED`, `TESTED`, `OBSERVED` and `PENDING` in every document.

## Exit evidence

Reproducible scripts, frozen config, raw runs (≥3 trials where feasible), graphs, failure log and limitations; Cloud report §4–§7 and blog 004 updated from those outputs; M3 checklist in `MILESTONES.md` with commands and counts. No M4 work and no acceptance claim.
