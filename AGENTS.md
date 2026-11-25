# Campusly — Agent Instructions

**Purpose:** Execute one clearly scoped engineering task at a time against the **actual checked-out repository**. Read the referenced files; do not mistake this handoff pack for a verified repository state.

## Mandatory reading order

1. `docs/engineering/CONSTITUTION.md` — binding product, security, scope and owner gates.
2. `docs/engineering/MILESTONES.md` — phase gates and current status; then `docs/engineering/TASKS.md` — atomic task handoffs.
3. Read the messaging plan for the accepted baseline and the Cloud plan for gated research requirements. Detailed AI tasks belong in [campusly-ai-agent](https://github.com/chandra-deb/campusly-ai-agent).
4. `docs/engineering/ARCHITECTURE.md` — existing and **explicitly proposed** boundaries.
5. `docs/engineering/DEFINITION_OF_DONE.md` and `docs/engineering/LEARNING_WORKFLOW.md`.
6. The nearest actual source code, tests, migrations, environment configuration, business spec v0.4 and ADRs 0024/0025. Current checked-out code has priority over historical claims about implementation.

## First action in a new repository session

- Run read-only `git status`, inspect branch/recent history/reverts, inventory relevant code and tests. Check before creating any new file or editing an existing artifact. Some earlier work, especially M4 output, was reportedly reverted. **Never silently restore it.**
- Establish the active task and predecessor gate from `TASKS.md`. If the task's prerequisites are missing, record the blocker and carry out only prerequisite inspection/fixes within approved scope.
- Use a **local-only development environment**. No remote pilot, external tester, tunnel, staging/production deployment, push, merge, cloud-credit spending, Notion write, publication, scheduled routine or submission without explicit task-specific owner permission.

## Work discipline

- L5/L50 is OWNER_ACCEPTED (2026-11-23). AI01 was reviewed; A1–C5 have documented deterministic local verification across AI/Core/H5. Real-model acceptance remains open. The next AI work is R1–R4 in the [AI roadmap](https://github.com/chandra-deb/campusly-ai-agent/blob/main/docs/engineering/MILESTONES.md): real provider, all existing business capabilities, conversation/memory and integrated owner acceptance. D1 follows only after R4 acceptance. Cloud infrastructure research still requires AI17 and separate authorization; the Cloud report deadline is independent. FastAPI and Go must each scale independently behind suitable load balancers and operate together across instances. Fixed-replica Kubernetes evaluation is mandatory. Autoscaling is optional. Shared PostgreSQL and Redis are the starting point. Introduce replication, sharding or extra services only for demonstrated needs.
- During local product work, update code, focused tests, ADRs, current diagrams, concise decision/debugging logs and task evidence. Do **not** perform formal performance measurement or Cloud/ML report drafting during this phase.
- FastAPI controls domain authorization and durable writes; PostgreSQL keeps messages and the transactional outbox; Redis Pub/Sub is **ephemeral**; the independently runnable Go WebSocket gateway handles authorized connections. Never put private content or private metadata on a public event channel; never place AI inference on the message critical path.
- Preserve group lifecycle, link-join membership and private inquiry isolation. Shared AI has a distinct identity. Internal groups need approved business rules.
- Work in small reviewable commits; record changed files and evidence. Do not represent historical test runs as runs against the current branch.

## Mandatory AI phase gate (2026-11-26)

For each AI phase, first pass focused deterministic checks, then exercise the real LLM and native tool orchestration against the owner's existing local Campusly development database (dummy data only). Cover all introduced capabilities, including reads, drafts, confirmed writes, context and memory as applicable; keep fake mode for repeatable regression. Verify canonical Core results, permission denial, exact human confirmations, safe retry and isolation. Record deterministic and real-model results separately; owner accept/fix before the next phase. No production data, secrets in logs, unapproved spending or deployment.

Read the AI repository's active milestones and tasks for R1–R4 before implementing further AI work.

## Mandatory focused-test rule

1. From the diff and call graph, select **only tests covering changed behavior and directly related regression/security surfaces**; add or update those tests as necessary.
2. Run the narrowest tests first. Expand narrowly for demonstrated dependencies or failures. For cross-service changes, run relevant integration/negative authorization tests—not unrelated application suites.
3. **Never invoke the full repository test suite without the owner's explicit approval**, including as a pre-commit, post-task, or milestone default. If full-suite coverage appears necessary, explain why and request authorization.
4. Record commands, scope rationale, outcomes, environment and untested areas. A passed targeted suite is not a passed full regression sweep.

## Expected handoff for each task

Report: task ID; inspected code and current commit; change and why; files touched; focused tests and negative cases with exact commands/results; migrations/rollback and privacy implications; ADR/diagram/log updates; remaining risks; recommended **next task ID**. Use `PROPOSED`, `IMPLEMENTED`, `TESTED`, `OBSERVED`, `PENDING` honestly. A task may be engineering-verified without being owner-approved or learned.

See `docs/engineering/DEFINITION_OF_DONE.md`. Do not silently mark owner gates complete.

## Documentation & Git Commit Style — Mandatory

Write documentation, ADRs, READMEs, engineering notes and commit messages in a natural, concise student-developer voice. Explain decisions, alternatives and trade-offs in plain language. Avoid marketing, boilerplate and repetitive summaries. Make one logical change per commit and describe what changed, for example `Document agent authorization boundaries`. Never invent personal experience, tests, findings or progress. Follow applicable disclosure requirements and omit unnecessary attribution. Keep a history the owner can maintain and explain.

## Engineering-First Research Philosophy — Mandatory

Start with a real problem. Design and implement a solution, verify and measure it, then document findings. Keep decisions, reproducible checks, failures and limitations as engineering evidence. Define hypotheses before formal experiments. Add complexity only for product needs or approved engineering objectives. Pursue a paper when findings justify it. Reports synthesize the evidence. Mandatory scaling, security and academic deliverables still apply.

## Tool activity transport (2026-11-26)

R1–R4 require authenticated SSE lifecycle events for actual personal-assistant tool calls, with safe labels, running/completed/failed status and measured duration; the final answer remains a complete message, never streamed model tokens. Follow the [AI architecture](https://github.com/chandra-deb/campusly-ai-agent/blob/main/docs/engineering/ARCHITECTURE.md) and [task queue](https://github.com/chandra-deb/campusly-ai-agent/blob/main/docs/engineering/TASKS.md). Preserve authorization, turn isolation, deadlines, cancellation and explicit write confirmation. R1 establishes the event path; R2–R3 instrument actual calls; R4 verifies live UI and expandable scoped per-turn history. No raw model reasoning or unrestricted tool payloads in the UI.
