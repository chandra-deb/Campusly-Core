# Archived milestones — historical snapshot only

**Do not execute the old internal windows or old stage order below.** This is a verbatim record of earlier M0–M4 evidence and approvals, not proof of current-branch implementation after owner-reported reverts. The active instructions are `../MILESTONES.md` and `../TASKS.md`.

---

# Campusly Messaging & AI — Milestones and Gates

**Status.** The owner accepted M0 on 2026-11-21. M1 and M2 have verified engineering records. M3 measurements, faults and drafts are recorded below. The combined owner review, teach-back and acceptance of M1–M4 remain pending.

**Course deadline:** Cloud Computing report: 2026-12-08 (PDF and printed copy). **ML report:** deadline to be confirmed.  
**Current authorization.** M2 and M3 engineering work is complete on the local feature branch; M4 draft preparation was authorized and is recorded below. Internal target windows are historical. No milestone is accepted and no submission is authorized.

| Stage | Target window (2026) | Engineering exit evidence | Required living document update |
|---|---|---|---|
| M0 — Inspect and prepare | Nov 20–22 | **User-accepted 2026-11-21.** Gaps closed during the M1 review on 2026-11-21: feature branch, recorded test baseline, and the access/lifetime decision (ADR-0024 + spec v0.4; no standalone ADR-0001 file exists). The JWT/migrations/Redis/Compose inspection remains partial. | Cloud: initial motivation/scope draft present; blog 001 drafted during M1 review |
| M1 — Persistent chat | Nov 23–26 | **Authorized 2026-11-21.** Room ownership/membership, create message/history, paging and idempotency, **notice message type + pin state in the domain/API (banner/notice-history UI deferred to M5)**; authorized/unauthorized tests, persistence across restart | Cloud: persistence architecture, API data model, implementation; blog 002 |
| M2 — Realtime proof of concept | Nov 27–30 | **Engineering gate verified.** [M2 evidence](M2_IMPLEMENTATION.md) covers real-time fanout baseline and a **runnable Go WebSocket gateway (mandatory; no B0-only fallback without new owner authorization)**, scoped authorization, reconnect/history sync | Cloud: topology, sequence diagram, alternative evaluation design; blog 003 |
| M3 — Cloud measurements | Dec 1–3 (internal window ignored) | [M3 evidence](M3_IMPLEMENTATION.md) includes the frozen configuration, 216 trials, five fault scenarios, graphs and limitations | Cloud: methods, observed results, analysis, limitations; blog 004 |
| M4 — Course submission | Dec 4–8 (internal window ignored; Dec 8 external deadline stands) | **Brief:** [M4_REPORT_BRIEF.md](M4_REPORT_BRIEF.md). Final student-reviewed report in official template, PDF, printed copy, source/figure check, submission. Student-owned study, revision, defense and submission are not delegated | Cloud: finalized after understanding/accuracy review |
| M5 — Production UI/pilot | After Dec 8 | PWA discussion, announcements, link-based joining, president-only controls and group hard-delete, test organization and monitoring. Moderation, room archive and additional organizers require a separate scope decision. | Product blog and postmortem, retrospective |
| M6 — ML agent evaluation | After stable messaging | Read-only tools, FAQ/LLM/tool baseline, benchmark cases and results, escalation | ML: incrementally written evaluation/report |
| M7 — Controlled automation | Later | Human-approved actions, audits, scaling/research extensions | Research portfolio; decision records |

## Gate discipline

- One active milestone at a time. If delayed, record scope reduction and revised target **before** starting another stage.
- Each milestone ends with: runnable/replicable artifact, tests, security checks, Mermaid diagram if architecture changed, decision/failure log, blog draft, corresponding **course report draft update**, and study/teach-back check. Use `DEFINITION_OF_DONE.md`. **Owner exception (2026-11-21):** for M1–M4 the study/teach-back and acceptance check is deferred to one combined session after M4; all other completion evidence still applies at each milestone.
- No activity/data model assumptions: inspect real staging code, then update this file and `ARCHITECTURE.md`.
- The owner requires both Redis-backed configurations and a runnable Go gateway. See the closed decisions in ADR-0025.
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

## M1 evidence checklist — owner review deferred to after M4 by user decision

