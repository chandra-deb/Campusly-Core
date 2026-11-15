# F3 — Activity reflections and moderation handoff

> **Superseded scope:** the user subsequently requested student-only H5.
> Administrator pages/components/guards/shortcuts below were removed by I1.
> Only activity reflections ship. Their six behavior tests now live in
> `src/modules/writing/tests/reflections.test.mjs`; backend moderation remains
> tested and protected. Administrator UI checks below are historical, not current
> release evidence. See the amendment at the top of the main specification.

Package: F3. Baseline: Campus Writing v1 + ADR-0023, 2026-11-15; F0 final typed API/model/component handoff. No contracts changed. No shared H5 files edited, deployment, migrations, or subagents.

## Implemented / changed files

All H5 paths below are relative to `/home/chandra/Projects/cams-h5/src/`:

- `modules/writing/pages/activity-reflections.vue`
- `modules/writing/components/activity-reflections-section.vue`
- `modules/writing-admin/pages/{reports,report-detail,hidden-posts,audit-log}.vue`
- `modules/writing-admin/components/{admin-nav,moderation-inspection,reveal-dialog}.vue`
- `modules/writing-admin/composables/use-admin-surface.ts`
- `modules/writing-admin/tests/{harness.mjs,f3.test.mjs}`

Reflection section checks config before public/eligibility requests; disabled sections disappear (full page explains unavailability). Preview loads three public summaries; full page loads 20 per cursor, deduplicates and supports refresh/retry/load more. No reads endpoint, read timer, registration/stamp/attendance mutations, or draft creation occurs here. Eligibility walks the dedicated `/me/writing-activities` cursor list until the current activity is found or the list terminates; no first-page-only assumption. Failed/repeating cursors fail closed. The CTA does not depend on the daily publication slot, so saving a reflection draft remains reachable.

Admin pages await existing async `requireWritingAdmin()` on every show/deep-link entry, before rendering controls/fetching privileged data. They remain usable while writing is disabled. Reports support OPEN/RESOLVED filters, masked inspection, flags/actors/reasons, reason-validated separate hide/restore and resolution actions. Comment restore clears only administrator hiding through the dedicated API. Hidden-post queue independently exposes masked inspection/restoration after report resolution. Audit list displays actor/action/reason and UTC + local timestamps; paired type/positive-integer ID filtering resets the cursor.

Identity exists only inside `reveal-dialog.vue`, never on a post, page model, URL, store or persisted cache. No reveal request occurs until an explicit reason-validated confirmation. Closing, page hiding/navigation, document hiding, unmounting, logout/account reset and 403 clear it; late responses cannot restore it. Dialog has Escape/Tab handling, initial focus, focus restoration and removable document listeners. All F3 async actions check both resource/lifecycle epoch and shared writing-account generation. 403 clears privileged page/child state synchronously; errors use local safe copy, not server strings.

## I1 integration — exact component contract

In `src/modules/student/pages/activity-detail.vue` (I1-owned), import:

```ts
import ActivityReflectionsSection from '@/modules/writing/components/activity-reflections-section.vue';
```

Place after activity details, using the existing loaded activity's internal integer ID (substitute the existing ref name, do not infer eligibility from activity registration/progress):

```vue
<ActivityReflectionsSection v-if="activity?.id" :activity-id="activity.id" />
```

Props: `activityId: number` required; `full?: boolean = false`. No emitted events or external fetch/reset wiring required. Component owns config gate, eligibility, pagination, navigation and lifecycle registration. Do not pass title/attendance/student identity or private post DTOs.

## I1 route registrations / query params

Existing `APP_ROUTES` constants are consumed; no changes requested. Add these existing paths to the appropriate protected `pages.json` registrations (do not duplicate registrations if I1 has already applied them):

