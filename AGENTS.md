# Campusly — Agent Instructions

**Start here for any AI coding agent working in this repository.** This file is the entry point, not the complete constitution. Read the linked files **before** proposing edits or generating code. If an agent cannot open linked files automatically, ask it explicitly to load them.

## Mandatory reading order
1. [`docs/engineering/CONSTITUTION.md`](docs/engineering/CONSTITUTION.md) — binding engineering/academic rules and scope.
2. [`docs/engineering/MILESTONES.md`](docs/engineering/MILESTONES.md) — active milestone and acceptance gates.
3. [`docs/engineering/ARCHITECTURE.md`](docs/engineering/ARCHITECTURE.md) — boundaries, flows, and Mermaid diagrams.
4. [`docs/engineering/DEFINITION_OF_DONE.md`](docs/engineering/DEFINITION_OF_DONE.md) — completion and evidence checklist.
5. [`docs/engineering/LEARNING_WORKFLOW.md`](docs/engineering/LEARNING_WORKFLOW.md) — parallel blogs/reports, teaching questions, owner review.
6. Read the nearest existing README, tests, models, migration configuration, and deployment manifests for the code you will touch. **Repository code outranks speculative document assumptions** about implemented APIs or exact paths.

## Non-negotiable operational rules
- **Base integration branch:** The base integration branch is `development`. Start each task from `development` on a dedicated branch/worktree; do not develop directly on `development`. `main` and `staging` remain release deployment branches.
- Work only on the task and **current milestone** authorized by the user. Propose trade-offs before expanding scope. Never silently start the next milestone.
- Preserve the current Campusly staging behavior. Review models, authorization rules, tests, and migrations before changing them.
- Messaging domain: FastAPI and PostgreSQL own durable records and business permissions. A Go WebSocket gateway is an **optional later deployment boundary**, not a prerequisite for message storage. Redis live fanout is **not** durable history. AI processing must not block message creation.
- Security: check access at every boundary; use test/synthetic data; avoid secrets, personal participant messages, and unnecessary third-party transmission. No privileged AI writes without policy checks and appropriate confirmation.
- Before marking work complete, update tests, diagram(s) if affected, engineering/ADR log, milestone checklist, blog draft, **and corresponding report draft**. Mark planned vs measured findings accurately and link Git commit/configuration/results.
- The Cloud Computing instructor **withdrew the prior no-AI restriction** (user confirmation, 2026-11-20). AI help is permitted; user reviews, verifies, revises, and owns the final report. Don't claim any benchmark result that wasn't run.
- Keep graduation, Dec 8 Cloud Computing submission, and Fall 2027 master's preparations ahead of optional enhancements.
- Do **not** modify Notion, deploy, publish, push, merge, create reminders, or mark tasks complete without task-specific authorization. Repo Markdown is the working source of truth for engineering agents.

## Git commit rules
- **Commit contextually, file by file.** Review each changed file and commit related files together per logical change (code, tests, docs, config that belong together). Never blanket-stage unrelated changes; split separate concerns into separate commits.
- Before committing, inspect `git status` and `git diff --cached --stat` to confirm only the intended files are staged. Keep commit messages short, imperative, and scoped to that change.

## Expected agent response for each task
Briefly state: (a) milestone, (b) files/behavior to inspect, (c) proposed change, (d) tests and failure cases, (e) documentary/report updates, (f) unresolved questions or limitations. Distinguish **proposed**, **implemented**, **tested**, and **verified**.

## Completion claim
Never claim an implementation, report section, experiment or blog is finished without verifying its evidence and the checklist at `docs/engineering/DEFINITION_OF_DONE.md`.
