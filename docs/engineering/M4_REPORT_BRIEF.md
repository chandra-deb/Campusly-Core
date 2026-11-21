# M4 delegation brief — report finalization

**Prepared:** 2026-11-21 · **Status:** Authorized to start when M3's engineering exit criteria are met. Internal timeline windows are ignored; the 2026-12-08 course deadline remains a real external constraint.  
**Scope:** M4 preparation only. Do not submit, print physically, push, deploy or mark milestones accepted.  
**Branch:** continue on the current feature branch; no push.

## Read first, in order

1. [`AGENTS.md`](../../AGENTS.md)
2. [`CONSTITUTION.md`](CONSTITUTION.md) — §D working agreements, §F report structure, §J traceability
3. [`MILESTONES.md`](MILESTONES.md)
4. [`DEFINITION_OF_DONE.md`](DEFINITION_OF_DONE.md)
5. [`LEARNING_WORKFLOW.md`](LEARNING_WORKFLOW.md) — student-owned finalization
6. [`CLOUD_REPORT_DRAFT.md`](../reports/CLOUD_REPORT_DRAFT.md) and the M1/M2/M3 evidence ledgers
7. [`M3_BENCHMARK_BRIEF.md`](M3_BENCHMARK_BRIEF.md)

## Goal and non-goal

**Goal:** assemble a complete, reviewable final report draft from the continuously updated living draft, using only measured M3 evidence and reproducible artifacts; prepare PDF and print-ready files.

**Non-goal:** do not claim the student studied, revised, defended or submitted the report. An AI draft is never silently final. The owner will read the report and drafts, do the combined teach-back, and revise before any submission.

## Owner-owned boundary — do not cross

- Do not write that the student reviewed, understood or can defend claims. Leave the "Student review / comprehension gate" boxes in the report unchecked.
- Do not submit to the course, print a physical copy, push a branch, deploy, or edit Notion.
- Do not mark M1–M4 accepted in `MILESTONES.md`.
- Do not invent page counts, template rules, citations, figures or results.

## Commit rules (owner requirement)

Commit contextually, file by file — one logical change per commit (for example: references section, then figure sources, then template conversion). Never batch the whole report into one commit. **Commit messages must read as human-written**: plain language describing what changed and why, easy for the owner to follow. Never mention Codex, Astra, GPT, any AI agent or tool, and never add AI co-author or generated-by trailers. Record commit hashes in the evidence ledger.

## Order of work

1. **Assemble the full draft.** Resolve every `PENDING` marker that now has measured evidence from M1–M3. Any marker still lacking evidence stays `PENDING` with a reason; do not fill it with prose that reads like a result.
2. **Verify traceability.** Each claimed number links to a Git revision, script, raw data file, configuration and figure. Check that diagrams in `ARCHITECTURE.md` match the implemented topology and that blog 002/003/004 reference the same evidence.
3. **Official template.** Transfer the Markdown draft into the university's official template only when the actual template is available. If it is not, keep Markdown as the source and record `PENDING — template not obtained`. Verify the page-count rule against the actual course instructions; do not assert "twenty five body pages" as confirmed if only remembered.
4. **References.** Collect real titles, organizations/authors, URLs or DOIs, and access/publication dates. Verify each link resolves. Remove any citation that cannot be checked.
5. **Figures.** Use only figures generated from real runs, plus the committed Mermaid diagrams. Store source files and raw data paths next to the report.
6. **Reproducibility manifest.** One file listing commit hashes, OS/hardware, versions, commands, scripts, seeds, topology, raw outputs and known confounders.
7. **Prepare PDF and print-ready output** from the verified draft. Store them in the repository or a documented artifact path. Do not submit or physically print.
8. **Update `MILESTONES.md` M4 checklist** with what was prepared and what remains owner-owned. Keep the combined teach-back/acceptance gates unchecked.

## Integrity rules

- Distinguish `PROPOSED`, `IMPLEMENTED`, `TESTED`, `OBSERVED` and `PENDING` in every section.
- No unrun benchmark, invented approval, fabricated source, or unverified figure.
- No student-identifying data, secrets or private transcripts in the report or artifacts.

## Exit evidence

A complete reviewable draft with real results and limitations, verified references and figures, a reproducibility manifest, PDF and print-ready files, and an explicit list of owner-owned items still pending (study, revision, teach-back, acceptance, submission). No milestone is marked accepted.
