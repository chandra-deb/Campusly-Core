# C1 foundation handoff

Package: C1. Baseline: ADR-0023 + campus-writing-v1.md, 2026-11-15.
Status: **G1 interfaces available and foundation verified**. Domain/integration acceptance remains with B1–B4/I1/Q1.

## Frozen imports

- `app.models.writing`: `Post`, `PostActivity`, `PostLike`, `PostRead`, `Comment`, `Collection`, `CollectionPost`, `Report`, `AdminAuditLog`; enums `PostStatus`, `ReportCategory`, `ReportStatus`, `ReportResolution`, `AuditAction`, `TargetType`. Persisted enum columns are TEXT with named CHECKs; enum values compare as strings.
- `app.schemas.writing.common`: `Page[T]`, `EmptyRequest`, `AuthorSummary`, `ActivitySummary`, `EligibleActivity`, `WritingLimits`, `WritingConfig`, `WritingState`, `UTCDateTime`, `PositiveId`, `WritingError`. **No from_attributes**; explicitly construct responses.
- `posts`: `CreatePostRequest`, `UpdatePostRequest`, `PublishPostRequest`, `PostViewer`, `PublicPostSummary`, `PublicPostDetail`, `OwnerPostDetail`, `WritingProfile`, `LikeResponse`, `ReadResponse`.
- `comments`: `CreateCommentRequest`, `CommentViewer`, `CommentAuthorProjection`, `CommentResponse`, `HiddenCommentResponse`, `AuthorHideResponse`.
- `collections`: `CreateCollectionRequest`, `UpdateCollectionRequest`, `CollectionResponse`, `CollectionMembershipRequest`, `CollectionMembershipResponse`.
- `moderation`: `CreateReportRequest`, `ReasonRequest`, `ResolveReportRequest`, `ReportReceipt`, `ResolvedReportReceipt`, `ReportTarget`, `ReportSummary`, `ReportDetail`, `PostModeration`, `CommentModeration`, `AdminPostInspection`, `AdminCommentInspection`, `PostVisibilityResponse`, `CommentVisibilityResponse`, `RevealedAuthor`, `RevealAuthorResponse`, `AuditLogResponse`.

All request DTOs reject unknown fields, strictly type strings/bools/IDs, and reject explicit null PATCH fields. Text normalization/length and activity eligibility are domain checks, not Pydantic coercion. Every spec §13 result now has a schema; DELETE 204 has no schema/body.

Admin inspections use `{content,moderation}`. Post moderation keys: hidden_at, hidden_by_admin_id, hidden_reason, deleted_at, can_hide, can_restore, can_reveal. Comment moderation keys: deleted_at, author_hidden_at, admin_hidden_at, admin_hidden_by, admin_hidden_reason, can_hide, can_restore. These admin actor IDs do not identify the anonymous author. Report targets use `{type:POST|COMMENT,id,post_id}`. Report detail adds inspection and resolved_by_admin_id only. Reveal is an entirely separate DTO.

## Policy API (`app.services.writing.policy`)

Required signatures from agent plan are implemented unchanged. `viewer` for `project_public_post` is `PostViewer`; author/activity projections are explicit schema objects. Projectors never lazy-load relationships. Anonymous post projector force-masks identity/activity input even if caller passes it accidentally.

