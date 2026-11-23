# Campusly — Agent Instructions

**Purpose:** Execute one clearly scoped engineering task at a time against the **actual checked-out repository**. Read the referenced files; do not mistake this handoff pack for a verified repository state.

## Mandatory reading order

1. `docs/engineering/CONSTITUTION.md` — binding product, security, scope and owner gates.
2. `docs/engineering/MILESTONES.md` — phase gates and current status; then `docs/engineering/TASKS.md` — atomic task handoffs.
3. `docs/plans/CAMPUSLY_MESSAGING_PLAN.md` for local product work; `docs/plans/CLOUD_COMPUTING_RESEARCH_PLAN.md` **only after owner approval of the Cloud phase**.
4. `docs/engineering/ARCHITECTURE.md` — existing and **explicitly proposed** boundaries.
5. `docs/engineering/DEFINITION_OF_DONE.md` and `docs/engineering/LEARNING_WORKFLOW.md`.
6. The nearest actual source code, tests, migrations, environment configuration, business spec v0.4 and ADRs 0024/0025. Current checked-out code has priority over historical claims about implementation.

## First action in a new repository session

- Run read-only `git status`, inspect branch/recent history/reverts, inventory relevant code and tests. Check before creating any new file or editing an existing artifact. Some earlier work, especially M4 output, was reportedly reverted. **Never silently restore it.**
- Establish the active task and predecessor gate from `TASKS.md`. If the task's prerequisites are missing, record the blocker and carry out only prerequisite inspection/fixes within approved scope.
- Use a **local-only development environment**. No remote pilot, external tester, tunnel, staging/production deployment, push, merge, cloud-credit spending, Notion write, publication, scheduled routine or submission without explicit task-specific owner permission.

## Work discipline

- Deliver Campusly **end-to-end activity messaging locally first**, then obtain the owner's manual functional approval. Only *after* an explicit separate Cloud research authorization may agents conduct formal benchmarks, build multi-replica/Kubernetes setups, use Docker cloud credits or assemble the Cloud report.
- During local product work, update code, focused tests, ADRs, current diagrams, concise decision/debugging logs and task evidence. Do **not** perform formal performance measurement or Cloud/ML report drafting during this phase.
- FastAPI controls domain authorization and durable writes; PostgreSQL keeps messages and the transactional outbox; Redis Pub/Sub is **ephemeral**; the independently runnable Go WebSocket gateway handles authorized connections. Never put private content or private metadata on a public event channel; never place AI inference on the message critical path.
- Existing group lifecycle and link-join membership remain unchanged. Private organizer inquiries add a distinct visibility and responder-authorization boundary; organization-wide groups and actual AI assistant work are deferred. A future bot is explicitly identified and least-privileged, not a hidden privileged DB writer.
- Work in small reviewable commits; record changed files and evidence. Do not represent historical test runs as runs against the current branch.

## Mandatory focused-test rule

1. From the diff and call graph, select **only tests covering changed behavior and directly related regression/security surfaces**; add or update those tests as necessary.
2. Run the narrowest tests first. Expand narrowly for demonstrated dependencies or failures. For cross-service changes, run relevant integration/negative authorization tests—not unrelated application suites.
3. **Never invoke the full repository test suite without the owner's explicit approval**, including as a pre-commit, post-task, or milestone default. If full-suite coverage appears necessary, explain why and request authorization.
4. Record commands, scope rationale, outcomes, environment and untested areas. A passed targeted suite is not a passed full regression sweep.

## Expected handoff for each task

Report: task ID; inspected code and current commit; change and why; files touched; focused tests and negative cases with exact commands/results; migrations/rollback and privacy implications; ADR/diagram/log updates; remaining risks; recommended **next task ID**. Use `PROPOSED`, `IMPLEMENTED`, `TESTED`, `OBSERVED`, `PENDING` honestly. A task may be engineering-verified without being owner-approved or learned.

See `docs/engineering/DEFINITION_OF_DONE.md`. Do not silently mark owner gates complete.
