# Continuous Documentation, Report Drafting & Learning Loop

**Purpose:** Save the work once, reuse it for Campusly, the Cloud/ML reports, technical blog posts and a supervisor-facing portfolio. **Do not postpone report writing until the end.**

## Every milestone follows this loop

1. **Before coding:** Learn first principles, state a falsifiable objective and alternatives, inspect existing code, draw an initial Mermaid diagram, open/update the corresponding report draft section.
2. **During coding:** Prefer small testable commits. Keep a failure/debugging log with symptoms, hypotheses, what was changed, and outcomes; avoid leaking sensitive data to AI tools.
3. **When validating:** Run functional, security and fault tests. Capture hardware/versions/commit, scripts, raw results, uncertainties, and limitations. Use synthetic/approved data.
4. **Immediately afterward:** Revise the architecture diagram; write an engineering blog draft and an incremental Cloud/ML report section based on the same evidence.
5. **Teach-back:** Student studies both the code and the explanation; agent answers questions from first principles; student explains inputs/outputs, invariants, failure modes and alternatives. Agent asks 2–4 diagnostic questions. Correct misconceptions before calling the milestone learned.
6. **Approval:** Human reviews and rewrites drafts where helpful, checks citations/figures, and authorizes the next milestone. AI drafts are not automatically final submissions.

**Owner exception (2026-11-21):** for M1–M4 the user moved steps 5 and 6 into one combined session **after all the work is finished** — the user will read the draft report and other drafts to understand them, then do the teach-back and acceptance (recorded in `MILESTONES.md`). Internal milestone timeline windows are ignored; work runs continuously with AI agents. During M1–M4, code and drafts remain drafts with acceptance pending; the combined session may happen after the Cloud submission, so the user must still verify sources, figures and claims and be able to defend them at that time. This is an owner-authorized deviation from the per-milestone loop, not evidence that the loop was completed earlier.

## Report guidance

- **Cloud report now:** `docs/reports/CLOUD_REPORT_DRAFT.md`. Fill introduction and design in M0, persistence in M1, real-time topology in M2, measured experiments in M3, then edit/check final in M4.
- **ML report later:** `docs/reports/ML_REPORT_DRAFT.md`. Begin with research question and baseline; then controlled dataset, tool/agent design, measurements and error analysis.
- **AI permission:** User reports Cloud teacher withdrew the earlier AI ban on 2026-11-20; AI assistance now permitted. Still verify remaining assignment requirements, originality, understanding and accuracy. ML topic approval already obtained; due date and other instructions to verify.
- **Don't invent:** Unknown benchmarks, screenshots, citations, model versions, observed results, research outcomes or page counts are marked `PENDING`.
- **Source linkage:** Report/blog assertions link to commit hashes, Mermaid diagrams, code paths, design decisions, experiment manifests and raw output. If later evidence contradicts a prior draft, correct both.

## Sample comprehension questions

- Why is chat persistence in PostgreSQL rather than only Redis Pub/Sub?
- What must the system do when a client reconnects after missing messages?
- Which layer authorizes a student to subscribe to an activity room? What changes when registration is revoked?
- What do p95 latency and throughput mean? Which conditions must be held constant for a fair comparison?
- Why must the AI worker not share the persistence transaction, and how would it be prevented from reading another student's records?

## Student-owned finalization

Verify implementation, run and re-run experiments, review source references, resolve unfinished `PENDING` markers, rewrite explanations as needed, follow teacher's report template, and confirm each claim is defendable. No agent may declare coursework personally submitted.