- `normalize_writing_text(value, *, field)` returns frozen `NormalizedText(stored_text,counted_text,char_count)`. Fields: title/body/comment/name/description/details/reason. NFC, explicit shared whitespace, code-point count excluding joiners. Raw caps enforced. Invalid controls raise CAMS `ValidationError` with code and no input text.
- `validate_text(value, *, field, minimum=0, maximum)`; `validate_post_text(title,body,*,published=False)` returns the two NormalizedText values; `get_writing_limits()` reads settings; `normalize_collection_name(value)` returns `(stored_name,name_key)`.
- `validate_activity_links(activity_ids,*,is_anonymous)` enforces distinct positive IDs/max-three/anonymity. Attendance remains B1 responsibility.
- `public_post_predicate()`, `public_named_post_predicate()`, `is_publicly_visible(post)`.
- `lock_post(session,post_id)`: `FOR UPDATE`, populate_existing=True; nonexistent 404, no owner/state checks. Callers MUST enforce action checks after lock.
- `project_author(post,student,user)`; `project_comment_author(post,comment,student,user)` returns CommentAuthorProjection.
- `project_public_post(post,author_projection,activity_projections,viewer)` returns PublicPostSummary; `read_threshold_seconds(count)`.
- `await project_post_page(session, posts: Sequence[Post], *, viewer_student_id: int | None) -> list[PublicPostSummary]`: shared batch loader, **at most three SQL queries** for named authors, readable activity links/placeholders, viewer likes. Returns same input order; empty input returns [] without queries. Callers MUST apply visibility predicates before pagination; helper never commits and does not independently filter rows. Viewer student ID is internal PK or None for administrator. No lazy relationship reads. Use this in B1/B3 to avoid duplicated privacy/join logic.
- `WRITING_READABLE_ACTIVITY_STATUSES = ("PUBLISHED","ACTIVE","COMPLETED","ARCHIVED")` is shared by batch loader and available to B1 attendance adapter.
- `comment_is_visible(comment)` deliberately means row-effective visibility independent of containing post flags. Public action checks separately enforce parent visibility. This preserves stored counts during admin operations on hidden/deleted published posts.
- `await apply_comment_visibility_delta(session,post,*,before,after)` uses SQL arithmetic and synchronizes loaded post; never commits. Caller holds post lock. Flush comment flags within same transaction.
- `writing_error(code,message=...,**details)` creates NotFoundError/ConflictError/AuthorizationError/ValidationError. `ERROR_CODES` catalog and `COUNTER_RECONCILIATION_SQL` supplied.

## Cursor keys

`encode_cursor(mapping,*,kind)` / `decode_cursor(str,*,kind)`; decode returns dict with aware UTC datetime values. Payload exactly `{v:1,key:{...}}` (kind is NOT serialized). Exact kinds/keys:

| kind | keys |
|---|---|
| feed, student_posts, activity_posts | published_at, post_id |
| my_posts | created_at, post_id |
| comments, replies, hidden_comments | created_at, comment_id |
| collections | created_at, collection_id |
| collection_posts | null_group, position, post_id |
| activities | activity_id |
| reports | created_at, report_id |
| audit_log | created_at, audit_id |
| hidden_posts | hidden_at, post_id |

Collection null_group is 0 for positioned / 1 for NULL position. SQL must handle NULL group explicitly. `CURSOR_FIELDS` is exported. Helpers do not build endpoint query boundaries; query owners implement direction/filters. Feed keys contain no identity. Limit validation belongs at endpoint query (default20, ge1, le50).

## Activity adapter contract (B1 implements)

Current activity status enums are PUBLISHED/ACTIVE/COMPLETED/ARCHIVED for writing readability. No existing restrictive read helper is reusable. B1 implements chooser/publication/activity projection queries via attendance_checks → attendance_windows → activity_sessions → activities and valid-check EXISTS, not session completion. Suggested independent exports in `attendance.py`: `activity_is_readable(activity)`, `eligible_activities(session,student_id,...)`, `validate_attended_activities(session,student_id,activity_ids,*,lock=False)`, `project_activities(...)`. These adapter function names are suggestions, not imports other packages require; all public post consumers receive explicit ActivitySummary lists. Unreadable linked activity projects `ActivitySummary.unavailable_activity()` (no ID).

## I1 integration

1. Register the nine classes above in `app/models/__init__.py` (import only, no ORM relationships).
2. **Every writing router** uses `APIRouter(route_class=WritingRoute)` from `app.api.endpoints.writing.route`, including config/admin routers. This scopes auth/DB/validation errors and no-store headers. Do not wrap only endpoint bodies.
3. Ordinary writing routers add `dependencies=[Depends(require_writing_enabled)]` from `app.api.dependencies.writing`; config/admin routers omit gate but retain active auth/require_admin. No eager endpoint imports in new `__init__.py` files.
4. Seven config fields are owned/applied by I1; policy uses getattr defaults for compatibility.
5. Boundary caps JSON to 256KiB, strips validation input/context/messages, sanitizes SQLAlchemy/unexpected errors and suppresses SQLAlchemy logging via contextvar filters while writing dependencies/handler execute. Unrelated requests retain existing logging. Root handler filters plus engine logger filters are installed before handler execution.

## Test/operations strategy

Use existing tests/conftest.py disposable PostgreSQL harness; do not alter global fixtures. Local writing conftest registers models and provides future domain fixture hooks. For races, committed rows + independent AsyncSession connections are mandatory; outer rollback fixture rows cannot be used cross-connection. Migration tests must run actual Alembic upgrade/downgrade in `tests.database.temporary_postgres`, not production credentials.