- [x] Implement durable HTTP messaging, manager capability, recovery, erasure and outbox inserts on the feature branch.
- [x] Exercise synthetic authorization, concurrency, failed sends, reconnect and API-process restart on disposable PostgreSQL. See the [evidence ledger](M1_IMPLEMENTATION.md) for commands and limits.
- [x] Update [architecture](ARCHITECTURE.md), [ADR-0024](../decisions/0024-activity-messaging-domain.md), [blog 002](../../learning/blog-drafts/002-durable-activity-messaging.md) and [Cloud report §3](../reports/CLOUD_REPORT_DRAFT.md).
- [ ] Owner reviews code, reproduces the evidence, studies the report and revises the draft.
- [ ] Owner completes the combined M1–M4 teach-back after M4 and explicitly accepts or requests revisions to M1.

**Scope note (2026-11-21):** UC-06/UC-07 are verified only at the domain/API level (notice kind, attribution, pin action and history response). The user-visible latest-notice banner and notice-history UI are deferred to M5 per the milestone row, so that user-visible acceptance criterion is **not** claimed as met in M1.

**Deferral note (2026-11-21):** the user chose to finish all the work first and then read the report and drafts, perform one combined **M1–M4** teach-back and accept or request revisions afterward — not after M2. The two unchecked owner gates above therefore stay open; M1 is implemented and test-verified but **not accepted**. Trade-off: study, verification and defense of report claims happen after the work is complete (potentially after the 2026-12-08 Cloud submission); drafts remain drafts until the owner reviews them. The earlier B0-only fallback has been withdrawn by the owner; the gateway is mandatory, so the schedule risk is managed by early gateway work, not by dropping it (see [M2_ASTRA_BRIEF.md](M2_ASTRA_BRIEF.md)).

## Historical M2 authorization record (2026-11-21)

- **Decision:** M2 implementation is authorized with GPT-6.2 Astra as the executing agent. The owner will review and accept **M1, M2, M3 and M4 together after M4 finishes**, not after M2.
- **Decisions:** (A) token signing is delegated to the implementer, with rationale in ADR-0025 and the evidence ledger. (B) B0 fanout is closed by the owner: Redis for both B0 and B1, no in-process fanout; the only comparison variable is where WebSockets terminate (FastAPI process vs Go process). (C) the Go gateway is mandatory. No owner stop is needed for A; B and C may not change without a new owner decision.
- **Closed decision C:** the Go WebSocket gateway **must be runnable**. The B0-only fallback and the Nov 30 "if ready" wording are withdrawn. Any scope reduction needs a new explicit owner decision; a blocked gateway is surfaced as a blocker, not silently dropped.
- **Execution pace (2026-11-21):** the owner instructed to ignore the internal timeline and run M2 → M3 → M4 continuously with AI agents as fast as verifiable work allows; only engineering exit criteria gate progression. The 2026-12-08 course deadline remains a real external constraint. The combined reading/teach-back was moved to after all work finishes, so it is not a gate before M3 or M4.
- **Commit style (owner requirement 2026-11-21):** contextual, file-by-file commits — one logical change per commit (one file or a tightly related set), never one batch commit for a whole milestone. Commit messages must read as human-written: plain language describing the behavior that changed and why, easy for the owner to follow; never mention Codex, Astra, GPT, any AI agent or tool, and never add AI co-author or generated-by trailers. Commit hashes go into each evidence ledger.
- **Delegation chain:** [M2 brief](M2_ASTRA_BRIEF.md) → [M3 brief](M3_BENCHMARK_BRIEF.md) → [M4 brief](M4_REPORT_BRIEF.md). Each brief is scoped to its own milestone and exits on that stage's engineering evidence; progression is continuous but no stage's acceptance is implied.
- **Recorded deviation:** the per-milestone study/teach-back in `LEARNING_WORKFLOW.md` and `DEFINITION_OF_DONE.md` is replaced for M1–M4 by one combined session after all work is finished, when the owner reads the report and drafts to understand them. Risk: defense and verification of submitted claims may happen after the 2026-12-08 submission. This is an explicit owner decision; drafts are not promoted to final and no milestone is marked accepted before that session.
- **Constraint:** this is a scope decision, not evidence of completion. M3 benchmarks, deployment, push, publish and Notion changes remain unauthorized at this moment.
- **Acceptance note:** M1–M4 will be marked accepted only after the combined post-M4 teach-back and an explicit owner decision. Until then, record work as implemented/test-verified with acceptance pending.

