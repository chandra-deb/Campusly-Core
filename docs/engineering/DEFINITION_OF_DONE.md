# Milestone Definition of Done

A milestone is **not complete** because an agent says it is complete. Both evidence and understanding must be verified.

## Engineering evidence

- [ ] User-approved milestone/scope; no unapproved branch push, deployment or schema changes.
- [ ] Actual repo interfaces/models were inspected; assumptions and migration risks documented.
- [ ] Code/build/test or experiment can run from documented commands and dependencies.
- [ ] Relevant automated unit/integration/authorization tests passed; record commands and counts, not guesses.
- [ ] Manual failure/reconnect/duplicate or other negative test relevant to this milestone was checked.
- [ ] Known security/privacy issues and limitations recorded (not silently deferred).
- [ ] Mermaid architecture/sequence/state diagrams updated to match actual implementation where applicable.
- [ ] ADR and troubleshooting record describe material alternatives, root causes and trade-offs.
- [ ] Commit hash/config/environment recorded; scripts and raw measurements saved if there was an experiment.

## Knowledge and reporting evidence

- [ ] Blog draft created/updated with diagrams, observed failures and source links.
- [ ] **Cumulative Cloud or ML report draft updated in the same milestone**, or explicitly marked N/A with reason.
- [ ] Draft distinguishes `PROPOSED`, `IMPLEMENTED`, `TESTED`, `OBSERVED`, and `PENDING` claims.
- [ ] Every reported metric links to a real run, sample/data, configuration and Git revision.
- [ ] Student reviewed code and draft, asked questions, and can explain key operations, boundaries and failure cases.
- [ ] User explicitly accepts milestone; `MILESTONES.md` updated only after this acceptance.

**Owner exception (2026-11-21):** for M1–M4 the user deferred the study/teach-back and explicit acceptance boxes to one combined session after M4. Do not check those boxes or mark M1–M4 accepted before then; record work as implemented/test-verified with acceptance pending. All other completion evidence still applies at each milestone. See `MILESTONES.md`.

## If a test fails / time runs out

Record the failure and environmental details; reduce scope, preserve partial evidence, and update report with limitations. Never invent a success. The Dec 8 Cloud Computing submission takes precedence over optional product features.
