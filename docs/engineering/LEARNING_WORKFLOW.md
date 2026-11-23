# Documentation, Evidence and Deferred Learning Workflow

**Principle:** Product first, evidence continuously, formal research/report afterward, deep personal study when the prepared materials are ready.

## While completing local Campusly messaging

1. Agent selects one task from `TASKS.md`; inspects the real changed code and dependencies.
2. Agent implements a small increment, writes/updates focused tests, checks directly related negative and integration cases, and records exact commands/results.
3. Agent maintains technical materials **as they arise**: a minimal ADR/architecture update for changed boundaries, a failure/decision log, commit reference and concise task handoff. No performance figures invented.
4. Agent advances only to tasks whose predecessors are engineering-verified. The owner is not required to perform a comprehensive teach-back after each task.
5. **Do not** launch formal cloud measurements, consume Docker cloud credits, deploy remotely, run Kubernetes experiments, or assemble/update a Cloud/ML coursework report merely because development progressed.
6. Once the end-to-end local feature is ready, the owner tests it personally and either reports bugs or explicitly accepts the local feature. Research still needs a separate go-ahead.

## After explicit owner approval of Cloud research

1. Re-audit baseline/historical evidence in the **current branch** and reproduce or discard incompatible artifacts transparently.
2. Freeze experiment hypotheses and manifests; conduct fair, isolated, repeatable measurements and fault injection with approved resources.
3. Preserve raw data/failed trials/audits and report `OBSERVED` separately from `PROPOSED` or `NOT MEASURED`.
4. Produce the living Cloud report from verified results, figures and sources; draft supporting technical blogs. Avoid page padding and use official requirements for any submission copy.
5. Maintain explicit traceability: claim → figure/table → script/raw file → manifest/environment → commit. Resolve stale or reverted report claims.

## Deep learning and student ownership

The owner plans to study the generated implementation, logs, diagrams and Cloud report **after the engineering/report package exists**. Agents explain design, alternatives, security invariants and failures from first principles when asked; they can use short diagnostic questions and worked examples. This is a distinct `LEARNED` status, not a prerequisite for progressing each code task.

**Before actual course submission**, however, the owner must verify academic requirements, factual claims, figures, references and final wording; later comprehensive study is no substitute for that submission check. Do not claim the owner understood or defended material until they demonstrate it.

## AI/ML phase boundary

AI foundation and design are current. Keep decisions and reproducible synthetic cases in the AI repository. Record failures and limitations during engineering. Freeze separate hypotheses before any approved ML or Cloud study. Only derive reports or publications from observed findings.

## Test-selection rule

Run only changed-behavior tests and neighboring regression/security/integration tests. Include a small negative test when authorization or privacy is involved. A full repository test run **always requires explicit owner approval**. Record the untested areas, not an unsupported whole-repository success claim.
