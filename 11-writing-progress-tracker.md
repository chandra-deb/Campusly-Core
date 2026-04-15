# Writing Progress Tracker

Use this page to track authoring progress for the CAMS Storybook.

## Auto-Update Contract

This tracker is maintained automatically by the `mdbook-storyteller` agent during chapter-writing tasks.

Automatic behavior:

1. When a chapter is created or edited, the agent updates that chapter row.
2. The agent syncs snapshot metrics after status changes.
3. The agent writes a short entry in `Change Log` when progress state changes.
4. Every chapter listed in `SUMMARY.md` must exist in this tracker.

Manual edits are still allowed, but keep status values aligned with the legend below.

## Status Legend

- `NS` = Not started
- `OL` = Outline ready
- `DR` = Draft in progress
- `RV` = In review
- `FN` = Finalized
- `BL` = Blocked

## Snapshot

| Metric | Count |
|---|---:|
| Total book pages tracked | 12 |
| Outline ready (`OL` or above) | 12 |
| Draft in progress (`DR`) | 0 |
| In review (`RV`) | 0 |
| Finalized (`FN`) | 12 |

Last snapshot update: 2026-04-03

## Chapter Tracker

| ID | Page | Current Status | Next Action | Owner | Target Date | Last Updated |
|---|---|---|---|---|---|---|
| P00 | [Welcome](README.md) | FN | Monitor for canonical-source drift; reopen if behavior contracts change | TBD | 2026-04-06 | 2026-04-03 |
| P01 | [Why CAMS](00-why-cams.md) | FN | Monitor for canonical-source drift; reopen if behavior contracts change | TBD | 2026-04-06 | 2026-04-03 |
| P02 | [Feature Map At A Glance](04-feature-map.md) | FN | Monitor for canonical-source drift; reopen if behavior contracts change | TBD | 2026-04-07 | 2026-04-03 |
| P03 | [Student Journey](01-student-journey.md) | FN | Monitor for canonical-source drift; reopen if behavior contracts change | TBD | 2026-04-08 | 2026-04-03 |
| P04 | [President Journey](02-president-journey.md) | FN | Monitor for canonical-source drift; reopen if behavior contracts change | TBD | 2026-04-09 | 2026-04-03 |
| P05 | [Admin Journey](03-admin-journey.md) | FN | Monitor for canonical-source drift; reopen if behavior contracts change | TBD | 2026-04-09 | 2026-04-03 |
| P06 | [Auth And Identity Experience](05-auth-and-identity-experience.md) | FN | Monitor for canonical-source drift; reopen if behavior contracts change | TBD | 2026-04-10 | 2026-04-03 |
| P07 | [Activity, Registration, And Attendance Journey](06-activity-registration-attendance.md) | FN | Monitor for canonical-source drift; reopen if behavior contracts change | TBD | 2026-04-11 | 2026-04-03 |
| P08 | [Volunteer Operations And Background Reliability](07-volunteer-and-operations.md) | FN | Monitor for canonical-source drift; reopen if behavior contracts change | TBD | 2026-04-12 | 2026-04-03 |
| P09 | [Decisions And Trade-Offs](08-decisions-and-tradeoffs.md) | FN | Monitor for canonical-source drift; reopen if behavior contracts change | TBD | 2026-04-13 | 2026-04-03 |
| P10 | [Roadmap And Next Steps](09-roadmap-and-next-steps.md) | FN | Monitor for canonical-source drift; reopen if behavior contracts change | TBD | 2026-04-13 | 2026-04-03 |
| P11 | [Feature Source Index](10-feature-source-index.md) | FN | Monitor for canonical-source drift; reopen if behavior contracts change | TBD | 2026-04-14 | 2026-04-03 |

## Quality Gate Checklist (Per Page)

Mark these before moving a page to `FN`.

- [x] Narrative is user-first (student, president, or admin perspective)
- [x] Behavior is grounded in feature docs
- [x] Includes at least two feature links
- [x] Includes at least one architecture link
- [x] Includes at least one ADR link where relevant
- [x] Edge cases and constraints are explicitly stated
- [x] Link check passed (no dead links)

## Weekly Writing Cadence

1. Move selected pages from `OL` -> `DR`.
2. Complete first drafts with source links.
3. Run review pass and move `DR` -> `RV`.
4. Apply review fixes and move `RV` -> `FN`.
5. Update snapshot counts and dates.

## Change Log

| Date | Update |
|---|---|
| 2026-04-03 | Tracker created with baseline chapter statuses |
| 2026-04-03 | P00 and P01 moved from OL to DR after proposal-based intro drafting |
| 2026-04-03 | P02 moved from OL to DR after feature capability map expansion and ownership tagging |
| 2026-04-03 | P03 moved from OL to DR after student journey draft expansion with edge-state coverage |
| 2026-04-03 | P08 moved from OL to DR after adding explicit student edge-state to operational safeguard cross-links |
| 2026-04-03 | P04 moved from OL to DR after president journey draft expansion for publish, attendance, and delegation lifecycle |
| 2026-04-03 | P02 moved from DR to RV after feature-map rewrite with UX impact, constraints, and ADR-grounded trade-offs |
| 2026-04-03 | P05 moved from OL to DR after admin journey draft expansion with ownership and analytics scope edge states |
| 2026-04-03 | P10 moved from OL to DR after roadmap rewrite with near-term hardening, recognition completion, and ADR-linked horizon framing |
| 2026-04-03 | P09 moved from OL to DR after expanding decision trade-offs with UX impact mappings and ADR status context |
| 2026-04-03 | P07 moved from OL to DR after drafting the registration-attendance lifecycle with pending-state, finalization, and attendance edge-state coverage |
| 2026-04-03 | P06 moved from OL to DR after auth chapter expansion with verification, recovery, role context, and ADR-linked trade-offs |
| 2026-04-03 | P11 moved from OL to DR after feature source index rewrite with canonical policy, source tiers, and deep-link guidance |
| 2026-04-03 | P11 moved from DR to RV after focused wording review pass aligning canonical/supporting/historical policy terms across source index and feature index wording |
| 2026-04-03 | Final review pass completed; P00-P11 moved to FN after chapter quality-gate verification and source-link validation |

## Chapter Navigation

- Previous: [Feature Source Index](10-feature-source-index.md)
