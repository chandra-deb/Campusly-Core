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

- L5/L50 is OWNER_ACCEPTED. The owner reviewed local messaging through L4, including real sender names and persistent My Discussions, on 2026-11-23. AI design comes next. Each implementation milestone needs explicit approval. Cloud work requires owner acceptance of the local AI slice and separate Cloud authorization. FastAPI and Go must each scale independently behind suitable load balancers and operate together across instances. Fixed-replica Kubernetes evaluation is mandatory. Autoscaling is optional. Shared PostgreSQL and Redis are the starting point. Introduce replication, sharding or extra services only for demonstrated needs.
- During local product work, update code, focused tests, ADRs, current diagrams, concise decision/debugging logs and task evidence. Do **not** perform formal performance measurement or Cloud/ML report drafting during this phase.
- FastAPI controls domain authorization and durable writes; PostgreSQL keeps messages and the transactional outbox; Redis Pub/Sub is **ephemeral**; the independently runnable Go WebSocket gateway handles authorized connections. Never put private content or private metadata on a public event channel; never place AI inference on the message critical path.
- Preserve group lifecycle, link-join membership and private inquiry isolation. Shared AI has a distinct identity. Internal groups need approved business rules.
- Work in small reviewable commits; record changed files and evidence. Do not represent historical test runs as runs against the current branch.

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
