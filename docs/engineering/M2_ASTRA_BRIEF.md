# M2 delegation brief — GPT-6.2 Astra

**Prepared:** 2026-11-21 · **Status:** Authorized for implementation. Decision A is delegated; decisions B and C are closed by the owner. Internal timeline windows are ignored; M2 → M3 → M4 run continuously, gated by engineering exit criteria. Commits must be small, contextual and human-readable — file by file, never one batch commit.

**Target milestone:** M2 — realtime proof of concept (internal Nov 27–30 window ignored by owner decision; work continuously).

**Branch:** continue on `feature/activity-messaging-m1` unless a separate M2 branch is explicitly approved.  
**Owner decision (2026-11-21):** owner study, reading of the report and drafts, teach-back and acceptance for **M1–M4** are **deferred until all the work is finished**; one combined review follows. M1 is implemented and test-verified but **not accepted**. This is an explicit scope decision, not evidence of acceptance.

**Next:** when M2's engineering exit criteria are met, continue with [M3_BENCHMARK_BRIEF.md](M3_BENCHMARK_BRIEF.md).

## Read first, in order

1. [`AGENTS.md`](../../AGENTS.md)
2. [`CONSTITUTION.md`](CONSTITUTION.md)
3. [`MILESTONES.md`](MILESTONES.md)
4. [`ARCHITECTURE.md`](ARCHITECTURE.md)
5. [`RESEARCH_PROTOCOL.md`](RESEARCH_PROTOCOL.md)
6. [`M1_HANDOFF.md`](M1_HANDOFF.md)
7. [`M1_IMPLEMENTATION.md`](M1_IMPLEMENTATION.md)
8. [`ADR-0024`](../decisions/0024-activity-messaging-domain.md)
9. [Approved business spec v0.4](../specs/Campusly_Activity_Messaging_Business_Spec_DRAFT_v0.4.md)

Repository code outranks these documents where they disagree about implemented APIs.

## Goal and non-goal

**Goal:** a real-time fanout baseline, an optional Go gateway with scoped authorization, reconnect/history recovery, and the *instrumentation* that M3 will use.

**Non-goal:** no benchmark numbers, no performance claims, no M1–M4 acceptance until the combined owner review after M4. M2 ends with demonstrable behavior and evidence, not conclusions.

## Invariants — do not reopen

- FastAPI owns membership and permissions; PostgreSQL owns durable ordered history; Redis Pub/Sub is **at-most-once live fanout only**; the Go gateway never writes business tables.
- Messaging never reads registration, waitlist or participation-status state; membership is link-join only.
- A room ID is **not** a credential. Authorize a subscription with a short-lived, room-scoped token; close subscriptions only on `chat.room.deleted` (the only access-terminating event).
- No LLM/AI call in the persistence or broadcast path.
- `create_access_token()` in `app/core/security.py` hard-codes `type: "access"`. Add a **separate helper** for subscription tokens; do not reuse that function.
- Use disposable test databases only (`tests/database.py`). No development or staging database.

## Quarantine / drift risks

- Registration logic (ADR-0004, `RegistrationStatus`, `UserRegistrationState`, waitlist docs) applies **only** to the registration domain. Do not import it into messaging.
- Keep president checks in the single `require_organization_manager(activity_id)` capability, not scattered `role == PRESIDENT` checks.
- Stale `app/**/__pycache__` files are not implemented AI source.
- Only decision A is yours to make; record its rationale in ADR-0025. Decisions B and C are closed by the owner. Stop and ask only for a genuine blocker or any change to B or C. Otherwise proceed in small steps.

## Implementation order and exit tests

| # | Step | Exit evidence |
|---|---|---|
| 1 | **Outbox dispatcher** (Python worker): claim pending rows with `FOR UPDATE SKIP LOCKED`, publish to Redis, mark `dispatched_at`, retry with backoff, dedupe by `event_id`. Publish `chat.room.deleted` even though its room row is gone; hard-delete cascade already removed message events. | Injected publish failure retries once; each event published once; deletion event delivered after hard delete. |
| 2 | **Room-scoped subscription token** issued by FastAPI only after `member_room()` passes. Claims: `sub` (student id), `room`, `type="chat_subscribe"`, `exp` ~60 s. | Non-member, cross-room token, expired token and disabled account all rejected. |
| 3 | **B0 FastAPI WebSocket baseline**: `/api/activities/{id}/discussion/ws`, relay Redis events to authorized clients; ping/pong, bounded per-client queue, non-blocking send, write deadlines. Reconnect uses M1's `after_sequence` history. | Two clients receive one broadcast each; reconnect yields no duplicates; deletion closes the socket. |
| 4 | **B1 Go gateway** in `services/realtime-gateway/`: Go module, Dockerfile, `/healthz`, WS upgrade, HS256 JWT verify (`SECRET_KEY`/`ALGORITHM`, `type` and `room` claims), Redis subscribe, room-scoped fanout, heartbeat, slow-client handling. No DB writes. | Go unit tests with synthetic tokens plus integration against real Redis; multi-client broadcast and deletion-close demonstrated. |
| 5 | **Compose + scripts**: additive override plus `scripts/m2/start-b0.sh` and `start-b1.sh`; keep `CHAT_LINK_KEY` stable and pass the same signing secret to the gateway. Do not modify prod/staging compose files. | Both configurations start from scripts; multi-client broadcast and disconnect/reconnect shown. |
| 6 | **Instrumentation only**: loopback client records send→ack and ack→WS-delivery timestamps, p50/p95/p99, duplicates, errors, reconnect duration; raw CSV/JSON plus experiment manifest. Result tables stay `PENDING`. | Scripts and manifest committed; no result numbers reported. |

