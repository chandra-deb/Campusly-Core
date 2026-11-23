# Campusly Messaging & Cloud Research — Active Milestones

**Status of this file:** proposed **replacement for active planning**, not a verification of the current Git checkout. The historical milestone record has been preserved separately in `history/MILESTONES_PRIOR_SNAPSHOT.md`. Use `TASKS.md` for small executable work items and the exact handoff conditions.

## Execution policy

- **Local feature first.** No deployment, external testers, Kubernetes, formal benchmarking, Docker credit usage or Cloud report assembly before end-to-end local approval **and separate Cloud research authorization**.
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
| **L5 — Owner local acceptance** | L4 | L50 | Owner personally validates local feature; defects resolved or recorded | **YES — mandatory** |
| **C0 — Cloud research re-audit** | L5 + separate research authorization | C00, C01 | Current B0/B1 reproducibility and system bottlenecks examined | **YES — separate research authorization** |
| **C1 — Multi-replica experiments** | C0 | C10, C11, C12 | Correctly routed B2 deployments; fair load/fault experiments and raw data | Resource use as separately approved |
| **C2 — Kubernetes studies** | C1 | C20, C21, C22 (conditional) | Fixed-replica experiment, fault/recovery results, optional HPA evidence | Cloud spend/deployment as separately approved |
| **C3 — Cloud report package** | C1/C2 as measured; omitted conditions labeled | C30, C31 | Evidence-backed report draft, reproducibility packet and owner review checklist | Submission requires separate owner approval |
| **FUTURE — AI/ML & organization chats** | Explicit new product decision | Not assigned | Only least-privilege seams are permitted during local messaging | **YES — future brainstorm** |

## State vocabulary

Task states: `NOT_STARTED`, `BLOCKED`, `IN_PROGRESS`, `ENGINEERING_VERIFIED`. Independent owner states: `LOCAL_OWNER_ACCEPTED`, `RESEARCH_AUTHORIZED`, `OWNER_REPORT_REVIEWED`, `LEARNED`, `SUBMITTED`. Never infer one from another.

## Current task pointer

**L40 — integrate the local PWA join and public timeline.** L00 through L32 are ENGINEERING_VERIFIED on the local feature branch. The local smoke checks used disposable data. Owner acceptance remains PENDING at L50. [Task evidence and exact commands](LOCAL_MESSAGING_EVIDENCE.md).

### Task and evidence rule

Each task has a distinct change set and acceptance evidence in `TASKS.md`. The coding agent updates only the executed task state and proof after a verified run; it does not mark a gate complete from an old log or proceed through the L5→C0 boundary without the user's separate instruction.
