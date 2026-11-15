# Campus Writing v1 — Parallel Agent Execution Guide

> **Current scope override:** the user requested a student-only H5 experience
> during implementation. See the amendment at the top of `campus-writing-v1.md`.
> F3 now owns activity reflections only; no `modules/writing-admin` pages,
> components, routes, guards, or Me shortcut ship. B4's protected moderation and
> audited-reveal backend remains required. Q1 verifies student browser flows and
> backend moderation independently rather than requiring an administrator UI.

This guide assigns implementation work for [Campus Writing v1](campus-writing-v1.md). It is a plan for future agents, not a record of implementation or authorization to deploy. Read ADR-0023 and the full specification before taking an assignment. Product invariants W01–W14 and acceptance tests T01–T24 are shared requirements.

## 1. How to start an agent

Give each agent exactly one work-package ID below, the two repository paths, and the shared spec. Every assignment starts with this preamble:

> Implement package **<ID>** from `docs/specs/campus-writing-v1-agent-plan.md`, following `docs/specs/campus-writing-v1.md` and ADR-0023. Inspect the relevant repository guidance, current branch, and uncommitted changes first. Own only the listed paths. Preserve unrelated working-tree changes. Use the frozen schemas, shared policy helpers, route names, error codes, and test fixtures; do not invent a parallel contract. Add tests for your assigned invariants. Do not deploy, run migrations against a deployed database, or change unrelated features. Report changed files, completed acceptance IDs, exact checks/results, dependencies, and remaining issues. If a shared contract needs to change, submit the concrete proposal to C1/I1 before changing dependent code.

“Exclusive owner” means one writer at a time for a file. Independent agents can inspect any source. Work in isolated worktrees/checkouts when possible, or use the ownership rules strictly in a shared tree. Worktree isolation does not replace coordination over schema/API contracts.

## 2. Package map

| ID | Responsibility | Main dependencies | Exclusive implementation ownership |
|---|---|---|---|
| I1 | Integration, shared-file edits, spec consistency, merges | Runs throughout | Shared integration files in §3; integration evidence/docs. |
| C1 | Foundation: schema, migration, validation, privacy/lock/cursor/error helpers | I1 startup inventory | `app/models/writing.py`, `app/schemas/writing/**`, `app/services/writing/policy.py`, `app/api/dependencies/writing.py`, `app/api/endpoints/writing/route.py`, writing migration, `tests/test_writing/test_contracts.py`, `test_policy.py`, `test_migrations.py`. |
| F0 | H5 shared client contracts, API modules, common utilities | C1 contract handoff | `src/app/data/models/writing/**`, `src/app/data/api/writing/**`, `src/modules/writing/utils/**`, shared writing base components, shared fixtures. |
| B1 | Post lifecycle, feed/profile, reflection attendance | C1 | `app/services/writing/posts.py`, `attendance.py`, `app/api/endpoints/writing/posts.py`, `tests/test_writing/test_posts.py`, `test_attendance_links.py`, `test_feed.py`. |
| B2 | Likes, reads, comments/replies, author hide/restore | C1 | `app/services/writing/interactions.py`, `comments.py`, `app/api/endpoints/writing/comments.py`, `tests/test_writing/test_interactions.py`, `test_comments.py`. |
| B3 | Collections | C1 | `app/services/writing/collections.py`, `app/api/endpoints/writing/collections.py`, `tests/test_writing/test_collections.py`. |
| B4 | Reports, admin visibility, reveal/audit | C1 | `app/services/writing/moderation.py`, `app/api/endpoints/writing/moderation.py`, `tests/test_writing/test_moderation.py`. |
| F1 | Feed/detail/discussion, public writing profiles | F0; can use frozen fixtures before B1/B2 finish | F1 page/component/composable paths in §4. |
| F2 | Editor, My Writing, collection management | F0; can use fixtures before B1/B3 finish | F2 page/component/composable paths in §4. |
| F3 | Activity reflections and admin console | F0; can use fixtures before B1/B4 finish | F3 paths in §4; integration fragments, not shared existing pages. |
| Q1 | Independent cross-package acceptance, security/concurrency, rollout evidence | C1 for harness; integrated packages for full checks | `tests/test_writing/test_acceptance.py`, `test_privacy.py`, `test_concurrency.py`, browser acceptance scripts, release evidence. |

