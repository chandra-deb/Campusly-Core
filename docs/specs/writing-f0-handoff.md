# F0 — H5 shared contracts handoff

Package: F0. Spec baseline: Campus Writing v1 + ADR-0023, 2026-11-15.

## Imports and contract status

- Models/mappers: `@/app/data/models/writing` (snake_case; no global stores).
- API methods: `@/app/data/api/writing`. All §13 endpoints use the existing bearer/refresh client. Paths omit `/api` because `API_CONFIG.BASE_URL` already includes it. No slash redirects or mock fallbacks.
- Utilities: `@/modules/writing/utils`.
- Reconciled with C1's actual `app/schemas/writing/{common,posts,comments,collections,moderation}.py` and `writing-c1-handoff.md`, including `hidden_by_admin_id` and `admin_hidden_by`. TS names `PostInspection`, `CommentInspection`, `AuditRow` have aliases `AdminPostInspection`, `AdminCommentInspection`, `AuditLogResponse` matching Python response names. `RevealedAuthor` is the privileged inner identity; `RevealAuthorResponse` is the outer `{post_id,author,audit_id,revealed_at}` response. `revealPostAuthor` returns `RevealAuthorResponse`. No schema changes requested.
- Public mappers explicitly reconstruct allowlisted fields, discard unknown keys, force anonymous author/activities to null/empty, mask Author replies and tombstones, and redact stale unreadable activity metadata. Malformed responses fail closed with a generic `WritingContractError` (no raw payload). Owner drafts cannot be fed into public post mapping.
- `createWritingFixtures()` is an explicit dev/test factory; returns fresh sanitized anonymousPost/authorReply/tombstone/ownerDraft objects. Production calls never use fixtures. Never persist private bodies or reveal results.

## API inventory / exports

All return typed promises. List params are `{limit?,cursor?}`. Cursors remain opaque.

| Module | Exported functions |
|---|---|
| posts | `getWritingConfig()`, `getWritingState()`, `getWritingActivities(params?)`, `createPost(data={})`, `updatePost(postId,data)`, `publishPost(postId,{expected_version})`, `deletePost(postId)`, `getPosts(params?)`, `getPost(postId)`, `getMyPosts(params?)`, `getMyPost(postId)`, `getWritingProfile(studentId)`, `getStudentPosts(studentId,params?)`, `getActivityPosts(activityId,params?)` |
| comments | `likePost(postId)`, `unlikePost(postId)`, `recordPostRead(postId)`, `getComments(postId,params?)`, `getReplies(postId,commentId,params?)`, `createComment(postId,data)`, `deleteComment(postId,commentId)`, `hideCommentByAuthor(postId,commentId)`, `restoreCommentByAuthor(postId,commentId)`, `getHiddenComments(postId,params?)` |
| collections | `createCollection(data)`, `updateCollection(collectionId,data)`, `deleteCollection(collectionId)`, `getMyCollections(params?)`, `getStudentCollections(studentId,params?)`, `getCollection(collectionId)`, `getCollectionPosts(collectionId,params?)`, `putCollectionPost(collectionId,postId,data={})`, `removeCollectionPost(collectionId,postId)` |
| moderation | `reportPost(postId,data)`, `reportComment(postId,commentId,data)`, `getReports(params?)`, `getReport(reportId)`, `resolveReport(reportId,data)`, `getHiddenPosts(params?)`, `inspectPost(postId)`, `hidePost(postId,{reason})`, `restorePost(postId,{reason})`, `inspectComment(postId,commentId)`, `hideCommentByAdmin(postId,commentId,{reason})`, `restoreCommentByAdmin(postId,commentId,{reason})`, `revealPostAuthor(postId,{reason})`, `getWritingAuditLog(params?)` |

`getMyPosts` adds `status?: DRAFT|PUBLISHED`; `getReports` adds `status?: OPEN|RESOLVED`; audit filters require `target_type` and `target_id` together. DELETE 204 methods return void. API errors remain `ApiError` with statusCode and allowlisted `data.details.code`, length fields and reset timestamps, never raw SQL, body, validation input, identity, or untrusted message. Consumers supply user-facing copy by status/code, not English server message. Refresh behavior is unchanged.

## Shared component interfaces (frozen for F1–F3)

Paths: `src/modules/writing/components/`.

