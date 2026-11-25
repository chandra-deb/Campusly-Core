# Campusly Messaging & Cloud Research — Active Milestones

Active roadmap. Earlier milestone evidence remains in [the prior snapshot](history/MILESTONES_PRIOR_SNAPSHOT.md).

## Execution policy

- L5/L50 is OWNER_ACCEPTED (2026-11-23). AI01 was reviewed; A1–C5 have documented deterministic local verification across AI/Core/H5. Real-model acceptance remains open. The next AI work is R1–R4 in the [AI roadmap](https://github.com/chandra-deb/campusly-ai-agent/blob/main/docs/engineering/MILESTONES.md): real provider, all existing business capabilities, conversation/memory and integrated owner acceptance. D1 follows only after R4 acceptance. Cloud infrastructure research still requires AI17 and separate authorization; the Cloud report deadline is independent.
- **No internal target windows.** Move to the next task when engineering dependencies and relevant tests pass, not when a calendar interval elapses.
- **One active task at a time**; follow task IDs and predecessor links in `TASKS.md`. A task may be `ENGINEERING_VERIFIED` before owner review. Do not interpret that as `LOCAL_OWNER_ACCEPTED`.
- **Focused tests only.** Select relevant tests based on changed code and dependencies. Whole-repository test suite only with explicit owner approval. Record what was not run.
- Owner's comprehensive study/teach-back is deferred. Owner manually validates the integrated local feature before research; owner verifies academic claims before any submission.

## Present-state warning

Earlier historical ledgers document M0 accepted; M1 durable chat and M2 FastAPI/Go delivery tested; M3 216 trials; and M4 report/PDF preparation **on an earlier feature branch**. The owner reports reverts. L00 found the public messaging sources and historical report artifacts at 683e2b4. Current local messaging verification is recorded below. Historical research reproducibility remains unaudited. The prior M4 preparation is **not** a current completed deliverable. Historical test outcomes are not new-run results.

## Milestone gates

| Gate | Depends on | Small tasks | Exit condition | Owner approval? |
| --- | --- | --- | --- | --- |
| **L0 — Reconcile current repository** | None | L00, L01 | Current code/reverts/tests and approved spec differences inventoried; no reverted work silently restored | Only if scope must change |
| **L1 — Finalize contracts + local stack** | L0 | L10, L11 | Private-inquiry spec/ADR and local integration path documented; existing behavior preserved | Owner approval for novel/contested business rules |
| **L2 — Private messaging backend** | L1 | L20, L21, L22, L23 | Role scope, private send/reply, scoped history and safe migration have focused positive/negative tests | No extra gate unless material risk |
| **L3 — Authorized realtime** | L2 | L30, L31, L32 | Redis/Go fanout and reconnect preserve private audiences, revocation and deletion | No extra gate unless material risk |
| **L4 — Local PWA end-to-end** | L3 | L40, L41, L42 | Join/discussion, composer/replies, notices, errors and local multi-account flows work | Engineering verification only |
| **L5 — Owner local acceptance** | L4 | L50 | OWNER_ACCEPTED on 2026-11-23, including sender names and persistent My Discussions | Owner confirmed |
| **A — AI design** | L5 | AI01 in [campusly-ai-agent](https://github.com/chandra-deb/campusly-ai-agent) | Approve contracts, architecture and first implementation scope | YES |
| **B — Local AI slice** | A | A–C, R1–R4, D in AI repo | Deterministic A–C evidence recorded; real-model R4 owner acceptance before D1; repeat real-model phase gate for D | Each milestone |
| **B4 — AI acceptance** | B | AI17 | Owner exercises the integrated slice and accepts it | YES |
| **C0 — Cloud research re-audit** | B4 + separate Cloud authorization | C00, C01 | Audit B0/B1 evidence and scale constraints | YES |
| **C1 — Multi-replica engineering and experiments** | C0 | C09, C10, C13–C15, C11, C12 | Gateway and API each pass independent replica checks. Combined deployment passes isolation, concurrent write and recovery checks before measurement | Resource use separately approved |
| **C2 — Kubernetes studies** | C1 | C20, C21, C22 (conditional) | Fixed-replica experiment, fault/recovery results, optional HPA evidence | Cloud spend/deployment as separately approved |
| **C3 — Cloud report package** | C12 and C21 | C30, C31 | Audited report and reproducibility package | Submission separately approved |
| **Extensions and ML** | Separate scope approval | AI spec §§14–16 | Internal groups, memory and ML evaluations each need a defined boundary | YES |

## AI validation policy (2026-11-26)

For each AI phase, first pass focused deterministic checks, then exercise the real LLM and native tool orchestration against the owner's existing local Campusly development database (dummy data only). Cover all introduced capabilities, including reads, drafts, confirmed writes, context and memory as applicable; keep fake mode for repeatable regression. Verify canonical Core results, permission denial, exact human confirmations, safe retry and isolation. Record deterministic and real-model results separately; owner accept/fix before the next phase. No production data, secrets in logs, unapproved spending or deployment.

## State vocabulary

Task states: `NOT_STARTED`, `BLOCKED`, `IN_PROGRESS`, `ENGINEERING_VERIFIED`. Independent owner states: `LOCAL_OWNER_ACCEPTED`, `RESEARCH_AUTHORIZED`, `OWNER_REPORT_REVIEWED`, `LEARNED`, `SUBMITTED`. Never infer one from another.

## Current task pointer

L5/L50 is OWNER_ACCEPTED (2026-11-23). AI01 was reviewed; A1–C5 have documented deterministic local verification across AI/Core/H5. Real-model acceptance remains open. The next AI work is R1–R4 in the [AI roadmap](https://github.com/chandra-deb/campusly-ai-agent/blob/main/docs/engineering/MILESTONES.md): real provider, all existing business capabilities, conversation/memory and integrated owner acceptance. D1 follows only after R4 acceptance. Cloud infrastructure research still requires AI17 and separate authorization; the Cloud report deadline is independent. Current task: R1–R4 real personal assistant validation. D and Cloud gates remain pending. [Earlier focused evidence](LOCAL_MESSAGING_EVIDENCE.md).

### Task and evidence rule

Each task has a distinct change set and acceptance evidence in `TASKS.md`. The coding agent updates only the executed task state and proof after a verified run; it does not mark a gate complete from an old log or start C00 before AI17 owner acceptance and separate Cloud authorization.