An agent may take another package after handoff. Do not assign the same agent two simultaneous ownership scopes without recording the transition. B1–B4 are independent after foundation; none requires another B package's implementation to start.

## 3. Shared-file reservation

Only **I1** edits these files. Package owners send an exact patch or snippet with import/registration instructions; I1 applies it sequentially:

| Backend | H5 |
|---|---|
| `app/api/routes.py` | `src/pages.json` |
| `app/models/__init__.py` | `src/app/routes/app-routes.ts` |
| `app/core/config.py` | `src/app/core/constants/api.constants.ts` if needed |
| `.env.example`, environment example templates | `src/app/routes/auth-flow.resolver.ts` and auth middleware if needed |
| `app/main.py` only if integration requires it | `src/modules/student/pages/home.vue` |
| Existing global test fixtures/config | `src/modules/student/pages/activity-detail.vue` |
| `docs/features/README.md`, `docs/README.md` | Existing navigation markup and auth-store integration |
| Spec and handoff guide after baseline | Shared HTTP client only if a demonstrated gap needs a small fix |

C1 owns all new schema files even when their names correspond to B2/B3/B4. Later schema changes go through C1; another package submits a change request, not a competing schema file. C1 also owns package `__init__.py` files needed for new backend directories; keep them minimal to avoid eagerly importing unfinished services. F0 owns new frontend API/model index files; all consumers import through the same contracts.

New package-local test files may define fixtures locally. If a reusable writing test fixture module is needed, C1 owns `tests/test_writing/conftest.py` and Q1 submits additions. Never replace the global disposable PostgreSQL harness just to simplify this feature's tests.

I1 may own a review/merge queue rather than code concurrently with every package. Shared files are integrated after exports exist, not by repeatedly landing broken imports from unfinished branches.

## 4. Frontend ownership allocation

All paths below are relative to `cams-h5/src`. Names are the route/component contract; update the spec and handoff guide together if changing them.

### F0 — shared infrastructure

- `app/data/models/writing/**`: all request/response types, runtime response mappers, and sanitized fixture exports.
- `app/data/api/writing/**`: all API calls in §13; no duplicate local fetch wrappers inside pages.
- `modules/writing/utils/**`: normalization/character counting, cursor-page merging helpers, read-time math, shared tests.
- `modules/writing/components/post-card.vue`, `author-label.vue`, `writing-empty-state.vue`, `writing-text.vue`, `cursor-list-footer.vue`.
- Shared Unicode/privacy JSON fixtures in `docs/specs/fixtures/writing/` in CAMS, agreed with C1.

Publish a props/events table for shared components before F1–F3 consume them. Post cards render only PublicPostSummary and emit navigation/refresh events; they never accept OwnerPostDetail or revealed identity as a fallback.

### F1 — reading and discussion

- `modules/writing/pages/feed.vue`, `post-detail.vue`, `profile.vue`, `collection-detail.vue`.
- `modules/writing/components/comment-thread.vue`, `comment-composer.vue`, `comment-management.vue`, `report-sheet.vue`.
- `modules/writing/composables/use-writing-feed.ts`, `use-post-detail.ts`, `use-read-timer.ts`, `use-comment-thread.ts`.
- Package-local component/composable tests.

F3 reuses report-sheet.vue if needed through its published interface. F1 does not edit the activity detail page or editor.

### F2 — authoring

- `modules/writing/pages/editor.vue`, `my-writing.vue`, `my-collections.vue`, `collection-editor.vue`.
- `modules/writing/components/activity-picker.vue`, `anonymous-disclosure.vue`, `publication-preview.vue`, `collection-membership-editor.vue`.
- `modules/writing/composables/use-post-editor.ts`, `use-my-writing.ts`, `use-collection-editor.ts`.
- Package-local tests.

Own-draft retrieval always uses private endpoints. Do not fill a PublicPostSummary.author from the current account to make anonymous previews look named.

### F3 — reflections and moderation

- `modules/writing/pages/activity-reflections.vue`.
- `modules/writing/components/activity-reflections-section.vue`: self-contained component; send I1 the activity-detail integration snippet.
- `modules/writing-admin/pages/reports.vue`, `report-detail.vue`, `hidden-posts.vue`, `audit-log.vue`.
- `modules/writing-admin/components/**`, and package-local composables/tests.

