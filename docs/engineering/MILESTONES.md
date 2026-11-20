# Campusly Messaging & AI — Milestones and Gates

**Status:** M0 accepted by the user 2026-11-21 (evidence gaps recorded below). **M1 authorized by the user 2026-11-21**, with ADR-0024 accepted; implementation may begin.  
**Course deadline:** Cloud Computing report: 2026-12-08 (PDF and printed copy). **ML report:** deadline to be confirmed.  
**Current authorized focus:** M1 — persistent chat domain only. M2 (Go gateway) and later milestones remain unauthorized. No deployment, publish or push is authorized by this milestone acceptance.

| Stage | Target window (2026) | Engineering exit evidence | Required living document update |
|---|---|---|---|
| M0 — Inspect and prepare | Nov 20–22 | **User-accepted 2026-11-21.** Partial evidence only: models/auth inspection and aligned diagrams present; feature branch, recorded test baseline and ADR-0001 not found in repo (see checklist) | Cloud: initial motivation/scope draft present; blog 001 not found |
| M1 — Persistent chat | Nov 23–26 | **Authorized 2026-11-21.** Room ownership/membership, create message/history, paging and idempotency, **notice message type + pin state in the domain/API (banner/notice-history UI deferred to M5)**; authorized/unauthorized tests, persistence across restart | Cloud: persistence architecture, API data model, implementation; blog 002 |
| M2 — Realtime proof of concept | Nov 27–30 | Real-time fanout baseline and **if ready** Go WebSocket gateway, scoped authorization, reconnect/history sync | Cloud: topology, sequence diagram, alternative evaluation design; blog 003 |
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

- [ ] Confirm repo branch is staging and create a dedicated feature branch (human-approved) — **gap:** still on `staging`; no feature branch found.
- [ ] Inspect existing activity, student, registration, role, JWT, DB migration, Redis, tests and Compose configuration — **partial:** enums, org roles/auth dependencies, registration/waitlist docs and models inspected during review; JWT, migrations, Redis and Compose not yet recorded.
- [ ] Verify safe dev setup and run existing tests; record exact commands and outcomes — **gap:** no recorded commands/outcomes found in the repo docs.
- [ ] Decide participant access/room lifetime and document trade-offs in ADR-0001 — **partial:** decisions recorded in the approved business spec v0.4; ADR-0001 not found.
- [x] Update diagrams based on **actual** code — Mermaid diagrams in `ARCHITECTURE.md` and `CONSTITUTION.md` were updated to match the approved model; they still need verification against every staging module.
- [ ] Draft report introduction/background and blog 001; distinguish design from implementation — **partial:** `CLOUD_REPORT_DRAFT.md` §1–§2 exist as initial drafts; blog 001 not found.
- [x] Explain and answer questions about the room authorization model — covered during the spec review and design discussion; user confirms completion.

**Acceptance note:** the user explicitly accepted M0 on 2026-11-21 despite the gaps above. If any missing artifact exists outside this repository, link it here and these entries can be updated. The gaps should be closed at the start of M1 (ADR-0001, feature branch, recorded test baseline, blog 001), not reported as measured or completed evidence.

## M1 evidence checklist — awaiting owner review

- [x] Implement durable HTTP messaging, manager capability, recovery, erasure and outbox inserts on the feature branch.
- [x] Exercise synthetic authorization, concurrency, failed sends, reconnect and API-process restart on disposable PostgreSQL. See the [evidence ledger](M1_IMPLEMENTATION.md) for commands and limits.
- [x] Update [architecture](ARCHITECTURE.md), [ADR-0024](../decisions/0024-activity-messaging-domain.md), [blog 002](../../learning/blog-drafts/002-durable-activity-messaging.md) and [Cloud report §3](../reports/CLOUD_REPORT_DRAFT.md).
- [ ] Owner reviews code, reproduces the evidence, studies the report and revises the draft.
- [ ] Owner completes teach-back and explicitly accepts or requests revisions to M1.