Counter reconciliation is read-only SQL exported by policy. Run against a consistent read-only snapshot; compare stored vs actual counts. Any repair requires separate explicitly authorized maintenance transaction holding affected posts in ascending order, rechecking facts, then updating counters; never repair on GET. No deployment or production DB access by C1.

## Verification and artifacts (C1 phase handoff)

- Migration `alembic/versions/e93f1a6b2c04_campus_writing.py` follows actual inspected head `d41c82f790ab`; sole new head `e93f1a6b2c04`. Static revision does not import evolving application models.
- `tests/test_writing/fixtures.py`: `SUCCESS_FIXTURES` validates every non-204 result family, including anonymous post, Author reply, tombstone, owner draft, hidden inspection, unavailable activity, reveal-only identity, terminal page; `ERROR_FIXTURE` is sanitized. Shared normalization/privacy baselines are loaded directly from F0-owned `docs/specs/fixtures/writing/normalization.json` and `privacy.json`; no duplicate Python normalization baseline remains.
- `tests/test_writing/conftest.py` only imports writing models; global disposable PostgreSQL harness remains unchanged.
- `uv run alembic heads` before implementation: `d41c82f790ab (head)`.
- `uv run pytest tests/test_writing/test_contracts.py tests/test_writing/test_policy.py tests/test_writing/test_migrations.py -q`: **71 passed**, 28.82s, no warnings (latest run, includes batch loader).
- Earlier combined run with `tests/test_migration_history.py tests/test_deployment_migrations.py`: **84 passed**, 81.35s; two SQLModel execute deprecation warnings since fixed by using exec. Two batch tests added subsequently explain different focused count.
- Migration test actually upgrades BASE → writing revision, preserves existing tables, enforces daily uniqueness even for deleted anonymous publication, unlimited drafts, UTC date consistency, hidden-field tuple, resolved-report completeness, target XOR, composite parent/post FK, then downgrades and recreates all nine via SQLModel and compares columns/defaults/nullability/checks/unique constraints/FKs/index DDL exactly.
- T01/T02 contract portions, T08 projection/DTO fixtures, T12 cursor helper, T22 migration, T23 gate/error/body-cap/SQL-log isolation foundations are covered. Full JS parity, integrated HTTP role/state cases, independent-session races, index plans on campus-sized data, and UI acceptance remain dependent package/Q1 work, **not claimed complete**.
- No production database used, no migration deployed, no shared config/routes/model-registration files changed by C1.

### Remaining integration obligations

I1 registers models/routers as above; domain endpoints must call shared helpers and gate every normal route. B1 supplies read-only attendance evidence locks/adapter. B4 commits audit before constructing reveal DTO. F0 mirrors normalization fixtures into its owned shared JSON/TypeScript fixtures and executes JS parity. Q1 independently exercises races/privacy across integrated surfaces. Account-delete RESTRICT impact and representative query-plan review remain rollout evidence, not automated fixes or deploy authorization.

## C1 verification follow-up

- Python consumes every exact F0 normalization JSON case (stored/counting text/count), every shared min/max/raw boundary, and shared privacy JSON schema examples. Boundaries include exact min/max, one below/above, code-point emoji/CJK, raw cap/cap+1 and whitespace-only padding.
- Removed undocumented extra raw caps previously applied to name/description/details/reason. Only spec-defined body/title/comment raw caps remain (40000/600/8000). Other fields retain normalized length bounds and the HTTP-wide 256KiB cap. No signature/schema changes or new contract limits.
- Added unhinted `EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)` assertions after `ANALYZE posts` on **20,000 posts / 200 students**, with named/anonymous/hidden/deleted mixtures in the disposable Alembic-upgraded database. PostgreSQL selects expected indexes for feed (`ix_writing_posts_feed`), public author (`ix_writing_posts_author`), private owner (`ix_writing_posts_owner`), and hidden queue (`ix_writing_posts_hidden`). This is bounded representative index evidence, not a latency/load guarantee or exhaustive all-endpoint query-plan review.
- `uv run pytest tests/test_writing/test_migrations.py -q`: **2 passed**, 6.69s after adding representative plan verification.
- Latest focused suite: `uv run pytest tests/test_writing/test_contracts.py tests/test_writing/test_policy.py tests/test_writing/test_migrations.py -q`: **95 passed**, 16.02s, no warnings. Includes exact shared JSON parity/boundaries, all shared privacy DTO fixtures, and representative index plans.
- Shared schema/helper interfaces unchanged; policy raw-cap restriction was relaxed to match the spec. No shared existing files or F0-owned JSON were edited.
