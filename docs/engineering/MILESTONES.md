# Campusly Messaging & AI — Milestones and Gates

**Status:** Planning. This is the initial roadmap; do not mark milestones complete without code/test evidence.  
**Course deadline:** Cloud Computing report: 2026-12-08 (PDF and printed copy). **ML report:** deadline to be confirmed.  
**Current authorized focus:** M0 architecture inspection and local environment. Do not start feature implementation until the user asks.

| Stage | Target window (2026) | Engineering exit evidence | Required living document update |
|---|---|---|---|
| M0 — Inspect and prepare | Nov 20–22 | Inspect staging backend models/auth; local dev starts, tests baseline; two synthetic user roles; architecture diagram/ADR | Cloud: motivation, scope, first system design; blog 001 draft |
| M1 — Persistent chat | Nov 23–26 | Room ownership/membership, create message/history, paging and idempotency; authorized/unauthorized tests, persistence across restart | Cloud: persistence architecture, API data model, implementation; blog 002 |
| M2 — Realtime proof of concept | Nov 27–30 | Real-time fanout baseline and **if ready** Go WebSocket gateway, scoped authorization, reconnect/history sync | Cloud: topology, sequence diagram, alternative evaluation design; blog 003 |
| M3 — Cloud measurements | Dec 1–3 | Reproducible benchmark scripts, configs/commit, raw runs, graphs; failures and limitations documented | Cloud: methods, observed results, analysis, limitations; blog 004 |
| M4 — Course submission | Dec 4–8 | Final student-reviewed report in official template, PDF, printed copy, source/figure check, submission | Cloud: finalized after understanding/accuracy review |
| M5 — Production UI/pilot | After Dec 8 | PWA discussion, announcements, moderation, test organization and monitoring | Product blog and postmortem, retrospective |
| M6 — ML agent evaluation | After stable messaging | Read-only tools, FAQ/LLM/tool baseline, benchmark cases and results, escalation | ML: incrementally written evaluation/report |
| M7 — Controlled automation | Later | Human-approved actions, audits, scaling/research extensions | Research portfolio; decision records |

## Gate discipline

- One active milestone at a time. If delayed, record scope reduction and revised target **before** starting another stage.
- Each milestone ends with: runnable/replicable artifact, tests, security checks, Mermaid diagram if architecture changed, decision/failure log, blog draft, corresponding **course report draft update**, and study/teach-back check. Use `DEFINITION_OF_DONE.md`.
- No activity/data model assumptions: inspect real staging code, then update this file and `ARCHITECTURE.md`.
- The Cloud report does **not** depend on a fully functional multi-service product. If M2 overruns, evaluate a smaller FastAPI baseline and label all omissions.
- Do not mark dates in this plan as commitments or evidence of completion. No automation/reminder is authorized by this plan.

## First session checklist (M0)

- [ ] Confirm repo branch is staging and create a dedicated feature branch (human-approved)
- [ ] Inspect existing activity, student, registration, role, JWT, DB migration, Redis, tests and Compose configuration
- [ ] Verify safe dev setup and run existing tests; record exact commands and outcomes
- [ ] Decide participant access/room lifetime and document trade-offs in ADR-0001
- [ ] Update diagrams based on **actual** code
- [ ] Draft report introduction/background and blog 001; distinguish design from implementation
- [ ] Explain and answer questions about the room authorization model

## L2 walk-in attendance

User-authorized backend product work. The [backend evidence](../engineering-log/2026-11-29-walk-in-attendance.md)
and [report draft](../reports/WALK_IN_ATTENDANCE_REPORT_DRAFT.md) support review.

- [ ] Owner reviews the first QR and manual check-ins and existing live progress behavior.

## Venue geofence backend

User-authorized backend product work, independent of the messaging milestones.
The [backend evidence](../engineering-log/2026-11-29-venue-geofence.md) and
[report draft](../reports/VENUE_GEOFENCE_REPORT_DRAFT.md) support review.

- [ ] Owner reviews the venue permission model and the ADVISORY-first rollout.
- [ ] cams-h5 UI (venue dropdown, current-location capture, radius, test, error states) is still pending and is not claimed by this backend change.
- [ ] **Deferred (owner decision 2026-11-30, fix in a later slice):** setting a session geofence by `venue_id` does not check that the venue belongs to the activity's organization. An org president can copy another org's venue name and coordinates into their session, which is then readable by any authenticated user (`GET /api/activities/{id}`). Campus venues (`org_id = NULL`) are unaffected. Until fixed, restrict pilot use to campus/own-org venues or the endpoint to admins.
- [ ] **Deferred (owner decision 2026-11-30):** `ENFORCED` mode is not safe to enable yet. A check-in that omits `location_captured_at` skips the 60-second staleness check, so stale coordinates can pass. The pilot stays in `ADVISORY` only until this is fixed and radii are calibrated on real devices.
