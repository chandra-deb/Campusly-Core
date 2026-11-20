# Campusly Messaging & AI — Milestones and Gates

**Status:** M0 accepted by the user 2026-11-21 (evidence gaps recorded below). **M1 implementation verified 2026-11-21; owner acceptance and teach-back deferred by user decision until after M2.** **M2 authorized for implementation 2026-11-21** using GPT-6.2 Astra, subject to the decision points in [M2_ASTRA_BRIEF.md](M2_ASTRA_BRIEF.md).

**Course deadline:** Cloud Computing report: 2026-12-08 (PDF and printed copy). **ML report:** deadline to be confirmed.  
**Current authorized focus:** M2 — realtime proof of concept only. M1 remains unaccepted until the combined teach-back; M3 and later remain unauthorized. No deployment, publish, push or Notion action is authorized.

| Stage | Target window (2026) | Engineering exit evidence | Required living document update |
|---|---|---|---|
| M0 — Inspect and prepare | Nov 20–22 | **User-accepted 2026-11-21.** Gaps closed during the M1 review on 2026-11-21: feature branch, recorded test baseline, and the access/lifetime decision (ADR-0024 + spec v0.4; no standalone ADR-0001 file exists). The JWT/migrations/Redis/Compose inspection remains partial. | Cloud: initial motivation/scope draft present; blog 001 drafted during M1 review |
| M1 — Persistent chat | Nov 23–26 | **Authorized 2026-11-21.** Room ownership/membership, create message/history, paging and idempotency, **notice message type + pin state in the domain/API (banner/notice-history UI deferred to M5)**; authorized/unauthorized tests, persistence across restart | Cloud: persistence architecture, API data model, implementation; blog 002 |
| M2 — Realtime proof of concept | Nov 27–30 | **Authorized for implementation 2026-11-21** via GPT-6.2 Astra; open decision points in [M2 brief](M2_ASTRA_BRIEF.md). Exit evidence: real-time fanout baseline and **if ready** Go WebSocket gateway, scoped authorization, reconnect/history sync | Cloud: topology, sequence diagram, alternative evaluation design; blog 003 |
| M3 — Cloud measurements | Dec 1–3 | Reproducible benchmark scripts, configs/commit, raw runs, graphs; failures and limitations documented | Cloud: methods, observed results, analysis, limitations; blog 004 |
| M4 — Course submission | Dec 4–8 | Final student-reviewed report in official template, PDF, printed copy, source/figure check, submission | Cloud: finalized after understanding/accuracy review |
| M5 — Production UI/pilot | After Dec 8 | PWA discussion, announcements, link-based joining, president-only controls and group hard-delete, test organization and monitoring. Moderation, room archive and additional organizers require a separate scope decision. | Product blog and postmortem, retrospective |
| M6 — ML agent evaluation | After stable messaging | Read-only tools, FAQ/LLM/tool baseline, benchmark cases and results, escalation | ML: incrementally written evaluation/report |
| M7 — Controlled automation | Later | Human-approved actions, audits, scaling/research extensions | Research portfolio; decision records |

## Gate discipline

- One active milestone at a time. If delayed, record scope reduction and revised target **before** starting another stage.
- Each milestone ends with: runnable/replicable artifact, tests, security checks, Mermaid diagram if architecture changed, decision/failure log, blog draft, corresponding **course report draft update**, and study/teach-back check. Use `DEFINITION_OF_DONE.md`.
- No activity/data model assumptions: inspect real staging code, then update this file and `ARCHITECTURE.md`.
- The Cloud report does **not** depend on a fully functional multi-service product. If M2 overruns, evaluate a smaller FastAPI baseline and label all omissions.
- Do not mark dates in this plan as commitments or evidence of completion. No automation/reminder is authorized by this plan.

## First session checklist (M0) — user-accepted 2026-11-21, gaps recorded

