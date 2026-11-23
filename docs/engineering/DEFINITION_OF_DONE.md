# Definition of Done — Task, Local Feature, Research and Owner Gates

**Never treat AI output or a checked box as verification.** Work is finished only for the scope and revision tested. See `MILESTONES.md` and `TASKS.md`.

## A. Every small engineering task (local-first)

- [ ] Task ID, approved objective and predecessor dependency identified; branch/status/revert state inspected.
- [ ] Actual repository interfaces, tests, security/role model and migrations inspected **before** editing.
- [ ] Change is smallest useful unit, consistent with public activity invariants and any approved spec amendment.
- [ ] New/modified functionality has focused positive and negative cases, including relevant authorization/privacy checks.
- [ ] **Only change-scoped tests and directly related regression tests were run**; commands, pass/fail counts, selection rationale and untested areas recorded. Full repository suite **not run without explicit owner permission**.
- [ ] Where relevant: failure/reconnect/idempotency path tested and rollback/migration impact noted.
- [ ] ADR/diagram/failure log updated if the behavior or boundary changed; no fabricated results.
- [ ] Small contextual commit(s) recorded with paths and hashes where repository work is performed; no unapproved push/merge/deploy.
- [ ] Task handoff states what is implemented/tested, limitations, and next ready task ID. User study and full-suite passage are **not** implied.

## B. Local messaging integration gate (engineering verified)

- [ ] Link join, activity-room lifecycle, public conversation and private inquiry behaviors work in owner's **existing local dev environment**, with relevant E2E security and multi-account tests.
- [ ] Parent private replies retain audience; other students cannot read/subscribe/receive their metadata; responder assignment and revocation are correctly enforced.
- [ ] Redis/Go realtime, missed history/reconnect, idempotency, notices/pinning, deletion, local UI error states and mobile layout tested with selected focused integration cases.
- [ ] Dev data is disposable or protected; production setup remains untouched; no remote testers, tunnels, cloud spending or public deployment.
- [ ] Known defects/risks documented. Engineering readiness does **not** equal owner acceptance.

## C. Mandatory owner phase transition

L5/L50 is OWNER_ACCEPTED. The owner reviewed local messaging through L4, including real sender names and persistent My Discussions, on 2026-11-23. AI design comes next. Each implementation milestone needs explicit approval. Cloud work requires owner acceptance of the local AI slice and separate Cloud authorization.

FastAPI and Go must each scale independently behind suitable load balancers and operate together across instances. Fixed-replica Kubernetes evaluation is mandatory. Autoscaling is optional. Shared PostgreSQL and Redis are the starting point. Introduce replication, sharding or extra services only for demonstrated needs. Require evidence for independent and combined operation, recovery and private isolation before performance claims.

## D. Cloud research task (after authorization only)

- [ ] Current baseline, historical evidence and experimental revision audited; test requirements re-evaluated after revert/rebase.
- [ ] Hypothesis and alternatives recorded with fair controls; manifest frozen before each experiment.
- [ ] Only relevant correctness tests run without owner-approved full suite. Formal performance workload is run **only inside approved research tasks**.
- [ ] Scripts, environment/config, seeds, resource budgets, repetitions, raw rows, failures and figure-generation code preserved.
- [ ] Results independently audited; report figures and claims link to actual raw data/revisions. No fabricated performance, causal claim or deployment status.
- [ ] Cloud report section updated only in research/report phase; missing work marked `PENDING` or `NOT MEASURED`.

## E. Report, learning, submission (different states)

- [ ] Report source references, official requirements/template, measured claims and figure provenance checked before any final submission.
- [ ] Owner reviews academic claims, makes edits and authorizes submission. No AI agent claims that coursework was personally submitted.
- [ ] Comprehensive owner study, question/answer and teach-back are tracked separately and may happen after engineering/report preparation. Never check `LEARNED` solely because code/tests/report exist.

**If blocked:** capture the reproducible reason, minimal failure evidence and remaining uncertainty. Do not run unrelated test suites or silently widen scope to appear complete.