### Event contract proposed for step 1

- Channel: `chat.room.<room_id>`.
- Payload: `event_id`, `event_type` (`chat.room.created`, `chat.message.created`, `chat.announcement.published`, `chat.room.deleted`), `version`, `org_id`, `room_id`, `entity_id`, `sequence` (nullable), `occurred_at`.
- Never include message body, join token, link nonce or student personal data.

### Slow-client policy proposed for steps 3–4

Bounded channel (e.g. 64 events), non-blocking enqueue, drop or disconnect on overflow with a counter, per-write deadline (e.g. 5 s), ping/pong read deadline (e.g. 30 s). Document the chosen values in the ADR; they affect benchmark fairness.

## Decision points

- **A. Token signing — delegated to Astra.** Choose reuse of `SECRET_KEY` with a distinct `chat_subscribe` type claim or a dedicated symmetric key for gateway tokens. Record the choice, alternatives and trade-offs in ADR-0025; no need to stop for owner approval.
- **B. B0 fanout — CLOSED by owner (2026-11-21): Redis for both B0 and B1. No in-process fanout for B0.** The only comparison variable is where WebSockets terminate (FastAPI process vs Go process). Record the comparison variable, the controls held constant and the shared Redis topology in ADR-0025 and the evidence ledger; do not stop for approval.
- **C. Go gateway — CLOSED by owner (2026-11-21): the gateway must be runnable.** Do not narrow to B0-only, do not revise the title/hypothesis around a missing gateway, and do not treat the Nov 30 target window as permission to drop it. If the gateway is blocked, stop and report the concrete blocker; the owner alone may authorize a scope change. Accelerated sequencing does not relax this requirement.

## Working agreement

- **Commit style (owner requirement 2026-11-21):** commit contextually, file by file — one logical change per commit, normally one file or a tightly related set such as model + migration + its test. Never batch a whole milestone into a single commit. Commit messages must read as human-written: plain language describing the behavior that changed and why, easy for the owner to follow. **Never mention Codex, Astra, GPT, any AI agent or tool, and never add AI co-author or generated-by trailers.** Example: "Publish committed chat events to Redis" — not "Implement step 1 (Astra)". Record the commit hashes in the evidence ledger.
- One automated test and one negative test per step; run the focused suite plus the full suite before claiming a step done.
- **Schedule:** ignore internal target windows; proceed continuously from M2 to M4 as fast as verifiable work allows. The 2026-12-08 course deadline remains a real external constraint.
- Do not push, deploy, publish, merge, create reminders or edit Notion. No branch push without explicit authorization.
- Record commands, versions, commit hashes, raw outputs and failures in an `M2_IMPLEMENTATION.md` evidence ledger, mirroring `M1_IMPLEMENTATION.md`.
- Distinguish `PROPOSED`, `IMPLEMENTED`, `TESTED`, `OBSERVED` and `PENDING` in every document.
- Do not mark M1 accepted or start M3 as part of this M2 task; those are separate gates.

## Parallel documentation tracks (same commit as the code)

- `ARCHITECTURE.md`: subscribe → publish → deliver → delete sequence diagram.
- New `ADR-0025`: subscription-token design, Redis event contract and slow-client policy.
- `learning/blog-drafts/003-*.md`: concrete problem, diagram, failure log, no invented measurements.
- `docs/reports/CLOUD_REPORT_DRAFT.md` §3/§4: topology and methodology, with `PENDING` results.
- `MILESTONES.md`: M2 evidence checklist and the recorded M1 deferral.

## Explicitly not authorized

No push, deployment, production rollout, Notion changes, M1 acceptance, M3 benchmarks as part of this M2 task, AI worker work, or any claim that a latency/throughput result was measured. M3 will be a separate authorized task once M2's engineering exit criteria are met; the combined teach-back now happens after M4.