Send I1 route declarations, admin shortcut and guard requirements. Do not create a parallel admin authentication system.

## 5. Dependency gates and parallel schedule

### Gate G0 — inventory and baseline

I1 records branches/working-tree changes in both repositories, confirms actual attendance and identity integration, and reserves shared files. Freeze the document baseline for assignment. Do not revert or stage unrelated changes, including an existing ADR/index edit.

### Gate G1 — contract handoff (C1 + I1)

C1 provides a reviewable foundation before backend/UI implementation depends on it:

1. Exact SQLModel tables/enums/constraints/indexes, including collections.deleted_at; one migration based on the actual current Alembic head.
2. Pydantic request/response schemas for **every** §13 endpoint; sample success/error/page fixtures including anonymous posts, Author replies, tombstones, hidden inspections, and owner drafts.
3. Shared function signatures and behavior for the policy helpers listed below.
4. Shared normalization fixtures and the exact activity readability adapter contract, based on current code.
5. Disposable PostgreSQL fixture strategy and ownership/route registration manifest for I1.

Required shared signatures (Python notation; AsyncSession is the existing session type):

```python
normalize_writing_text(value: str, *, field: str) -> NormalizedText
# NormalizedText has stored_text, counted_text, char_count.
public_post_predicate() -> SQLExpression
public_named_post_predicate() -> SQLExpression
lock_post(session, post_id: int) -> Post
# Lock only; caller applies its action-specific owner/public/admin checks.
project_author(post, author_student, author_user) -> AuthorSummary | None
project_comment_author(post, comment, author_student, author_user) -> CommentAuthorProjection
project_public_post(post, author_projection, activity_projections, viewer) -> PublicPostSummary
# Inputs are explicitly loaded scalars/projections; no lazy ORM relationship reads.
comment_is_visible(comment) -> bool
apply_comment_visibility_delta(session, post, *, before: bool, after: bool) -> None
encode_cursor(ordering_key, *, kind: str) -> str
decode_cursor(value: str, *, kind: str) -> OrderingKey
```

Helper names may be adapted once by C1 to fit actual types, but the handoff records exact imports and must not change without notice. Locks and projections cannot depend on B1/B2/B3/B4 service implementations. The attendance adapter interface is defined here but implemented by B1; other packages do not need it.

G1 may complete before all migration tests finish, enabling parallel coding, but no package claims integration complete against an unverified schema. F0 can prepare types/fixtures while C1 works; it reconciles and freezes them at G1 rather than independently defining a second contract.

### Gate G2 — parallel domain and UI implementation

After G1, B1, B2, B3, B4 and F0 can proceed independently; F1–F3 start when F0 publishes matching types/API calls/shared component interfaces. Frontends may use explicit development fixtures while backend packages land; no fixture or bypass remains in production code.

A practical schedule with **four total agent slots**, including the coordinator:

| Wave | Slot 1 | Slot 2 | Slot 3 | Slot 4 |
|---|---|---|---|---|
| 0 | I1: baseline/contracts | C1: foundation | F0: prepare client scaffold/fixtures | Q1: acceptance plan/harness |
| 1 | B1: posts/attendance | B2: interactions/comments | B3: collections | B4: moderation |
| 2 | F1: reading/discussion | F2: authoring/collections | F3: reflections/admin | I1: integrate backend/shared files |
| 3 | Q1: full acceptance | I1: integrate H5/resolve seams | Available owner: assigned fixes | Available owner: assigned fixes |

In wave 1, the coordinating agent may implement one backend package; integrate shared files between waves to preserve exclusive ownership. If F0 is not ready by wave 2, complete it before consuming its API. With fewer slots, serialize packages without changing their boundaries. With more slots, backend/UI work overlaps as soon as the contracts exist.

### Gate G3 — integrated application

I1 registers routers/routes/navigation, reconciles types against actual FastAPI OpenAPI, and runs a single backend/H5 environment using the new migration. Confirm all client calls and list cursor formats match. No duplicate `/api` prefix or slash redirect dependency. Check that admin accounts can actually reach the moderation console through normal login.

### Gate G4 — acceptance and release readiness

