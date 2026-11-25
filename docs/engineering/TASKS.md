# Campusly — Atomic Agent Work Queue

L5/L50 is OWNER_ACCEPTED (2026-11-23). AI01 was reviewed; A1–C5 have documented deterministic local verification across AI/Core/H5. Real-model acceptance remains open. The next AI work is R1–R4 in the [AI roadmap](https://github.com/chandra-deb/campusly-ai-agent/blob/main/docs/engineering/MILESTONES.md): real provider, all existing business capabilities, conversation/memory and integrated owner acceptance. D1 follows only after R4 acceptance. Cloud infrastructure research still requires AI17 and separate authorization; the Cloud report deadline is independent. Detailed AI task cards and design decisions live in [campusly-ai-agent](https://github.com/chandra-deb/campusly-ai-agent). Core integration follows the approved versioned contract for each AI task.

## Current AI integration gate (2026-11-26)

For each AI phase, first pass focused deterministic checks, then exercise the real LLM and native tool orchestration against the owner's existing local Campusly development database (dummy data only). Cover all introduced capabilities, including reads, drafts, confirmed writes, context and memory as applicable; keep fake mode for repeatable regression. Verify canonical Core results, permission denial, exact human confirmations, safe retry and isolation. Record deterministic and real-model results separately; owner accept/fix before the next phase. No production data, secrets in logs, unapproved spending or deployment.

Core integration tasks follow [R1–R4](https://github.com/chandra-deb/campusly-ai-agent/blob/main/docs/engineering/TASKS.md). Do not start D1 before R4 owner acceptance. No new business features are required for R; adapt existing authorized operations and preserve receipts.

## Universal task card

Every agent task must report: **ID, status, dependencies, current commit/branch, inspected code, smallest change, affected tests + negative case, actual command/results, ADR/diagram/log if relevant, known untested areas, and next ready ID**. Use one logical change per commit. Do not push, deploy or spend credits. Never run the full test suite without explicit owner permission.

### Local product work — permission to work locally, not permission to deploy

| ID | Depends | Small deliverable | Targeted verification / handoff |
| --- | --- | --- | --- |
| **L00** | — | Read-only `git status`/history/revert audit; inventory current FastAPI chat, migrations, gateway, PWA, tests, docs and report artifacts | No tests required for inventory; record existing actual state vs historical ledgers and safety concerns |
| **L01** | L00 | Diff v0.4 spec and ADRs 0024/0025 against agreed public/private/organizer requirements; identify genuine unresolved behavior | Spec diff + permission matrix; no code test; flag decisions needing owner approval |
| **L10** | L01 | Create versioned private-inquiry spec amendment and ADR for audience inheritance, organizer assignments, history and revocation; preserve public join/lifecycle | Contract review and updated test-case inventory; no inferred approval for new business rules |
| **L11** | L00 | Verify existing local launch path for FastAPI, Postgres, Redis, Go and PWA; add only minimal missing local integration script/config if needed | Targeted local startup/health checks, disposable DB; no cloud or new external setup |
| **L20** | L10,L11 | Implement centralized private-inquiry responder capability/assignment using real activity model | Narrow authorization tests: president, selected responder, member, unrelated president, revoked responder; ensure manager-only notice/delete unaffected |
| **L21** | L20 | Implement minimal visibility/owner/parent migration and model contract; preserve existing messages | New migration upgrade/downgrade + legacy row and foreign-key tests on disposable DB only |
| **L22** | L21 | Implement student-initiated `/private`/mode semantics at API level, immutable private reply inheritance, idempotency and correct cross-room denial | Changed send/reply tests, forged parent/body, repeated UUID, unauthorized private reply and public/private escalation cases |
| **L23** | L22 | Implement server-side private history/search/page/cursor checks; avoid leaking skipped private metadata | Scoped history pagination, old cursor, direct-ID guessing, nonmember, deletion, cross-room and revocation tests |
| **L30** | L23 | Extend transactional outbox event routing for scoped private audience; no public-channel metadata | Focused dispatcher/Redis tests asserting zero unauthorized public-channel private records; retries/dedupe |
| **L31** | L30 | Extend Go/FastAPI websocket admission and audience delivery without leaking tokens or bypassing FastAPI | Relevant Go package tests and gateway/FastAPI integration cases; unrelated repo tests excluded |
| **L32** | L31 | Verify reconnect/history sync, stale tickets, role revocation, deletion and slow client with private+public traffic | Targeted two-/three-user realtime tests and negative privacy tests, local only |
| **L40** | L32,L11 | Integrate PWA activity link redemption, room navigation and chronological public history | Targeted UI/component and relevant API smoke tests; synthetic accounts |
| **L41** | L40 | Add composer private toggle + `/private`, reply inheritance, lock/audience badges and optional organizer filter | Relevant component tests: cannot accidentally publish private reply, visibility clarity and mobile behavior |
| **L42** | L41 | Integrate notices/pins, error/loading, read/reconnect, room deletion, local multi-account E2E | Local focused integrated workflow and negative tests; no remote testers; document manual checklist |
| **L50** | L42 | Owner manually exercises complete local feature; agent fixes issues as smaller follow-up tickets | **OWNER DECISION** only: accept or return defects. Do not begin Cloud phase automatically |

### Cloud research — all tasks PENDING after AI17 and separate authorization

| ID | Depends | Small deliverable | Targeted verification / research evidence |
| --- | --- | --- | --- |
| **C00** | AI17 owner acceptance + separate Cloud authorization | Audit B0/B1 source, historical raw trials and reverts | Classify reproducible, stale and missing evidence before measurement |
| **C01** | C00 | Review scale-out constraints in FastAPI worker auth, Postgres pools/locks, Redis, dispatcher, routing, Go gateway and generator | Review ADR with justified architecture changes and directly related correctness tests |
| **C09** | C01 | Extract campusly-realtime-gateway with a versioned admission/event contract | Build separately and verify ticket, reconnect and privacy compatibility with core |
| **C10** | C09 | Run independently load-balanced Go replicas | Spread a room across replicas, revoke access, kill a replica and recover missed history without private leakage |
| **C13** | C01 | Run independent FastAPI instances behind an HTTP load balancer | Alternate calls across instances without affinity, check existing business routes, auth, shared configuration, pool budgets, readiness and graceful drain |
| **C14** | C13 | Verify shared PostgreSQL, Redis and worker correctness | Concurrent writes, idempotency, sequence ordering, cache coherence, scheduled job ownership and outbox worker crash/retry |
| **C15** | C10,C14 | Combine multiple API and gateway replicas | Split requests and sockets across instances. Verify one durable effect, role revocation, private isolation and recovery when either tier restarts |
| **C11** | C15 | Freeze comparable baseline/scale experiment manifests including private traffic, fair CPU/RAM budgets and failure definitions | Config lint/review, generator sanity run, controls and independent load-generator capacity check |
| **C12** | C11 | Execute approved controlled B0/B1, gateway-only, API-only and combined experiments with repetitions, raw receipts, CPU/RSS, tail latency and faults | Raw-data audit, negative result retention, confounders and figures; no unsupported causal claim |
| **C20** | C12 | Build an isolated fixed-replica Kubernetes test deployment with both application tiers; keep persistent DB scope controlled | Relevant manifest, readiness, auth/privacy, rollout and pod-failure tests; not a production rollout |
| **C21** | C20 | Run matched Compose-vs-Kubernetes workloads and recovery study under documented host/resource boundaries | Manifest+raw data and controlled comparison; node failure not claimed from single-host pod failures |
| **C22** | C21; conditional | Evaluate fixed replicas vs HPA on a justified metric, or mark `NOT MEASURED` with reason | Autoscaling response/load/cost results; no fake improved-capacity claim |
| **C30** | C12 + C21 | Assemble Cloud research draft from audited measured results; methods, graphs, failures, sources | Each claim links to commit, manifest, raw rows and figure; academic template rules checked |
| **C31** | C30 | Validate reproducibility and produce owner-reviewable final report package | Recompute figures, verify references/template, label owner review/submission PENDING |

### Deferred capabilities — not authorized tasks

- Organization general/executive/committee groups and general DMs: design awareness only; no database migration/UI now.
- AI product implementation needs reviewed design and explicit milestone approval. Extensions, scheduled memory and formal ML evaluation need separate scope.

## Suggested task handoff format

```text
TASK_ID:
STATUS: NOT_STARTED | BLOCKED | IN_PROGRESS | ENGINEERING_VERIFIED
CURRENT_COMMIT / BRANCH:
PREDECESSOR_EVIDENCE:
INSPECTED_CODE / DIFF:
CHANGE:
FOCUSED_TESTS / NEGATIVE_CASES / RESULTS:
UNTESTED_AREAS:
SECURITY / MIGRATION / ROLLBACK:
DOCS / ADR / LOG / COMMIT:
OPEN_RISKS:
NEXT_READY_TASK:
OWNER_APPROVAL_NEEDED: Yes/No (why)
```

**Agent efficiency:** No repeated comprehensive onboarding when a prior verified task handoff exists, but inspect the actual diff and relevant module before each change. Mark tasks complete only with reproducible evidence. Avoid speculative refactors and unnecessary setup.
