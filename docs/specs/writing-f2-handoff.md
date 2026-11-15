# F2 — Authoring and collections handoff

Package: F2. Spec baseline: ADR-0023 + `campus-writing-v1.md` and G1/F0 handoffs, 2026-11-15. H5 branch inspected: `feature/social`.

Status: **Implementation ready for I1 integration; not end-to-end acceptance or release approval.** Existing shared/auth/navigation changes and other packages' files were preserved. No shared files, deployment, migrations, or subagents used.

## Changed files

All implementation paths relative to `/home/chandra/Projects/cams-h5/src/modules/writing/`:

- `pages/editor.vue`, `my-writing.vue`, `my-collections.vue`, `collection-editor.vue`.
- `components/activity-picker.vue`, `anonymous-disclosure.vue`, `publication-preview.vue`, `collection-membership-editor.vue`.
- `composables/use-post-editor.ts`, `use-my-writing.ts`, `use-collection-editor.ts`.
- `composables/f2.test.mjs` (27 focused behavior/compiled-component tests).

Documentation: this handoff in CAMS. Contracts changed: **none**. All transport calls import F0's existing writing API; no local HTTP wrappers or production fixtures.

## Routes / I1 registration

Use the already-defined `APP_ROUTES` constants. Register these paths in the existing writing subpackage in `src/pages.json`; retain existing protected/student role guards:

```json
{"path":"pages/editor","style":{"navigationBarTitleText":"Write"}},
{"path":"pages/my-writing","style":{"navigationBarTitleText":"My Writing","enablePullDownRefresh":true}},
{"path":"pages/my-collections","style":{"navigationBarTitleText":"My Collections","enablePullDownRefresh":true}},
{"path":"pages/collection-editor","style":{"navigationBarTitleText":"Edit Collection"}}
```

Subpackage root: `modules/writing`. These are fragments, not a new pages.json file. No route/nav files edited by F2.

| Constant | Query parameters |
|---|---|
| `WRITING_EDITOR` | No query = new in-memory draft. `post_id=<positive integer>` = private owner fetch. `id` is accepted as an alias for F1's current detail-page edit link. Conflicting aliases are rejected. |
| `WRITING_EDITOR` | `activity_id=<positive integer>` preselects a reflection in a new draft only. Server eligibility is rechecked at save/publish; never inferred from registration. Ignored for existing posts. |
| `MY_WRITING` | None. Opens Drafts; Published filter includes own anonymous/hidden posts. |
| `MY_WRITING_COLLECTIONS` | None. |
| `WRITING_COLLECTION_EDITOR` | No query = create. `collection_id=<positive integer>` = edit; `id` alias accepted. Ownership established by scanning `/me/collections` cursor pages. |

My Writing links to New Draft and Manage Collections. Parent owns the external navigation entry and route registration. Administrator authorization remains server-enforced; these authoring routes should use the existing student guard (presidents remain students), not the admin guard.

## Implemented behavior / exports