Q1 executes T01–T24 and reports failures to the owning package. I1 merges fixes with owner acknowledgment and maintains one evidence matrix. Review privacy and race failures as release blockers. The release is ready only when student publication and moderation both work end to end; deployment itself remains a separate action.

## 6. Package deliverables and completion checks

### C1 — foundation

Implement §§2–4, 7–8, 14 shared contracts, schemas needed by §13, disabled-feature dependency, scoped sanitized error boundary, and config definitions. Supply I1 exact shared-file patches. Own T01/T02 contract portions, T08 projection fixtures, T12 cursor helpers, T22 migrations, T23 backend flag behavior.

Deliverables: migration, model registration instructions, helper import manifest, full DTO fixtures, enum/error catalog, counter reconciliation SQL, and migration checks. Database constraints must match both metadata-created test databases and Alembic-upgraded databases.

### B1 — publication and discovery

Implement §§3/5/6 and §13.1 using the shared policy. Own owner versioning and next-availability calculation. Do not modify attendance/stamp logic. Own T01, T03–T07 lifecycle cases, T09/T10/T11, feed/profile/activity pagination in T12.

Deliverables: post routers/services, read-only attendance adapter, publication race proof, permission/privacy tests, and I1 router snippets.

### B2 — interactions and discussion

Implement §§9–10 and §13.2. Share comment effective-visibility behavior with B4 through C1 helpers. No imports from moderation.py and no duplicate counter rules. Own T13–T16 plus interaction/comment privacy tests and all discussion list pagination.

Deliverables: idempotent fact/counter transactions, tombstones/private hidden-comment list, anonymous reply masking, tests with real independent-session races, router snippets.

### B3 — collections

Implement §11 and §13.3, using C1 projection/query contracts instead of calling B1 endpoint functions. Own T09 collection portion and T17, list cursor tests, and collection post filtering under moderation/deletion. Deleted collections keep their name reservation.

Deliverables: collection ownership/name/membership/order flows and tests; public post projection is shared, not copied with weaker filtering.

### B4 — moderation

Implement §12 and §13.4. Use C1's comment visibility delta helper so B2/B4 restore flags cannot diverge. Own T18–T20 and T08/T16 moderation cases. Fault-inject audit insertion/commit failure. Avoid revealing authors through ordinary admin queries.

Deliverables: reports/hidden queue/inspection/reveal/audit routes, all state transitions with atomic audit records, role and privacy tests, router snippets.

### F0/F1/F2/F3 — H5

F0 supplies typed API/mapping/shared utilities with T02 fixtures. F1 implements §15.1/15.4 and T14 UI lifecycle; F2 implements §15.2/15.4 and editor/collection cases; F3 implements §15.3, §12.2 and administrator/reflection walkthroughs. Each delivers components, focused behavior tests, and route/integration snippets.

Provide screenshots for visual review plus behavioral evidence for lifecycle/state rules. Build/type-check must pass on the integrated frontend. A page with mocked network responses alone does not establish completion.

### I1/Q1 — integration and verification

I1 performs all §3 shared-file edits, API/OpenAPI reconciliation, route-role/navigation verification, and §17 rollout documentation. Q1 independently checks cross-surface anonymous leaks, profile counts, joined visibility, real concurrency, and end-to-end acceptance. Q1 should not rewrite domain behavior to make a failing test pass; route the failure to its owner.

## 7. Contract-change and handoff protocol

A requested change includes: spec section/invariant; concrete current conflict; proposed payload/type/schema/helper change; migration impact; affected packages; compatibility strategy. C1 reviews contract changes, I1 updates the baseline, and affected owners acknowledge before adopting them. An implementation discovery is not permission to silently weaken an invariant.

Every package handoff uses this template:

```markdown
Package: B2
Spec baseline: <commit or dated revision>
Changed files: <paths>
Exports/integration: <routers, functions, required registrations>
Acceptance: <T IDs and evidence>
Checks: <exact command, result; distinguish skipped/blocked from passed>
Contracts changed: <none, or approved change reference>
Dependencies outstanding: <specific missing artifact or none>
Known issues: <specific user-visible limitation or none>
```

Do not label work done if required UI/permission/race behavior is stubbed, skipped, or dependent on an unmerged contract. If a task is blocked, continue independent owned work and report the precise dependency. Do not edit another package's files to unblock yourself without an explicit ownership handoff.