| Component | Props | Events |
|---|---|---|
| `post-card.vue` | `post: PublicPostSummary` **only** (required) | `open(postId:number)`, `profile(studentId:number)`, `activity(activityId:number)`, `refresh()` reserved for external refresh coordination |
| `author-label.vue` | `author: AuthorSummary|null` required; `anonymous=false`; `label: STUDENT|AUTHOR|UNAVAILABLE = STUDENT` | `profile(studentId:number)`; no profile event/link for Anonymous, Author, unavailable |
| `writing-text.vue` | `text:string` required | none; escaped selectable text, pre-wrap and long-token wrapping |
| `writing-empty-state.vue` | `title='No writing yet'`, `description`, `actionLabel=''`, `disabled=false` | `action()` |
| `cursor-list-footer.vue` | `hasMore:boolean` required; `loading=false`, `error:string|null=null`, `empty=false` | `loadMore()`, `retry()` |

Components do not navigate or fetch internally. Map events onto I1's existing `APP_ROUTES` names; never pass owner details/revealed identity as a post-card fallback. Load/error state precedes load-more; no button is active while loading. No card interaction records reads.

## Shared utilities

- `normalizeWritingText(value,field='body')` → `{stored_text,counted_text,char_count}`; `validateWritingText(value,field,min,max)` throws `WritingTextError` with stable `code`. Pass current server bounds; draft minimum is zero. Mirrors C1's raw caps and rejects unpaired surrogates. No client collection-name casefold/uniqueness implementation.
- `mergeCursorPage(current,page)` deduplicates by id, updates seen items without reordering. Use a fresh list on refresh/filter/membership-reorder.
- `createWritingRequestGate()` → `reset`, `begin`, `isCurrent`, `finish`; prevents overlap and invalidates stale pages.
- `readThresholdSeconds(bodyCharCount,charsPerMinute=600)` is advisory math; detail's server `read_threshold_seconds` remains authoritative. F1 owns foreground timer.
- `formatWritingDate(UTC,locale?)`, `publicationWaitMilliseconds(nextAvailableAt,serverNow,monotonicElapsedMs=0)`. UI says “One post per UTC day”; display reset in local time.

### Memory reset integration (I1)

`registerWritingStateReset(callback)` returns an unregister function. Each page/composable registers synchronously; callback clears private/public content, reveal dialogs, timer/listeners, pending actions and resets its request gate. Unregister at unmount. Callbacks must clear state synchronously; the registry catches callback errors so all subscribers run without logging private data.

I1: import `resetWritingState` from `@/modules/writing/utils/memory` in the existing auth store and call synchronously **before login/account-switch begins and at the beginning of logout**, including refresh-failure logout. No auth files edited by F0. An optional bootstrap identity watch is supplementary, not a replacement for synchronous invalidation. Refreshing a token for the same session should not reset writing state.

For every asynchronous page action capture `const generation = writingStateGeneration()` before awaiting, and before assigning results check `isWritingStateCurrent(generation)` as well as route/resource request gates. This prevents a late old-account response restoring cleared content. Reveal results stay solely in dialog memory; clear on close, route hide/unmount, 403 and reset. Never attach them to a public model.

## Fixtures / coordination with C1

- `docs/specs/fixtures/writing/normalization.json`: `version`, `cases` (id, field, input, stored_text/counted_text/char_count OR error), `boundaries` (field,min,max,raw_cap). Boundary tests generate min−1/min/max/max+1 and raw-cap cases, including astral characters. Includes CJK, NFC, CRLF, every permitted whitespace, ZWJ/ZWNJ, literal HTML and forbidden controls/format characters. U+2000/U+2001 canonically normalize to U+2002/U+2003 in stored text.
- `privacy.json`: sanitized anonymous post, Author reply, root tombstone, owner draft, hidden post moderation, unavailable activity, terminal page, disabled config, daily-limit error. Admin hidden inspection is `{content:{...anonymous_post,body,read_threshold_seconds},moderation:post_moderation}`.
- H5 tests read these exact backend-owned-repository JSON files via sibling repo paths. Both repositories must exist side by side for shared fixture tests; no duplicated JSON baseline.

## Verification / remaining gates

**Interface gate ready for F1–F3.** All 47 typed API exports, runtime mappers, shared components and memory-reset utilities are implemented. No shared routing/navigation/auth-store files edited by F0.