```json
[
  { "path": "modules/writing/pages/activity-reflections", "style": { "navigationBarTitleText": "Activity reflections" } },
  { "path": "modules/writing-admin/pages/reports", "style": { "navigationBarTitleText": "Writing reports" } },
  { "path": "modules/writing-admin/pages/report-detail", "style": { "navigationBarTitleText": "Report detail" } },
  { "path": "modules/writing-admin/pages/hidden-posts", "style": { "navigationBarTitleText": "Hidden posts" } },
  { "path": "modules/writing-admin/pages/audit-log", "style": { "navigationBarTitleText": "Writing audit log" } }
]
```

| Destination | Query |
|---|---|
| `ACTIVITY_REFLECTIONS` | `?activityId=<positive internal activity ID>` |
| `WRITING_ADMIN_REPORT_DETAIL` | `?reportId=<positive report ID>` |
| Other admin pages | none; audit filter entered locally |
| F3 CTA → `WRITING_EDITOR` | `?activity_id=<activity ID>` (matches F2 editor preselection) |
| F3 card → `WRITING_POST_DETAIL` | `?id=<post ID>` (F1) |
| F3 card → `WRITING_PROFILE` | `?student_id=<student ID>` (F1) |
| F3 activity chip → `STUDENT_ACTIVITY_DETAIL` | `?id=<activity ID>` |

I1's existing Me shortcut remains `account.user_type === 'ADMIN'` from server hydration, not presidency. The existing auth store must keep F0's synchronous `resetWritingState()` integration before account switch/logout. No parallel role store/auth system was added.

## Checks and acceptance evidence

Focused command in H5:

```sh
node --disable-warning=MODULE_TYPELESS_PACKAGE_JSON --test src/modules/writing-admin/tests/f3.test.mjs
```

The tests compile **actual Vue script-setup implementations** and execute their action/lifecycle logic with real Vue refs/computed/watch, real F0 normalization/pagination/generation utilities, and injected API/role responses. They assert role-await/denial, stale hydration, overlapping requests, 403 reset, reveal deliberate confirmation/reason/error/close/hide/logout races, H5 document-listener/focus cleanup, config-disabled network gating, eligibility beyond page one, late eligibility, malformed pagination, activity deduplication/404 clearing, report status cursor reset, separate resolution, comment/post restore API dispatch, late mutation, hidden recovery queue and audit filter validation/reset. These are focused behavior tests, **not** a browser or live-backend walkthrough.

Acceptance coverage: client portions of T07/T08/T12/T14 (no preview reads)/T16/T18/T19/T20/T21/T23 and reflection/admin portions of T24. Backend DB/audit atomicity and end-to-end T24 are not claimed.

Initial integrated checkpoint: `npm run test` **157 passed**, zero failures; `npm run type-check` **passed**; `npm run build:h5` **passed** (stale Browserslist / uni upgrade notices only). Later focused tests and accessibility listener checks are recorded in the final result below.

Final integrated checkpoint (after accessibility/listener checks, with concurrent F1/F2 work present):

- `npm run test`: **191 passed**, zero failures, skips or cancellations; includes **21 F3 tests**.
- `npm run type-check`: **passed**, no diagnostics.
- `npm run build:h5`: **passed**, only the uni upgrade/Browserslist notices above. This does not replace I1's build after route registrations/section mounting.
- Focused command before the final listener test: **20 passed**; the final listener test also passed in the full 191-test run.

## Remaining verification / integration gates

- I1: register routes, mount activity section, retain DB-hydrated Me shortcut and synchronous auth reset integration. F3 did not edit those reserved files.
- I1/Q1: actual B1/B4 backend + H5 walkthrough, including disabled config with moderation still accessible, deep links, role revocation, hidden recovery, and audit-commit failure. Mocked API results do not establish backend authorization/transaction correctness.
- Browser screenshots and real browser interaction/visual review were **not performed**. No Playwright/Puppeteer package was available in this checkout; keyboard/document handling has focused synthetic DOM listener assertions, not a browser claim. Mini-program behavior was not verified.
- No known intentionally stubbed F3 action. All production requests use F0 APIs and real mappings, with no fixtures or bypasses.
