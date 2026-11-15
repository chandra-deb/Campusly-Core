# F1 reading/discussion handoff

Package: F1. Baseline: ADR-0023 + campus-writing-v1.md, 2026-11-15.
Status: **F1 implementation available; unit/compiled-SFC harness verified.** Browser/live-backend acceptance and shared page registration remain I1/Q1 work. No production mock/fallback paths.

## Shared report sheet (F3)

`@/modules/writing/components/report-sheet.vue`

Props: `open: boolean`, `postId: number`, `commentId?: number | null` (omit for a post).
Events: `close()`, `submitted(receipt: ReportReceipt)`, `unavailable()`.
Parent must set open=false on close, route hide/unload, resource change, and unavailable. On unavailable clear/refetch the parent content; do not retain a stale target. The component calls F0 report APIs, does not navigate, clears explanation/receipt on close/resource change/reset/unmount, and guards late responses by local and account generations. No supplied target author/identity prop.

## Changed files (H5 repository, branch `feature/social`)

Only these F1-owned files were added; existing shared files and other packages were not edited:

- `src/modules/writing/pages/{feed,post-detail,profile,collection-detail}.vue`
- `src/modules/writing/components/{comment-thread,comment-composer,comment-management,report-sheet}.vue`
- `src/modules/writing/composables/{use-writing-feed,use-post-detail,use-read-timer,use-comment-thread}.ts`
- `src/modules/writing/composables/f1.test.mjs`
- This handoff in CAMS.

## Routes / integration requirements (I1)

The existing `APP_ROUTES` constants are consumed, not changed:

| Page | Required query |
|---|---|
| `WRITING_FEED` | none |
| `WRITING_POST_DETAIL` | `id=<positive post ID>` |
| `WRITING_PROFILE` | `student_id=<internal integer student PK>` |
| `WRITING_COLLECTION_DETAIL` | `id=<positive collection ID>` |

Owner Edit navigates to F2's `WRITING_EDITOR?post_id=<id>` (not `id`); new writing uses the editor without an ID. Activity chips use existing `STUDENT_ACTIVITY_DETAIL?id=<id>`. Missing/invalid IDs show unavailable state without fetching an alternate/private resource.

**Actual remaining shared gap at final inspection:** `src/pages.json` has no writing page registrations yet. I1 must register all four F1 pages, protected by existing auth navigation. Enable `enablePullDownRefresh: true` for these pages to expose their registered pull-refresh handlers; feed and collection implement reach-bottom paging, all list footers also provide accessible explicit buttons. Keep title text appropriate to each route. Do not infer successful route mounting from the current build, because unregistered pages are not H5 bundle entries. `vue-tsc` plus the focused compiler harness cover their scripts/templates independently.

F0's auth reset integration is now present in the existing auth store (observed, not edited by F1). Retain synchronous `resetWritingState()` before login/account switch and logout. All F1 API consumption uses F0 exports; no new HTTP wrapper, persistence, author identity fallback, global content cache or reveal state.

## Implemented behavior / acceptance scope

- Feed: chronological cursor list, append deduplication/in-flight exclusion, refresh/reset, skeleton/empty/error/load-more/end states, named/anonymous shared cards, author/activity navigation, Write/My Writing for server-hydrated students. Refetch on return reconciles actual server counters; saved scroll is restored after render, new refresh resets it.
- Detail: escaped text, activity visibility placeholders, server viewer owner controls, server-reconciled serialized likes (prior state remains on failures), confirmed permanent delete with UTC-slot warning, reporting, public-only fetch. 404 clears body/controls/comments immediately and cancels the timer. No owner endpoint fallback.
- Discussion: root and per-root reply cursors, one reply level, normalized live counters with server-config limits, named/Author reminders, anonymous owner top-level composer disabled, root tombstones retain visible replies without body/identity, confirmed delete/hide, private hidden-comment inspection/restore. Refetches server projections/counters after mutations; does not manufacture tombstones or visibility flags. Closing management clears its private list.
- Profiles/collections: dedicated public named-only APIs and public totals; public collection lists and membership order; unavailable parent clears headers and all nested content.
- T14 **client portion**: monotonic elapsed `performance.now()`, only after rendered successful detail, active route AND visible document, pauses on page hide/document hide, removes listeners on page hide/unmount/account reset, resets on any body/detail refetch or post change. Failed requests retry only in foreground; late responses are generation guarded. Lists/GET never record a read.
- T08/T12/T15/T16/T21 **client portions**: compiled rendering privacy/escaping, pagination isolation, tombstone reply-only display, correct author hide/restore APIs, stale-account response rejection, and unavailable-state clearing. These are not claims of the backend DB portions of those acceptance rows.

Every page/composable registers synchronous account-reset cleanup and checks account plus resource generations before applying asynchronous results. Page hide/unmount clears local content, comments, composer, management/report state and pending generations. Modal confirmation callbacks are also guarded against route/account changes.

## Checks / evidence

Executed from `/home/chandra/Projects/cams-h5`:

- `node --disable-warning=MODULE_TYPELESS_PACKAGE_JSON --test src/modules/writing/composables/f1.test.mjs`: focused harness verifies actual transpiled composables with Vue effect scopes, deterministic monotonic clock/scheduler, fake document visibility listeners, deferred APIs, and compiled Vue SSR. Final count recorded below.
- `npm run test`: **194 passed, 0 failed** at the last full-suite checkpoint (before the additional F1 page compiler case; parallel F2/F3 additions explain counts changing between checkpoints).
- `npm run type-check`: **passed**, including all F1 pages/components/composables.
- `npm run build:h5`: **passed**; only stale Browserslist/uni-app update notices. As noted above, F1 route registration was still absent, so this is not F1 mounted-route/browser evidence.

Contracts changed: none. No deployment, database actions, subagent spawning, shared edits, or unrelated staging/reverts.

## Outstanding verification / actual gaps

- I1 page registration is required before deep links/navigation are usable; existing route constants alone are insufficient.
- Q1/I1 must run against the actual backend and cover T14 server dedup/self/admin semantics, T15/T16 real visibility races, profile/collection filtering, and T24 complete student/admin flow.
- No browser walkthrough, browser screenshot, live-backend interaction, or mini-program verification was performed. The visibility/lifecycle evidence here is a deterministic unit harness and Vue SSR/compiler evidence, not a browser claim.