- `usePostEditor()`: explicit private create/save/reload; full owner DTO recovery, server limits/counts, immutable published metadata, `expected_version` PATCH and publish, single in-flight mutation. Published saves contain only title/body/version. No autosave and no browser/uni storage.
- Stale writes keep local edits and block further mutation until deliberate server reload. Hidden private posts show reason and cannot edit/publish. Unavailable/auth/disabled responses clear sensitive state.
- Preview has anonymous/named identity, selected activities, irreversible metadata/slot disclosure and advisory local reset time. Exact ADR anonymous disclosure appears at the toggle. Linking while anonymous requires an explicit named-confirmation; anonymity cannot be enabled with links.
- Uncertain publication fetches **the same private post ID** before any retry. Confirmed published state is adopted; a server draft requires deliberate reload; unavailable recovery blocks save/publish and offers another same-ID check. No replacement draft is created. Uncertain initial draft creation is also blocked from automatic/manual in-page retry to avoid duplicates; user is directed to My Writing with their text retained only in page memory.
- UTC-day conflicts keep the draft editable and adopt error-detail server reset times. Timer refreshes authoritative writing-state at UTC reset, pauses on hide, and is removed on unload. It never locally grants a slot.
- `useWritingLeaveGuard()`: scoped uni navigation interceptors, H5 `beforeunload`, page back hook, dirty-discard prompt, in-flight navigation exclusion, generation-checked modal replay and listener/interceptor cleanup. Does not remove another page's interceptor.
- `useMyWriting()` / `useMyCollections()`: separate private cursor lists, refresh/filter reset, deduplication, stale-response rejection, delete confirmation and refresh. Published post deletion warns that the daily slot is not refunded. Collection deletion warns of permanent name reservation and unchanged posts.
- `useCollectionEditor()`: create/rename/description, private ownership verification, eligible candidate pagination (only own visible named published rows), visible member pagination, immediate add/remove/idempotent position PUT, nonnegative integer or NULL positions, reset/refetch from first page after reorder/removal. Hidden members are explicitly described as retained but not shown.
- Every composable registers synchronous F0 memory reset and checks account generation plus local resource epoch around awaited results. Dispose invalidates requests. Modal callbacks check generation. No private owner DTO is passed to a public post card or author fallback.

Component events are package-local: activity picker `update:modelValue(number[])`, `turnNamed()`; disclosure `update:modelValue(boolean)`; preview `publish()`, `cancel()`; membership editor `membership(postId,position,remove?)`, `more('members'|'candidates',refresh?)`.

## Acceptance evidence / checks

These are **frontend portions**, not claims of database acceptance: T01 server-bound draft/publish validation; T04 publish version/single-flight/same-ID uncertainty; T05 daily conflict/reset display; T06 published DTO and stale recovery; T08 escaped anonymous preview/disclosure without author fallback; T11 anonymous/activity exclusion; T12 private filter/cursor resets; T17 candidate/membership/position/duplicate-name handling; T21 hidden/unavailable clearing; T23 disabled config. Account-switch tests cover late owner save, list/filter load, membership mutation, and discard modal.

Commands in `/home/chandra/Projects/cams-h5`:

- `npm run test`: **191 passed, zero failed** at the full-suite checkpoint (25 F2 tests then; concurrent F1/F3 tests included).
- `node --disable-warning=MODULE_TYPELESS_PACKAGE_JSON --test src/modules/writing/composables/f2.test.mjs`: **27 passed, zero failed** after final additions; includes independent SFC compilation for all four pages and SSR escaping/disclosure/membership checks.
- `npm run type-check`: **passed** after final changes.
- `npm run build:h5`: **passed** after final changes; only existing outdated Browserslist/uni-update notices. Build alone does not prove new routes are registered; independent SFC compilation covers owned pages even before I1 registration.

## Dependencies / honest remaining verification

- I1 must register pages/navigation and retain synchronous F0 auth reset integration before login/account switch/logout. B1/B3 routes and actual OpenAPI reconciliation remain integration dependencies.
- **No real backend authoring/collection browser walkthrough, screenshots, mobile layout/keyboard-accessibility review, or T24 acceptance executed.** Tests inject the API at the composable boundary; they do not establish DB ownership, attendance, unique publication races or network behavior against deployed code.
- H5 browser history/back/refresh and actual uni navigation interception need device/browser walkthrough, including cancelled discard, repeated back, pending publication, reset-boundary hide/show, auth expiry and account switching. Hook logic is tested, browser integration is not.
- API limitation, not a contract change: collection post lists return ordered public posts, **not membership position values**. UI permits explicit new numeric/NULL positions and shows server order, but cannot display current numeric positions. Hidden member IDs are deliberately not exposed by the public membership list and cannot be individually managed while hidden; membership is retained.
- API lacks create-draft idempotency keys. When creation response is lost before its ID is known, automatic same-ID recovery is impossible. F2 avoids creating a duplicate and directs the user to private My Writing; saved text remains in memory until navigation/reset. Collection mutations are not claimed atomic across multiple memberships; each is an explicit server operation.
- No mini-program lifecycle verification or release/deployment claim.
