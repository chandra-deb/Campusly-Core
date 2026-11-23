# Campusly agent handoff — safe application instructions

**Scope:** Edited Markdown copies assembled from the supplied project documentation and the owner's current decisions. **These files have NOT been applied to the live Campusly Git repository**, and no tests, deployments, Notion edits or cloud-credit use were performed.

## Installation procedure for the owner / coding agent

1. At the **real repository root**, inspect `git status`, branch, latest history and revert commits. Commit or stash unrelated work using the owner's preferred Git workflow. Do not blindly overwrite local changes.
2. Compare every file in this pack to the file at the same repository-relative path. Merge intentionally where local changes exist. Confirm whether `docs/plans/` and `docs/engineering/history/` already have related material; avoid duplicates.
3. Read `AGENTS.md`, `docs/engineering/CONSTITUTION.md`, `docs/engineering/MILESTONES.md`, `docs/engineering/TASKS.md`, and the current v0.4 approved business spec/ADRs before starting **L00**.
4. The new `MILESTONES.md` intentionally replaces an outdated stage schedule with task/dependency gates. The previous supplied contents are preserved in `history/MILESTONES_PRIOR_SNAPSHOT.md` for provenance, not for execution.
5. Update an existing approved spec/ADR with the private-inquiry amendment only after L00/L01 code and permissions inspection. No approval of a specific DB schema is implied by these documents.
6. Validate Markdown links and `git diff --check`. No application test is required for docs-only changes unless the agent's actual repository modifications affect executable behavior. **Do not run the full test suite without approval**.
7. Progress local tasks L00–L50; stop after owner's local acceptance. Cloud tasks C00–C31 require a **separate** owner research authorization. Do not restore reverted report artifacts automatically.

## Main behavior changes captured

- Local end-to-end Campusly messaging and manual user acceptance **before** formal performance experiments, Kubernetes, Docker credit usage or Cloud report drafting.
- Private inquiries share the activity timeline. Replies inherit audience; support responder authority is distinct from notice/pin/delete.
- Organization-wide groups and AI feature design remain deferred; only secure integration seams are permitted.
- Focused change-related tests only; a complete repository test run is never a default.
- Historical M1–M4 benchmark/report ledgers are preserved as historical evidence; current state must be audited first.
- No arbitrary internal dates, schedules or report page-count claims in the active working agreements.

## What's not in this package

The actual approved v0.4 business spec, ADR files, code, migrations, test suites, current report files and live repository history were **not** available for editing in this task. The updated rules flag their amendment/verification as future small tasks. This pack does not declare those unseen files updated or any old commits restored.