Checks run in `/home/chandra/Projects/cams-h5`:

- `npm run test`: **127 passed**, zero failed at that checkpoint (includes I1 concurrent route/auth tests).
- `npm run type-check`: **passed**, including after error-code allowlisting and component-test additions.
- `npm run build:h5`: **passed** at the 127-test checkpoint; only stale Browserslist/update notices.
- `node --disable-warning=MODULE_TYPELESS_PACKAGE_JSON --test src/modules/writing/utils/components.test.mjs src/app/data/api/writing/api.test.mjs src/app/data/models/writing/mappers.test.mjs src/modules/writing/utils/writing.test.mjs`: **95 F0 tests passed**, zero failed. Executes every API method with injected existing HTTP transport, actual runtime mappers; Unicode/privacy JSON; compiled Vue SSR escaping/privacy/loading rendering; merge/generation/reset behavior.

### Final F0 verification after response-name alignment

- Removed an accidentally duplicated `PostViewer` alias; its original interface remains unchanged.
- Reconciled current C1 normalization: only title/body/comment have specified raw caps. Name/description/details/reason use normalized bounds without invented raw caps. Added a regression assertion; no exported interface change.
- Generated OpenAPI from **all six current writing routers** (B1 config/posts, B2, B3, B4 reporting/admin) in an isolated `FastAPI()` instance, under `/api`, **without server startup, DB connection, or shared-file changes**. Exactly **47 operations**. The opt-in API test checks every client method/path, query name, request schema and success-payload schema against that artifact; all matched. This checks actual router contracts, not I1's eventual main-app registration or endpoint DB effects.
- Latest exact F0 test command:

  ```bash
  WRITING_OPENAPI_FIXTURE=/tmp/opencode/writing-openapi.json node --disable-warning=MODULE_TYPELESS_PACKAGE_JSON --test src/modules/writing/utils/components.test.mjs src/app/data/api/writing/api.test.mjs src/app/data/models/writing/mappers.test.mjs src/modules/writing/utils/writing.test.mjs
  ```

  **97 passed, zero failed/skipped** (96 without the optional OpenAPI environment variable).
- `./node_modules/.bin/vue-tsc --noEmit --project /tmp/opencode/writing-f0-tsconfig.json`: **passed**, F0 API/models/utils/five base components and their actual imports. Temp config extends the real frontend tsconfig, with explicit repo type-package paths so it works from `/tmp/opencode`; no repository config edited.
- Latest `npm run type-check`: blocked solely by concurrent F3 WIP `src/modules/writing-admin/components/admin-nav.vue:5` TS2339 (`uni` in template). This is outside F0; not edited. No remaining F0 error reported.
- Fresh `npm run build:h5`: **passed** after all final F0 changes; stale Browserslist/update notices only.
- Backend `uv run python -c ...` compared actual C1 `normalize_writing_text` dataclass output/error codes against `normalization.json`: **19/19 cases passed**, independently confirming Python/JS shared-fixture agreement. C1 also now consumes these exact fixtures in its own contract/policy tests.

Reproduce router OpenAPI generation from CAMS:

```bash
uv run python -c 'import json; from pathlib import Path; from fastapi import FastAPI; from app.api.endpoints.writing import posts, comments, collections, moderation; app=FastAPI(); [app.include_router(router, prefix="/api") for router in (posts.config_router, posts.router, comments.router, collections.router, moderation.router, moderation.admin_router)]; Path("/tmp/opencode/writing-openapi.json").write_text(json.dumps(app.openapi()))'
```

No browser screenshot or browser interaction walkthrough performed; base components have compiled Vue SSR assertions, not browser lifecycle evidence. Main-app router registration and actual authenticated HTTP/DB acceptance remain I1/Q1 integration work.

Acceptance scope: T02 JS fixtures/boundaries; T08 client privacy defense; T12 client cursor merging/gates; T23 client disabled-config/error handling. Does not claim backend DB, browser walkthrough, timer or full T24 acceptance.

Dependencies: I1 owns auth-reset integration and main-app router registration; C1 migration/database verification is separate. Router-level OpenAPI reconciliation and Python/JS fixture agreement are now verified by F0. UI owners must use reset callbacks/generation guards and lifecycle behavior. Shared routing/navigation remains untouched by F0. No deployments or subagents.