## Current owner authorization and M2 exit evidence, 2026-11-21

This task authorizes M2 and then M3 after M2 evidence is committed. It ends at M3. M4 requires its own authorization.

- [x] TESTED dispatcher retry, redelivery suppression and deletion after erasure.
- [x] TESTED scoped tickets, active account and current room membership.
- [x] TESTED B0 and B1 with two live clients, offline history recovery, deletion and stale-ticket denial.
- [x] TESTED isolated launchers, Go build and real Redis delivery.
- [x] TESTED timestamp recorder, raw outputs and overwrite protection.
- [x] VERIFIED focused 11 passed, full 623 passed and one skipped. [Commands and per-step commits](M2_IMPLEMENTATION.md)
- [ ] PENDING combined owner review and acceptance.

## M3 engineering evidence, 2026-11-21

- [x] VERIFIED the committed M2 gate and runnable B0/B1 prerequisites before collection.
- [x] OBSERVED 36 crossed conditions per topology, three repetitions of each, with the same generator and identical seeds across 108 pairs. The manifest was frozen first.
- [x] TESTED gateway-process restart, Redis restart, disconnect and history recovery, duplicate sends and a stalled reader in disposable labs. Earlier failed or contaminated attempts remain alongside the final observations.
- [x] VERIFIED all 216 raw summaries against their write and receipt CSVs. The audit regenerated the three derived CSV tables and both graphs byte-for-byte in a separate directory.
- [x] UPDATED Cloud report §§4–8, blog 004 and the evidence ledger with failure observations, scope and limitations. [Commands, revisions and results](M3_IMPLEMENTATION.md)
- [ ] PENDING combined owner review and acceptance.

Final M3 checks: `.venv/bin/pytest -q tests/test_activity_chat` passed 14 tests. `.venv/bin/pytest -q` passed 626 with one existing opt-in skip. The Go race-enabled unit test passed and vet returned zero. The M3 engineering gate is verified. Owner acceptance remains pending.

## M4 report preparation, 2026-11-21

**Scope:** draft assembly and print preparation only. See the [M4 brief](M4_REPORT_BRIEF.md) and the [M4 evidence ledger](M4_REPORT_EVIDENCE.md). No push, submission, physical printing or Notion edit; no milestone accepted.

- [x] PREPARED the full living draft from measured M1–M3 evidence: the abstract placeholder was replaced with observed results, measured limitations were kept, and no unrun result was added (`837568d`).
- [x] VERIFIED traceability of each reported number to a Git revision, script, raw data file, configuration and figure; ARCHITECTURE.md diagrams match the implemented topology and blogs 002/003/004 cite the same evidence. No mismatch was found, so no diagram or blog was changed (`7b0d2ba`, `60fb161`).
- [x] PREPARED the references section with real titles, organizations, checked URLs and access date 2026-11-21 (`0f2e533`).
- [x] PREPARED figure sources and raw-data paths beside the report: two audited PNGs plus four committed Mermaid sources and their renders (`3297c77`, `3fd79ad`).
- [x] PREPARED the reproducibility manifest with commit hashes, OS/hardware, versions, commands, scripts, seeds, topology, raw outputs and confounders (`7b0d2ba`).
- [x] PREPARED A4 print-ready HTML and PDF in `docs/reports/build/`, stored but not submitted or printed (`92cba12`, `9e8206a`).
- [x] RECORDED the commit ledger and read-only verification results (`60fb161`).
- [ ] PENDING — official template not obtained; Markdown remains the source of truth.
- [ ] PENDING — page-count rule unverified; no course instruction or rubric file is in the repository.
- [ ] PENDING — student reads and revises the report and drafts, verifies sources and figures, and completes the combined M1–M4 teach-back.
- [ ] PENDING — explicit owner acceptance of M1–M4 after the teach-back.
- [ ] PENDING — owner checks the official template, PDF and printed copy and submits to the course.

The 12-page A4 output is an observed property of this build, not a confirmed course requirement. All study, teach-back and acceptance boxes stay unchecked by owner decision; drafts are not promoted to final.