- [x] Confirm repo branch is staging and create a dedicated feature branch (human-approved) — closed: `feature/activity-messaging-m1` exists and tracks its origin branch under the 2026-11-21 M1 authorization. Verified 2026-11-21.
- [ ] Inspect existing activity, student, registration, role, JWT, DB migration, Redis, tests and Compose configuration — **still partial:** enums, org roles/auth dependencies, registration/waitlist docs and models were inspected; JWT, migrations, Redis and Compose remain unrecorded in these docs.
- [x] Verify safe dev setup and run existing tests; record exact commands and outcomes — closed: commands and outcomes are in `M1_IMPLEMENTATION.md`; re-verified by reviewer on 2026-11-21 (6 focused, 618 full passed).
- [x] Decide participant access/room lifetime and document trade-offs — closed by pointer: approved spec v0.4 and ADR-0024 record the decisions. No standalone ADR-0001 was ever committed in this repository; the ADR index's 0001 row is a stale historical reference and is now marked as file-missing rather than back-filled with invented content.
- [x] Update diagrams based on **actual** code — Mermaid diagrams in `ARCHITECTURE.md` and `CONSTITUTION.md` were updated to match the approved model; they still need verification against every staging module.
- [x] Draft report introduction/background and blog 001; distinguish design from implementation — closed: `CLOUD_REPORT_DRAFT.md` §1–§2 exist and `learning/blog-drafts/001-inspecting-the-authorization-boundary.md` was drafted retrospectively during the M1 review, with no measured results.
- [x] Explain and answer questions about the room authorization model — covered during the spec review and design discussion; user confirms completion.

**Acceptance note:** the user explicitly accepted M0 on 2026-11-21 despite the gaps above. Feature branch, recorded test baseline, the access/lifetime decision (by ADR-0024 pointer) and blog 001 were closed during the M1 review on 2026-11-21; the standalone ADR-0001 file was never created and is not back-filled. The JWT/migrations/Redis/Compose inspection item remains partial and is recorded as a limitation, not as completed evidence.

## M1 evidence checklist — owner review deferred to after M2 by user decision

- [x] Implement durable HTTP messaging, manager capability, recovery, erasure and outbox inserts on the feature branch.
- [x] Exercise synthetic authorization, concurrency, failed sends, reconnect and API-process restart on disposable PostgreSQL. See the [evidence ledger](M1_IMPLEMENTATION.md) for commands and limits.
- [x] Update [architecture](ARCHITECTURE.md), [ADR-0024](../decisions/0024-activity-messaging-domain.md), [blog 002](../../learning/blog-drafts/002-durable-activity-messaging.md) and [Cloud report §3](../reports/CLOUD_REPORT_DRAFT.md).
- [ ] Owner reviews code, reproduces the evidence, studies the report and revises the draft.
- [ ] Owner completes teach-back and explicitly accepts or requests revisions to M1.

**Scope note (2026-11-21):** UC-06/UC-07 are verified only at the domain/API level (notice kind, attribution, pin action and history response). The user-visible latest-notice banner and notice-history UI are deferred to M5 per the milestone row, so that user-visible acceptance criterion is **not** claimed as met in M1.

**Deferral note (2026-11-21):** the user chose to finish M2 first and perform one combined M1+M2 teach-back and acceptance afterward. The two unchecked owner gates above therefore stay open; M1 is implemented and test-verified but **not accepted**. Trade-off: less review buffer before the 2026-12-08 Cloud submission, mitigated by the M2 Go fallback in [M2_ASTRA_BRIEF.md](M2_ASTRA_BRIEF.md).

## M2 authorization record (2026-11-21)

- **Decision:** M2 implementation is authorized with GPT-6.2 Astra as the executing agent; the owner will review and accept M1 and M2 together afterward.
- **Constraint:** this is a scope decision, not evidence of completion. M3 benchmarks, deployment, push, publish and Notion changes remain unauthorized.
- **Open decision points:** (A) token signing, (B) B0 fanout path, (C) Go fallback cutoff — see [M2_ASTRA_BRIEF.md](M2_ASTRA_BRIEF.md). Astra must stop at these points for an owner answer.
- **Acceptance note:** M2 will be marked accepted only after the combined teach-back and an explicit owner decision.
