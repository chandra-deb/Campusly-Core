# M4 report preparation — evidence ledger

**Scope:** M4 only, on `feature/activity-messaging-m1`. No push, merge, deploy, publish, course submission, physical printing or Notion edit. No application code or architecture diagram was changed. The report remains a draft.

**State checked at the start:** clean tree, branch ahead 83 commits, HEAD `62aa329`. M2 engineering evidence was committed at `d2bbcbc`; M3 engineering gate verified at `62aa329`. Reading order from `M4_REPORT_BRIEF.md` completed, including `M3_BENCHMARK_BRIEF.md`, the M1–M3 ledgers and the living Cloud draft.

## Commits made in this milestone

| Step | Commit | Change |
|---|---|---|
| 1 | `837568d` | Replaced the placeholder abstract with measured M3 results; marked template and page-count rule unverified |
| 2 | `0f2e533` | Added the checked reference list |
| 3 | `3297c77` | Stored figure copies, the four Mermaid sources, SVG renders and their raw-data paths |
| 4 | `7b0d2ba` | Added the reproducibility manifest with commit anchors and confounders |
| 5 | `3fd79ad` | Added PNG diagram renders for the print build |
| 6 | `92cba12` | Built the A4 HTML and PDF, the build script, and the `.gitignore` exception for those artifacts |
| 7 | `9e8206a` | Linked the draft to the prepared print files |

The `MILESTONES.md` M4 checklist was committed at `aa4cf2d`. The final commit that records this note is the last M4 commit; its hash is reported to the owner in the completion summary because a commit cannot record its own hash.

## Verification performed (read-only)

- Recomputed totals from `docs/experiments/m3/results/trials.csv`: 216 trials, 8,424 writes and committed IDs, 1,400,000 expected and delivered receipts, zero duplicates, wrong-room receipts or write errors. Per topology this is 4,212 writes and 702,000 receipts. `cells.csv` has 72 rows and `paired.csv` 108 rows.
- Recomputed the heaviest condition (500 sockets / 2 rooms / 20 messages per second / 1 KiB): median API p95 4,979.727607 ms (B0) and 3,506.977658 ms (B1); median fanout p95 125.861531 ms and 125.789750 ms. Paired medians: fanout −12.08 ms with B1 lower in 75/108 pairs, RSS −249.60 MiB with B1 lower in 108/108 pairs. All match the values already in the report. No number was added that was not in the committed artifacts.
- Confirmed all cited revisions resolve: `d2bbcbc`, `62aa329`, `e2a4049`, `6e5b5b9`, `6563231`, `aa2482e`, `4c09681`, `ac61872`, `9a116f9`, `9ce52b2`.
- Extracted the four fenced Mermaid blocks from `ARCHITECTURE.md` verbatim and rendered them. The logical deployment diagram shows both tested endpoints and Redis fanout in both, matching the frozen manifest topology. Blogs 002, 003 and 004 cite the M1, M2 and M3 ledgers, the delivery diagram and the same raw/result paths. **No mismatch found**; no diagram or blog was edited.
- Checked all 12 reference URLs over HTTPS on 2026-11-21: each returned HTTP 200 and a title matching the listed source. The Redis Pub/Sub link was normalized to its resolved URL. RFC 6455's December 2011 publication date was read from the RFC page. No citation was kept that could not be checked.
- Rebuilt the print files with `sh docs/reports/build/build.sh`; LibreOffice produced a 12-page A4 PDF. Inspected the first page, a results-figure page and all appendix pages: text, tables, both measured figures and all four diagrams render without clipping. The page count is an observed property of this build, **not** a claimed course requirement.

## Exit criteria status

| M4 exit criterion | Status |
|---|---|
| Complete reviewable draft with real results and limitations | Prepared: `docs/reports/CLOUD_REPORT_DRAFT.md` |
| Every claimed number traceable to revision, script, raw data, configuration and figure | Verified and recorded in `docs/reports/M4_REPRODUCIBILITY_MANIFEST.md` |
| ARCHITECTURE.md diagrams match implemented topology; blogs use same evidence | Verified, no mismatch; no changes made |
| Official template | **PENDING — template not obtained**; Markdown stays the source |
| Page-count rule | **PENDING — unverified**; no course instruction file in the repository |
| References with titles, organizations, URLs, access dates, link checks | Prepared in the report's References section |
| Figures from real runs plus committed Mermaid diagrams, with source paths | Prepared in `docs/reports/figures/` |
| Reproducibility manifest | Prepared at `docs/reports/M4_REPRODUCIBILITY_MANIFEST.md` |
| PDF and print-ready files, stored but not submitted or printed | Prepared in `docs/reports/build/` |
| M4 checklist updated; teach-back and acceptance boxes unchecked | Recorded in `MILESTONES.md` |

## Owner-owned, still pending

Reading and revising the report and drafts; independently verifying sources, figures and claims; obtaining the official template and confirming the page-count rule; the combined M1–M4 teach-back; explicit acceptance; the PDF and printed-copy check; and course submission. No milestone is marked accepted and the student review/comprehension boxes remain unchecked.
