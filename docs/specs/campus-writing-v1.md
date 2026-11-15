# Campus Writing v1 — Product and Implementation Specification

> **Scope amendment — student-only H5 (user requested during implementation):**
> Ship one general/student writing experience, not a separate administrator view.
> The administrator console, administrator H5 routes/shortcuts and reveal dialog
> described in §§1.1, 12.2, 15.3 and the frontend parts of T20/T24 are removed
> from this implementation's requirements. F3 retains activity reflections only.
> Protected backend reporting, moderation, audit and author-reveal APIs remain:
> this amendment does not weaken server permissions, anonymity, audit-before-
> disclosure, or W01–W14. Administrator moderation remains API-accessible, not
> exposed as another H5 view. The browser walkthrough covers student authoring,
> reading, discussion, author hiding and reporting; moderation is verified by
> backend acceptance tests. This amendment takes precedence over the original
> administrator-UI descriptions below, which remain as historical context.

- **Status:** Draft implementation specification; feature not implemented by this document.
- **Baseline:** [ADR-0023](../decisions/0023-campus-writing-feature.md), accepted.
- **Prepared:** 2026-11-15.
- **Repositories:** backend `/home/chandra/Projects/CAMS`; H5 `/home/chandra/Projects/cams-h5`.
- **Execution guide:** [Parallel agent work packages](campus-writing-v1-agent-plan.md).

This document turns the ADR into a shared implementation contract. Agents must use the same states, payloads, privacy rules, and transaction rules even when working on different sections. The ADR remains authoritative for product decisions. Details explicitly called **v1 defaults** below fill gaps in the ADR; they are proposed implementation choices, not claims of previously confirmed decisions. Record a contract change here before dependent work adopts it.

## 1. Outcome and boundaries

Students can write substantial plain-text posts, publish once per UTC day, read a chronological campus feed, and discuss writing through likes and comments. A reflection can reference activities the writer actually attended. Named posts can be organized into author-owned collections. General writing may be anonymous to peers, with audited identification available to platform administrators.

### 1.1 Required for the first release

1. Draft creation, private draft recovery, editing, publishing, soft deletion, and a reliable posting-availability display.
2. Feed, post detail, public writing profiles, collections, and activity reflections.
3. General anonymous posts with privacy-safe serialization on every surface.
4. Likes, qualified reads, comments, one level of replies, and anonymous-author reply masking.
5. Reports, author comment hiding, administrator hiding/restoring, and audited author reveal.
6. Student H5 flows and a minimal usable administrator moderation console.
7. Database constraints, concurrency tests, migration verification, and a coordinated rollout.

### 1.2 Non-goals

No follows, bookmarks, search, global topic tags, uploads, images, Markdown, rich text, notifications, prompts, streaks, ranking, algorithmic recommendations, certificates, stamps, or writing-based academic/attendance credit. Collections do not enter the main feed. No separate service, search engine, feed worker, or new message queue.

### 1.3 Meaning of “public” — v1 default

Public means visible to all active, authenticated CAMS accounts, including administrators. It does not mean indexed on the open internet. There are no private groups or restricted audiences for published writing. Drafts and owner management data are private. Unauthenticated deep links pass through the existing login flow and return to the requested page.

Students and presidents have identical writing permissions. A president has no moderation or author-reveal power because of their organization role. Administrator accounts can read, report, and moderate, but cannot publish, comment, like, create collections, or contribute read counts.

## 2. Repository integration contract

The following are observations of the current source, not instructions to duplicate existing infrastructure:

| Concern | Existing integration point | Writing requirement |
|---|---|---|
| API mount | `app/main.py` mounts `app/api/routes.py` under `/api` | Paths in this document omit `/api`; register writing routers once. |
| Authentication | `app/api/dependencies/auth.py`: `get_current_user`, `get_student_profile`, `require_admin` | Use active-account DB-backed dependencies. Do not authorize moderation from organization roles or client flags. |
| Identity | `users.id` is a string; `students.id` and `activities.id` are integers | Writing `student_id` always means the internal integer PK, never the university roll-number field `Student.student_id`. |
| Database | Async SQLModel/SQLAlchemy and Alembic | Thin endpoints; domain services return Pydantic response schemas; one transaction per mutation. |
| Model discovery | `app/models/__init__.py` imported by `alembic/env.py` | Register all writing tables there; retain foreign-key-only boundaries to other domains. |
| Errors | `app/exceptions.py`, `app/api/exception_handlers.py` | Reuse CAMS exceptions and `{error,message,details}`; stable writing codes live in `details.code`. |
| Attendance | `AttendanceService.get_student_attendance_progress` | Reuse its valid-check interpretation, not its all-windows completion requirement; see §6. |
| H5 | Uni-app/Vue 3/TypeScript, `src/app/data/api/http.client.ts` | Reuse request/token refresh behavior; do not add a second HTTP client. |
| H5 routing | `src/pages.json`, `src/app/routes/app-routes.ts`, auth navigation middleware | Register protected writing routes and administrator page guards through existing mechanisms. |
| Tests | `tests/conftest.py`, `tests/database.py` | Use disposable PostgreSQL. Concurrency tests need independent connections; rollback fixtures alone cannot prove races. |

Some older architecture documentation describes Basic Auth and offset pagination. Live bearer-token dependencies and this ADR's cursor requirement take precedence for this feature. Do not change unrelated existing endpoints to cursor pagination.

### 2.1 Proposed module layout

Keep a domain boundary while matching the repository's layer-based organization:

```text
CAMS/
  app/models/writing.py                  # all nine tables and domain enums
  app/schemas/writing/                   # explicit allowlisted request/response schemas
    common.py posts.py comments.py collections.py moderation.py
  app/services/writing/
    policy.py                           # visibility, locks, normalization, shared counts
    posts.py                            # drafts, publication, edit/delete, feed/profile reads
    attendance.py                       # read-only attendance adapter
    interactions.py                     # likes and reads
    comments.py                         # comments, replies, author hiding
    collections.py
    moderation.py                       # reports, admin hiding/restoring/reveal
  app/api/dependencies/writing.py
  app/api/endpoints/writing/
    route.py                            # scoped safe error/response handling
    posts.py comments.py collections.py moderation.py
  tests/test_writing/
  alembic/versions/<revision>_campus_writing.py
cams-h5/
  src/app/data/models/writing/           # shared TypeScript contracts and response mappers
  src/app/data/api/writing/              # calls grouped by backend subdomain
  src/modules/writing/
    pages/ components/ composables/ utils/
  src/modules/writing-admin/
    pages/ components/
```

These are new paths to create during implementation. Avoid adding reverse ORM relationships to User, Student, Activity, or attendance models. Writing may read those domains through its adapter; those domains must not import writing services.

## 3. Shared vocabulary and invariants

Use these IDs in implementation tasks, tests, and review notes.

| ID | Invariant |
|---|---|
| W01 | At most one published row per real student per UTC date, including hidden/deleted/anonymous posts. |
| W02 | Publishing is atomic: post, publication timestamp/date, and validated activity links become public together. |
| W03 | A published post never returns to draft; its publication identity and original date never change. |
| W04 | Anonymous and activity-linked are mutually exclusive; both choices become immutable at publication. |
| W05 | Public anonymous content never exposes the real author's identity, including author replies. |
| W06 | Drafts are visible only to their author; ownership and role checks run on the server. |
| W07 | Every linked activity has qualifying attendance at publication. Writing grants no credit. |
| W08 | Replies have one parent, on the same post; a reply cannot itself have children. |
| W09 | Likes and reads have one fact row per actor/post; counters change only with actual fact changes. |
| W10 | Hidden/deleted content cannot be reached through public lists, joins, direct IDs, or stale collection links; owner/admin exceptions are explicit. |
| W11 | Admin identity reveal requires a reason and a successfully committed audit record before disclosure. |
| W12 | Every list uses deterministic keyset pagination; edits and counters do not reorder publication feeds. |
| W13 | Post deletion never frees a daily slot, and anonymous posts never affect public author totals. |
| W14 | Author hiding and admin hiding are independent; removing one does not override the other. |

### 3.1 States

`posts.status` is exactly `DRAFT` or `PUBLISHED`. Moderation and deletion are orthogonal timestamps, not additional publication statuses:

- Draft: `status=DRAFT`, `published_at=NULL`, `published_date=NULL`.
- Published: `status=PUBLISHED`, publication fields non-null and immutable.
- Hidden: `hidden_at` non-null; only administrators hide posts.
- Deleted: `deleted_at` non-null; author soft-deleted the post.
- No unpublish, undelete, draft moderation, or hard-delete API in v1.

```text
DRAFT --publish--> PUBLISHED
  |                    |
  +--author delete     +--author delete
                       +--admin hide <--> admin restore
```

Delete is terminal for author interactions. An administrator may inspect or reveal a previously published deleted post for moderation; restoring moderation visibility never undoes author deletion. A draft is never exposed through moderation APIs.

### 3.2 State/action matrix

| Action | Active draft | Visible published | Admin-hidden published | Author-deleted |
|---|---|---|---|---|
| Author private fetch | Yes | Yes | Yes, with status/reason | No; delete retry only |
| Author edit body | Yes, draft bounds | Yes, publication bounds | No | No |
| Author edit anonymity/activity links | Yes | No | No | No |
| Author publish | Yes | Idempotent retry | Conflict | No |
| Author delete | Yes | Yes | Yes | Idempotent retry |
| Public read/list/interact | No | Yes | No | No |
| Administrator published-content inspection | No | Yes | Yes | Yes, published only |
| Administrator hide/restore/reveal | No | Yes | Yes | Reveal/inspection only |

Repeat publish of an already visible published post returns its original owner response, even on a later day; it never consumes another slot. Admin-hidden posts cannot be republished to bypass moderation.

## 4. Text validation and configuration

### 4.1 Canonical counting algorithm

The backend is authoritative. Both clients and server implement the same fixtures:

1. Convert CRLF and CR to LF. Normalize Unicode to NFC.
2. Reject NUL and control characters other than LF and TAB. Reject Unicode format characters except ZWNJ (`U+200C`) and ZWJ (`U+200D`), which some languages and emoji need.
3. Store body with leading/trailing whitespace trimmed; preserve internal newlines and spacing. Posts have no title.
4. For **counting only**, collapse every run of Unicode `White_Space` characters to a single ASCII space and trim. Use this fixed shared set rather than differing Python/JavaScript `\s` behavior: `U+0009–000D`, `U+0020`, `U+0085`, `U+00A0`, `U+1680`, `U+2000–200A`, `U+2028–2029`, `U+202F`, `U+205F`, `U+3000`. Input rejection in step 2 still applies before counting.
5. Count Unicode code points in that counting string, excluding ZWNJ and ZWJ from the count. It is not UTF-8 bytes, UTF-16 code units, words, or grapheme clusters. Python and JS must agree (`Array.from`, not JS `.length`).
6. Check both normalized count bounds and a raw input cap. Spaces/newlines cannot inflate the count; combining marks and repeated text are not quality-scored in v1.

Do not collapse the stored body into one paragraph. Render text through escaped text bindings with `white-space: pre-wrap` and wrapping for long tokens. No `v-html`, Markdown parser, automatic embeds, or user-controlled HTML attributes. HTML-like input is literal text. Return the stored normalized text after save.

### 4.2 Defaults

| Setting | v1 default | Use |
|---|---|---|
| `WRITING_ENABLED` | `false` | Server-wide availability gate; deploy before enablement. |
| `WRITING_POST_BODY_MIN_CHARS` | 500 | Publish and published-body edits. |
| `WRITING_POST_BODY_MAX_CHARS` | 10,000 | All saved bodies. |
| `WRITING_COMMENT_MIN_CHARS` | 50 | Comments and replies. |
| `WRITING_COMMENT_MAX_CHARS` | 2,000 | v1 default filling the ADR's missing maximum. |
| Raw input caps | body 40,000; comment 8,000 code points | Reject before normalization; HTTP JSON body cap 256 KiB. |
| Collection name | 1–80 normalized code points | Case-insensitive uniqueness per author; see §7. |
| Collection description | 0–500 normalized code points | Optional plain text. |
| Report details | 0–2,000 normalized code points | Optional explanation. |
| Admin reason | 10–1,000 normalized code points | Required for reveal/hide/restore/report resolution. |
| Page size | default 20; range 1–50 | All list endpoints. |
| Read estimate | 600 counted body characters/minute | Language-neutral heuristic; not an engagement guarantee. |

Drafts may have an empty body and ignore publication minimums; maximum/raw limits always apply. No hard cap on saved draft count. `POST /posts` with `{}` creates an empty draft. All mutations reject unknown fields (including title) to catch attempts to set author, counters, timestamps, or moderation state.

Changes to length settings apply to new saves, publication, and published edits; existing posts stay readable. A published edit validates the resulting full body. Settings are returned to clients; no client hardcodes them as authority.

## 5. Publication, ownership, and daily availability

### 5.1 Publication transaction

For `POST /posts/{id}/publish`:

1. Resolve the authenticated active student's internal ID. Load their post `FOR UPDATE`. Nonexistent or another student's private post returns 404.
2. Apply the state matrix; for a draft validate resulting body, anonymity, and the distinct activity IDs (0–3).
3. Recheck attendance and activity eligibility using §6. The full set succeeds or the entire publish fails.
4. Obtain one database `clock_timestamp()` **after acquiring the post lock**, convert it to UTC, and derive `published_date`. Do not trust a client timestamp, server local date, transaction-start `now()`, or session timezone.
5. Set publication fields and flush. Let the unconditional unique constraint `(student_id,published_date)` choose the winner for competing drafts. Do not use “count then insert” as the guard.
6. Commit once and return the owner DTO with availability. On the specifically named daily uniqueness violation, roll back and return 409 `DAILY_POST_LIMIT_REACHED`; unrelated integrity failures must not be mislabeled.

Independent drafts race on the unique constraint; repeat requests to the same draft serialize on the row. Nothing external (read counts, notifications, caches) occurs before commit. Use the existing session without nesting an incompatible `session.begin()` after auth queries have already opened a transaction.

### 5.2 Daily availability response

`GET /me/writing-state` returns:

```json
{
  "server_now": "2026-11-15T00:30:00Z",
  "can_publish": false,
  "next_post_available_at": "2026-11-16T00:00:00Z",
  "limits": {
    "body_min_chars": 500,
    "body_max_chars": 10000,
    "comment_min_chars": 50,
    "comment_max_chars": 2000,
    "max_activity_links": 3
  }
}
```

When the student has not consumed today's slot, `can_publish=true` and `next_post_available_at=server_now`. Otherwise it is the next UTC midnight. The slot query includes hidden and soft-deleted rows. Publish conflicts include fresh `server_now` and `next_post_available_at` in error details. These values are advisory until the publication transaction wins.

For Asia/Shanghai, `2026-11-16T00:00:00Z` displays as **2026-11-16 08:00** local time. UI copy says “One post per UTC day” and presents the local reset date/time. It must not claim “one per local day” or add 24 hours to publication time.

### 5.3 Editing and deletion

- `PATCH` is a partial update; omitted values remain. Null is invalid for body/anonymity/activity IDs. `activity_ids=[]` clears draft links.
- Owner draft responses include `version` starting at 1. Every successful post edit or first publish increments it; no-op requests do not. All PATCH requests require `expected_version` as a positive integer. A mismatch is 409 `STALE_WRITE`, preventing lost edits between tabs.
- Published PATCH accepts only body/expected_version. Reject anonymity or activity-link fields even if their submitted values match; use 409 `PUBLISHED_METADATA_IMMUTABLE`.
- A real published body change sets `edited_at` to current UTC. Draft editing never sets the public edited marker. Publication time and feed position remain unchanged.
- DELETE is authenticated and owner-only, soft-deletes under the post lock, and returns 204. Repeated owner DELETE returns 204. It preserves publication fields, links, interactions, and slot uniqueness.
- Hidden/deleted content cannot gain interactions. Do not cascade destructive deletion into comments, read facts, or audit records.

## 6. Activity reflections and attendance contract

The ADR deliberately requires **any valid check**, while current progress logic defines **session completion** as all windows checked. These are separate concepts. A reflection must not require full session completion or stamp eligibility.

### 6.1 Eligible activity predicate

The writing attendance adapter uses a distinct/EXISTS query with this chain:

```text
attendance_checks.student_id = current student's internal ID
AND attendance_checks.is_valid = true
JOIN attendance_windows ON window_id = attendance_windows.id
JOIN activity_sessions ON attendance_windows.session_id = activity_sessions.id
JOIN activities ON activity_sessions.activity_id = activities.id
```

An eligible activity has at least one such row. Valid self-scan, volunteer-verified, and manual attendance records qualify equally if represented as a valid check. A volunteer assignment alone, registration, pending application, stamp, or certificate does not qualify. Do not require the window to still be active or the session to be complete; closed windows remain evidence.

**v1 visibility default:** for writing, an activity is readable exactly when it exists and its status is one of `PUBLISHED,ACTIVE,COMPLETED,ARCHIVED`; draft/cancelled activities are excluded even for their president. The current authenticated `GET /activities/{id}` does not apply a status restriction, so writing must implement this explicit, stricter predicate in its read-only adapter rather than assume a reusable restrictive helper already exists. Apply it to chooser rows, publication checks, nested activity summaries, and activity-reflection lists. Do not change existing activity endpoints as part of this feature. Any future activity audience restriction must also be adopted by this adapter before writing can disclose that metadata.

### 6.2 Draft and publish behavior

- `GET /me/writing-activities` supplies cursor-paginated eligible choices, one row per activity, using the same adapter as publication.
- Draft saves accept 0–3 distinct currently eligible activities. Duplicate IDs or more than three return 400. Anonymous plus nonempty links returns 400.
- Publish rechecks all links; if any fails, return 409 `ACTIVITY_NOT_ELIGIBLE` with only the submitted failing IDs, preserve the draft, and publish nothing.
- Attendance checks selected as evidence are locked `FOR SHARE` in ascending check ID during publication so concurrent invalidation cannot commit before publication's evidence check. Activity rows used for eligibility are locked `FOR SHARE` in ascending ID while checking status. Never alter attendance records from writing.
- The resulting verification means “attendance was verified when this reflection was published.” Later check invalidation does not silently delete or rewrite a published post. Admins may hide misleading content through moderation. No new attendance-invalidation worker in v1.
- Links remain immutable after publication. If an activity later becomes unreadable, omit its title/link from all writing responses and return a generic “Activity unavailable” placeholder without the activity ID. Never use stale activity metadata to bypass visibility.
- `GET /activities/{id}/posts` first enforces current activity readability, then returns visible linked posts once each. Missing/unreadable activities return 404. No attendance requirement for readers.

Activity page CTA: “Write a reflection” for eligible students; preselect the activity in a new draft. Students without a remaining slot can still save a reflection draft. No end-date restriction beyond qualifying attendance.

## 7. Persistence model

Use PostgreSQL integer PKs for new entities, UTC `TIMESTAMPTZ` for timestamps, `DATE` for `published_date`, TEXT for body fields, and explicit NOT NULL/defaults. `created_at` is immutable. Enums may use TEXT plus CHECK to avoid modifying shared enums. All FK deletion behavior is explicit; default writing references use `RESTRICT`/`NO ACTION`, preserving attribution and daily-slot facts if an account/activity hard-delete is attempted. Existing account deletion must be assessed before rollout; no implicit cascading loss of writing data.

### 7.1 `posts`

| Column | Type / default | Constraint / meaning |
|---|---|---|
| `id` | integer PK | Public post identifier; no author data encoded. |
| `student_id` | integer FK `students.id` | NOT NULL; real author for every post. |
| `body` | TEXT / empty | NOT NULL; application validation in §4. |
| `status` | TEXT / `DRAFT` | CHECK in `DRAFT,PUBLISHED`. |
| `is_anonymous` | boolean / false | NOT NULL. |
| `published_at` | timestamptz nullable | Original publication instant. |
| `published_date` | date nullable | UTC date of publication. |
| `like_count`, `read_count`, `comment_count` | integer / 0 | NOT NULL; CHECK >= 0. |
| `created_at`, `updated_at` | timestamptz | NOT NULL; updated_at changes on author edits/publish/delete only. |
| `edited_at`, `deleted_at` | timestamptz nullable | Public edit marker / soft deletion. |
| `hidden_at` | timestamptz nullable | Administrator hiding. |
| `hidden_by_admin_id` | string FK `users.id` nullable | Only populated with hidden_at. |
| `hidden_reason` | TEXT nullable | Private to admins and this post's owner. |
| `version` | integer / 1 | Author-content optimistic concurrency token; CHECK > 0. |

Required constraints:

- `uq_writing_posts_student_day UNIQUE(student_id,published_date)` **without** status/visibility/deletion predicates. PostgreSQL NULL dates allow unlimited drafts.
- CHECK draft publication fields are both NULL; published publication fields are both non-NULL.
- CHECK `published_date = (published_at AT TIME ZONE 'UTC')::date` when published.
- CHECK hidden timestamp/admin/reason are all absent or all present. Publication/deletion immutability is enforced in the service; do not accept those fields in requests.

### 7.2 Other tables

| Table | Required columns and constraints |
|---|---|
| `post_activities` | `post_id` FK posts, `activity_id` FK activities; composite PK `(post_id,activity_id)`. Max-three and anonymous exclusion enforced under post lock. |
| `post_likes` | `post_id` FK posts, `student_id` FK students, `created_at`; composite PK `(post_id,student_id)`. |
| `post_reads` | `post_id` FK posts, `reader_id` string FK users, `created_at`; composite PK `(post_id,reader_id)`. Only student-user reads inserted; reader is derived from auth. |
| `comments` | `id` PK; `post_id` FK posts; `student_id` FK students; nullable `parent_id`; `body`; `created_at`; nullable `deleted_at`, `author_hidden_at`, `admin_hidden_at`, `admin_hidden_by` (string FK users.id), `admin_hidden_reason` (TEXT). |
| `collections` | `id` PK; `student_id` FK students; `name`; `name_key`; `description` default empty; `created_at`, `updated_at`; nullable `deleted_at` for soft deletion. Unique `(student_id,name_key)`. |
| `collection_posts` | `collection_id` FK collections ON DELETE CASCADE; `post_id` FK posts; `position` integer nullable CHECK >= 0; `created_at`; composite PK `(collection_id,post_id)`. |
| `reports` | `id` PK; `reporter_id` string FK users; nullable `post_id` FK posts; nullable `comment_id` FK comments; `category`, `details`; `status` default OPEN; `created_at`; nullable `resolved_at`, `resolved_by_admin_id` (string FK users.id), `resolution`, `resolution_reason`. Report `details` is NOT NULL TEXT default empty. |
| `admin_audit_log` | `id` PK; `admin_id` string FK users; `action`; `target_type`; integer `target_id`; `reason`; `created_at`. Append-only through application; no update/delete route. |

Additional rules:

- Comments: unique `(id,post_id)` supports composite FK `(parent_id,post_id) -> comments(id,post_id)`; CHECK `parent_id IS NULL OR parent_id <> id`. Service enforces depth under locks. Preserve rows after author deletion so replies retain ancestry.
- Comment admin-hidden timestamp/actor/reason must be present together. `author_hidden_at` records post-owner hiding and cannot be cleared by an admin restore operation.
- Reports: exactly one target FK non-null, CHECK category in `SPAM,HARASSMENT,INAPPROPRIATE,OTHER`, status in `OPEN,RESOLVED`. Partial unique indexes `(reporter_id,post_id)` where post_id non-null and `(reporter_id,comment_id)` where comment_id non-null. One lifetime report per reporter/target; duplicates return the existing receipt.
- Resolved reports require all resolution fields; resolution is `ACTION_TAKEN` or `NO_ACTION`. Open reports have none. Resolution does not itself change target visibility.
- Audit actions: `REVEAL_POST_AUTHOR`, `HIDE_POST`, `RESTORE_POST`, `HIDE_COMMENT`, `RESTORE_COMMENT`, `RESOLVE_REPORT`. Target types are `POST,COMMENT,REPORT`. Generic target IDs are intentionally retained across soft deletion; no draft content or author identity is stored in reason/error fields automatically.
- Collections: derive `name_key` by NFC, whitespace collapsing/trim, then Unicode casefold. Use the backend-returned name; frontend does not implement uniqueness. Only the author's own published non-anonymous posts may be members, including temporarily admin-hidden posts. Membership is never permission to display a hidden/deleted post.

### 7.3 Indexes

Create indexes for the actual keyset queries, not just timestamp-only scans:

- Visible feed: `(published_at DESC,id DESC)` partial where `status='PUBLISHED' AND deleted_at IS NULL AND hidden_at IS NULL`.
- Public author posts: `(student_id,published_at DESC,id DESC)` partial with the same visibility conditions and `is_anonymous=false`.
- Private owner posts: `(student_id,created_at DESC,id DESC)`; status filter can be applied without changing stable ordering.
- Activity lookup: `post_activities(activity_id,post_id)`.
- Comments/replies: `(post_id,parent_id,created_at ASC,id ASC)`; include tombstone roots as described in §10.
- Collections: `(student_id,created_at DESC,id DESC)`; membership ordering `(collection_id,position ASC NULLS LAST,post_id ASC)`.
- Moderation queues: `reports(status,created_at DESC,id DESC)` and `posts(hidden_at DESC,id DESC)` for hidden published posts.
- Audit log: `(created_at DESC,id DESC)` and `(target_type,target_id,created_at DESC,id DESC)`.

Do not add a redundant index identical to a PK or unique index. Verify plans with representative campus-sized data during implementation.

## 8. Response, privacy, and pagination contracts

### 8.1 Public and private schemas

All JSON uses snake_case. IDs are JSON integers except user IDs, which never appear in public writing responses. UTC timestamps are RFC3339 with `Z`; nullable fields are present with null. Counts are integers. Schema names below are normative; services must build them explicitly rather than serializing raw ORM relationships.

```text
AuthorSummary = { student_id: int, name: string }
ActivitySummary = { activity_id: int, title: string, unavailable: false }
                | { activity_id: null, title: "Activity unavailable", unavailable: true }
PostViewer = { has_liked: bool, can_edit: bool, can_delete: bool,
               can_hide_comments: bool }
PublicPostSummary = {
  id, excerpt, body_char_count, is_anonymous,
  author: AuthorSummary | null, activities: ActivitySummary[],
  published_at, edited_at: timestamp | null,
  like_count, read_count, comment_count, viewer: PostViewer
}
PublicPostDetail = PublicPostSummary + { body, read_threshold_seconds: int }
OwnerPostDetail = {
  id, body, body_char_count, status, is_anonymous,
  activity_ids: int[], activities: ActivitySummary[],
  created_at, updated_at, published_at: timestamp | null,
  edited_at: timestamp | null, hidden_at: timestamp | null,
  hidden_reason: string | null, version,
  like_count, read_count, comment_count,
  can_publish: bool, next_post_available_at: timestamp
}
CommentResponse = {
  id, post_id, parent_id: int | null, body: string | null,
  author: AuthorSummary | null,
  author_label: "STUDENT" | "AUTHOR" | "UNAVAILABLE",
  is_post_author: bool, created_at,
  unavailable: bool, reply_count: int,
  viewer: { can_delete: bool, can_hide: bool, can_restore: bool }
}
CollectionResponse = {
  id, name, description, author: AuthorSummary,
  visible_post_count, created_at, updated_at
}
Page<T> = { items: T[], next_cursor: string | null, has_more: bool }
```

`OwnerPostDetail.can_publish` is true only for an active draft with a free slot; minimum validation still runs at publish. `next_post_available_at` is student-wide. Private owner lists return this full shape in v1, allowing draft recovery without overloading public schemas. Never embed a real author object in an anonymous public DTO, even for the owner or an admin.

Excerpts use the first 240 code points of counted display text and do not include hidden metadata. `body_char_count` follows §4. Anonymous general posts have `activities=[]` and `author=null`. `viewer` permissions describe only the current caller; responses are never shared-cacheable and do not expose somebody else's ownership. Named author summaries omit email, phone, roll number, department, year, and user ID.

`GET /students/{student_id}/writing-profile` returns `{author, published_post_count, collection_count}`. Post count uses visible named published posts only; collection count includes the author's public collections, including empty ones. No totals that include anonymous posts. Do not add writing statistics to a general student response outside this feature.

### 8.2 Public visibility policy

`is_publicly_visible(post)` means PUBLISHED, no hidden_at, no deleted_at. Every feed, detail, activity join, collection query, public profile, counter/statistic query, and comment/interaction mutation uses this policy. Parent resource visibility is checked before child existence is revealed.

- Another person's draft, hidden/deleted post, missing post, or unreadable child returns the same 404 `RESOURCE_NOT_FOUND` shape. Do not return a title, author, moderation reason, or different existence hint.
- Owner management uses `/me/posts` and `/me/posts/{id}`. This is how the author sees an admin-hidden post and its reason. Public GET still returns 404 to the owner.
- Admin inspection uses dedicated endpoints in §12. The author remains masked there unless explicitly revealed.
- Public profile queries always filter anonymity in SQL; do not fetch everything and filter after pagination.
- Privacy rules apply to comment responses, report receipts, nested activity/collection data, error details, cursor payloads, logs, and client persistence. Never emit ORM reprs of anonymous authors.
- Add `Cache-Control: private, no-store` to writing API responses. Do not put anonymous-to-author mappings in analytics, error reporting, browser local storage, or shared query caches. Clear in-memory writing state on logout/account switch.

### 8.3 Anonymous author replies

Ordinary comments and replies are named. The confirmed exception is a reply by an anonymous post's real author on that post:

```json
{
  "author": null,
  "author_label": "AUTHOR",
  "is_post_author": true,
  "unavailable": false
}
```

Apply this on creation, lists, direct moderation inspection, and public responses viewed by administrators. Never include the hidden student's ID elsewhere in the comment DTO. Other students' replies on that anonymous post remain named. Named-post authors' replies retain their name and `is_post_author=true`.

**v1 default:** the anonymous post's author cannot create a top-level comment on that post; return 400 `ANONYMOUS_AUTHOR_REPLY_ONLY` and guide them to edit the post or reply to a reader. This preserves the ADR's narrow reply exception without a top-level identity leak. It does not restrict their named participation on other posts.

### 8.4 Cursor protocol

All list endpoints accept `limit` and optional opaque `cursor`. Return `limit+1` rows internally to determine has_more, then emit at most limit. End pages use `next_cursor=null,has_more=false`. No offset, page number, or total count in list payloads.

| List | Stable ordering/key |
|---|---|
| Feed, student posts, activity posts | `(published_at DESC,id DESC)` |
| My posts | `(created_at DESC,id DESC)`; optional status `DRAFT`/`PUBLISHED` filter |
| Top-level comments, replies | `(created_at ASC,id ASC)` |
| Public/private collections | `(created_at DESC,id DESC)` |
| Collection posts | `(position ASC NULLS LAST,post_id ASC)` |
| Eligible activities | `activity_id DESC` |
| Reports, audit log | `(created_at DESC,id DESC)` |
| Hidden posts | `(hidden_at DESC,id DESC)` |

Use base64url JSON `{v:1,key:{...}}`; `v` is a constant protocol version, and `key` contains only ordering keys. Feed cursor keys contain **only published_at and post_id**, never an author/user ID or anonymity flag. Validate field types, timestamp timezone, positive IDs, version, and length (max 2,048 bytes); malformed cursors return 400 `INVALID_CURSOR`. A cursor is a position, never authorization; tampering can only move the current query's boundary. Always reapply permissions and filters. Do not reuse a cursor after changing endpoint/filter.

For descending pairs query `key < cursor_key`; for ascending pairs query `key > cursor_key`. Handle NULL collection positions explicitly with a null-group key so unpositioned rows cannot be skipped. Newer feed inserts appear after refresh, without duplicating older rows during continued paging. Deleted rows can shorten pages. Membership reorder changes invalidate the client's current collection pagination; reset it after an owner reorder. Cross-request snapshot consistency during arbitrary concurrent reordering is not promised in v1.

## 9. Likes and qualified reads

### 9.1 Likes

`POST /posts/{id}/likes` sets a like; `DELETE` removes it. Both return `{post_id,has_liked,like_count}` and are idempotent. Students may like their own visible post (v1 default). Never expose liker identities or a liker-list endpoint.

Under a locked visible post, insert with `ON CONFLICT DO NOTHING RETURNING` or delete with `RETURNING`. Increment/decrement only when a fact row changed, using SQL arithmetic in the same transaction. Never perform a Python read-modify-write counter update. A repeated unlike cannot make the counter negative.

### 9.2 Qualified read timer

Detail response computes:

```text
estimated_seconds = body_char_count / 600 * 60
read_threshold_seconds = ceil(clamp(estimated_seconds * 0.30, 10, 30))
```

The H5 timer starts only after a successful visible post detail renders. Count only elapsed foreground time while the detail page is the active route and the browser document is visible. Pause for `visibilitychange`, uni-app page hide, navigation, and component unmount; resume without counting the gap. Use a monotonic elapsed clock; do not rely on interval tick counts or wall-clock changes. Reset accumulated time when the post ID changes. A body edit refetch starts a fresh timer.

At threshold, send `POST /posts/{id}/reads` with `{}`. The server derives reader identity from auth, ignores the author's own reads, and inserts one fact per reader/post with `ON CONFLICT DO NOTHING`. Increment only after insertion, in the same transaction. Response: `{post_id,counted:bool,read_count}`; duplicates/self-reads return counted=false. Admin calls return counted=false without a fact row.

No list, detail GET, preview, prefetch, admin inspection, or backend serializer creates a read. Retry a failed read only while that post remains active/visible; clear pending timers on account switch. There is no signed timer token or authoritative server duration check in v1; the ADR accepts that this vanity metric can be faked.

## 10. Comments, replies, and author controls

### 10.1 Creation and lists

`POST /posts/{id}/comments` takes `{body,parent_id?}` and returns CommentResponse (201). Omitted/null parent means top-level. Both comment kinds use the same length rules. No comment editing in v1 (v1 default filling an unspecified feature); authors can delete and submit a corrected comment.

Creation locks the post, verifies visibility, then if replying locks and checks the parent (reload locked rows with fresh values rather than relying on a previously loaded ORM identity-map snapshot):

- Parent exists on this post, has no parent, and is currently visible.
- A parent from another post is 404; a parent that is already a reply returns 400 `REPLY_DEPTH_EXCEEDED`.
- Hidden/deleted root rejects new replies with 409 `COMMENT_UNAVAILABLE`; existing visible replies remain readable.
- Post owner cannot post a top-level comment on their own anonymous post (§8.3).

`GET /posts/{id}/comments` lists root comments only. `GET /posts/{id}/comments/{comment_id}/replies` lists direct replies of a root, never grandchildren. `reply_count` is visible direct replies, or 0 on a reply. All list pages use §8.4, not a giant nested response.

### 10.2 Delete and hide semantics

- A comment's student author may soft-delete it; no restoration API for deletion.
- The post author may set/clear `author_hidden_at` on any comment or reply on that post. They cannot admin-hide content.
- An admin may set/clear only `admin_hidden_at`, with reason and audit. They cannot clear author deletion or author hiding.
- Effective visible comment: not deleted, not author-hidden, not admin-hidden, on a publicly visible post.
- A hidden/deleted **root with visible replies** remains in the root list as a tombstone: body=null, author=null, author_label=UNAVAILABLE, is_post_author=false, unavailable=true, and visible reply_count. Original root ID and created_at remain for ordering/thread context. Do not leak the hidden body or identity.
- Hidden/deleted roots with no visible replies are omitted. Hidden/deleted replies are omitted. Direct reply listing for a tombstone root is allowed if it has visible replies; no new replies to it.
- Owner controls for an author-hidden comment need a private list: `GET /me/posts/{id}/hidden-comments`, returning full CommentResponse for author-hidden, non-deleted, non-admin-hidden comments, plus `author_hidden_at`. Mask anonymous author replies there too. Admin-hidden comments are absent; only admins inspect them.
- `comment_count` counts all effectively visible comments and replies; tombstones do not count. Hiding a root decrements by one, not by its still-visible replies.

Every create/delete/hide/restore recomputes the affected comment's before/after effective visibility under the post lock and changes the count by -1/0/+1 accordingly. Setting a second hiding flag on an already invisible row changes no count. Restoring one flag while another remains changes no count. Repeated operations are idempotent.

## 11. Collections and public writing profiles

Collections are public lists owned by a student; they are not bookmarks. The management page is under My Writing. Public profile entry is the named author on a post/comment; no campus-wide student directory is added.

- Create/rename/update description; enforce normalized per-author uniqueness. Duplicate name returns 409 `COLLECTION_NAME_EXISTS`.
- Add only your own published non-anonymous post. Reject another author's post with 404 and your anonymous/draft post with 400 `COLLECTION_POST_NOT_ALLOWED`. An admin-hidden post can retain membership but cannot be newly added until visible.
- `PUT /collections/{id}/posts/{post_id}` with `{position:int|null}` creates or updates membership idempotently. Omitted position is null. Position ties use post_id; no requirement for contiguous positions. Reject null body, negative position, or unknown fields.
- `DELETE /collections/{id}/posts/{post_id}` removes membership idempotently (204). Public GET for collection posts filters visibility before pagination and count.
- Collection DELETE sets `collections.deleted_at` (204, repeat by the same owner 204); retain membership rows and leave posts unchanged. This preserves owner-scoped idempotent deletion. All ordinary collection queries exclude deleted collections.
- Public collection detail returns 404 for a deleted collection. Empty active collections remain public with count 0.
- Public profile never lists anonymous posts or includes their counts. Owner collection responses do not override post visibility rules.

There is no collection restore route. `collection_posts` cascade is only for a future physical collection purge, not the v1 soft-delete action. A deleted collection retains its name reservation in v1; rename an active collection instead of relying on delete/recreate with the same name.

## 12. Reports, moderation, and audited identification

### 12.1 Reports

Any active authenticated account can report a currently visible post/comment (including a visible reply under a tombstone root). Reporting a tombstone's removed body is rejected. Request: `{category,details?}`. Successful first and duplicate reports return 200 `{report_id,status}`; a duplicate returns the original receipt and does not reset resolution or overwrite its explanation. Receipt contains no target author or other reporters.

Reports do not automatically hide content. No public report counts. Queue default is OPEN, newest first; admins may filter `status=OPEN|RESOLVED`. Reporter identity is not returned in the queue in v1; its FK exists for deduplication and abuse investigation outside this UI. Resolving a report requires `{resolution,reason}` and creates an audit row. It never hides/restores the target implicitly; use the separate visibility action.

### 12.2 Administrator console — required UI

Provide H5 protected pages under `src/modules/writing-admin/`:

- Reports queue with status filter, pagination, empty/loading/error states.
- Report detail with target content inspection, existing moderation flags, reason input, hide/restore action, and resolution action.
- Hidden-post queue for finding/restoring posts after their reports have been resolved.
- Audit log list, filterable by target type/ID. Show actor, action, reason, and UTC/local timestamp.
- Deliberate “Reveal author” action with reason; never automatic on page load. Show revealed identity only in component memory, clear on close/navigation/logout, and do not add it to the public post model.

Use `require_admin` on every server endpoint. Client guards improve navigation only. Add an admin-only shortcut on the existing Me page based on server `user_type`; do not make student/president role detection grant administrator rights. Verify existing auth-store handling of administrator accounts as part of integration; there is no assumed existing admin console to reuse.

### 12.3 Moderation and reveal transactions

Admin hide/restore takes `{reason}` and operates on published content. Post hide blocks every public child interaction; post restore exposes only nondeleted content. A hidden comment's before/after effective visibility controls comment_count; no bulk child hiding is performed when hiding a post. Counts remain stored and return unchanged if the post is restored.

Admin post/comment inspection returns `{content,moderation}` where `content` uses the public privacy projection (full body included even when hidden/deleted for inspection) and `moderation` contains relevant flags/reasons and allowed actions. It may identify an ordinary named comment author, but must mask anonymous post authors and their replies. Admins never inspect drafts.

`POST /admin/posts/{id}/reveal-author`:

1. Authorize active platform admin and validate reason; locate a previously published post, including hidden/deleted ones.
2. Append `admin_audit_log(REVEAL_POST_AUTHOR,POST,id,reason)`.
3. Commit the audit transaction successfully. Only then construct/send `{post_id,author:{student_id,user_id,name},audit_id,revealed_at}`.
4. On audit insertion/commit failure, fail without identity. Never fall back to unaudited disclosure or put identity in error details/logs.

Reason is required even for a named post so the endpoint has one consistent privileged contract. Each successful reveal request writes a fresh audit event, including retries. Admin inspection and report queries never return a backdoor real `student_id`. Revealing an anonymous author's reply uses its parent post's reveal action, not a separate unaudited comment identity API.

Successful hide/restore/resolve state changes and their audit rows commit together. Repeated hide/restore calls with the target already in that state return current state and do not add a duplicate state-change audit. Repeat resolution with the same resolution returns current receipt; a different resolution on a resolved report returns 409 `REPORT_ALREADY_RESOLVED`. Reveal is intentionally not deduplicated.

## 13. Complete HTTP API inventory

All routes start with `/api`. All require an active authenticated account. **R** = any active account; **S** = student; **O** = owning student; **A** = platform admin. Unless otherwise stated, success is 200. All lists accept `limit,cursor`. Routes are owned by the work package in parentheses; endpoint modules can expose separate routers for `/me`, `/students`, and `/activities` without editing those domains' service files.

### 13.1 Posts and reflection discovery (B1)

| Method / path | Auth | Request / result |
|---|---|---|
| `GET /writing/config` | R | `{enabled,limits,read_chars_per_minute:600}`; remains available while disabled. |
| `GET /me/writing-state` | S | §5.2. |
| `GET /me/writing-activities` | S | Page of `{activity_id,title}` using eligible-activity ordering. |
| `POST /posts` | S | `{body?,is_anonymous?,activity_ids?}` → 201 OwnerPostDetail. |
| `PATCH /posts/{id}` | O | §5.3 + expected_version → OwnerPostDetail. |
| `POST /posts/{id}/publish` | O | `{expected_version}` → OwnerPostDetail; stale draft version is 409; an already-published retry returns existing result per §3.2. |
| `DELETE /posts/{id}` | O | 204. |
| `GET /posts` | R | Page<PublicPostSummary>; chronological visible feed. |
| `GET /posts/{id}` | R | PublicPostDetail, never an owner/admin identity override. |
| `GET /me/posts` | S | Page<OwnerPostDetail>; optional status filter; excludes deleted. |
| `GET /me/posts/{id}` | O | OwnerPostDetail; drafts and hidden posts included, deleted excluded. |
| `GET /students/{student_id}/writing-profile` | R | Public author summary/totals (§8.1). |
| `GET /students/{student_id}/posts` | R | Page<PublicPostSummary>; named only. |
| `GET /activities/{activity_id}/posts` | R | Page<PublicPostSummary>; readable activity first. |

### 13.2 Interactions and discussion (B2)

| Method / path | Auth | Request / result |
|---|---|---|
| `POST /posts/{id}/likes` | S | `{}` → `{post_id,has_liked,like_count}`. |
| `DELETE /posts/{id}/likes` | S | Same response, idempotent. |
| `POST /posts/{id}/reads` | R | `{}` → `{post_id,counted,read_count}`. |
| `GET /posts/{id}/comments` | R | Page<CommentResponse>, roots/tombstones only. |
| `GET /posts/{id}/comments/{comment_id}/replies` | R | Page<CommentResponse>, root required. |
| `POST /posts/{id}/comments` | S | `{body,parent_id?}` → 201 CommentResponse. |
| `DELETE /posts/{id}/comments/{comment_id}` | S (comment owner) | 204; preserve root ancestry. |
| `PUT /posts/{id}/comments/{comment_id}/author-hide` | O (post owner) | `{}` → `{comment_id,author_hidden:true,comment_count}`. |
| `DELETE /posts/{id}/comments/{comment_id}/author-hide` | O (post owner) | `{comment_id,author_hidden:false,comment_count}`. |
| `GET /me/posts/{id}/hidden-comments` | O | Page of privately restorable author-hidden comments (§10.2), `(created_at ASC,id ASC)`. |

### 13.3 Collections (B3)

| Method / path | Auth | Request / result |
|---|---|---|
| `POST /collections` | S | `{name,description?}` → 201 CollectionResponse. |
| `PATCH /collections/{id}` | O | `{name?,description?}` → CollectionResponse. |
| `DELETE /collections/{id}` | O | 204. |
| `GET /me/collections` | S | Page<CollectionResponse>. |
| `GET /students/{student_id}/collections` | R | Page<CollectionResponse>. |
| `GET /collections/{id}` | R | CollectionResponse. |
| `GET /collections/{id}/posts` | R | Page<PublicPostSummary>, membership order. |
| `PUT /collections/{id}/posts/{post_id}` | O | `{position?:int|null}` → `{collection_id,post_id,position}`. |
| `DELETE /collections/{id}/posts/{post_id}` | O | 204. |

### 13.4 Moderation (B4)

| Method / path | Auth | Request / result |
|---|---|---|
| `POST /posts/{id}/reports` | R | `{category,details?}` → report receipt. |
| `POST /posts/{id}/comments/{comment_id}/reports` | R | Same, validates post/comment visibility. |
| `GET /admin/writing/reports` | A | Page<ReportSummary>; status filter; no real anonymous authors. |
| `GET /admin/writing/reports/{report_id}` | A | Report fields plus masked target inspection. |
| `POST /admin/writing/reports/{report_id}/resolve` | A | `{resolution,reason}` → report receipt plus resolution. |
| `GET /admin/writing/hidden-posts` | A | Page of masked published post inspections; hidden_at ordering; excludes author-deleted. |
| `GET /admin/posts/{id}` | A | Masked published post inspection, including deleted/hidden. |
| `POST /admin/posts/{id}/hide` | A | `{reason}` → `{post_id,hidden,hidden_at}`. |
| `POST /admin/posts/{id}/restore` | A | Same result; cannot undo author deletion. |
| `GET /admin/posts/{id}/comments/{comment_id}` | A | Masked comment inspection, including deleted/hidden. |
| `POST /admin/posts/{id}/comments/{comment_id}/hide` | A | `{reason}` → `{comment_id,admin_hidden,comment_count}`. |
| `POST /admin/posts/{id}/comments/{comment_id}/restore` | A | Same result; other flags still apply. |
| `POST /admin/posts/{id}/reveal-author` | A | `{reason}` → privileged response in §12.3. |
| `GET /admin/writing/audit-log` | A | Page of audit rows; optional target_type + target_id must be supplied together. |

Before C1's handoff, materialize exact `ReportSummary`, report detail, admin inspection, config/limits, and hide response schemas and fixtures in `app/schemas/writing/`; descriptions here are not permission for B4/F3 to invent additional identity fields. ReportSummary contains `{id,category,details,status,target:{type,id,post_id},created_at,resolved_at,resolution,resolution_reason}`; report detail adds only `inspection` and `resolved_by_admin_id`. Draft targets are impossible.

### 13.5 Error contract

Use CAMS domain exceptions with no global rewrite of existing errors:

```json
{
  "error": "Conflict Error",
  "message": "You have already published a post in this UTC day.",
  "details": {
    "code": "DAILY_POST_LIMIT_REACHED",
    "next_post_available_at": "2026-11-16T00:00:00Z",
    "server_now": "2026-11-15T00:30:00Z"
  }
}
```

The `error` label follows the existing handler (e.g. `Conflict Error`); clients branch on status and details.code, never English message text. Business errors:

| Status | Codes / condition |
|---|---|
| 400 | `TEXT_TOO_SHORT`, `TEXT_TOO_LONG`, `INVALID_TEXT`, `INVALID_ACTIVITY_LINKS`, `ANONYMOUS_ACTIVITY_CONFLICT`, `ANONYMOUS_AUTHOR_REPLY_ONLY`, `REPLY_DEPTH_EXCEEDED`, `COLLECTION_POST_NOT_ALLOWED`, `INVALID_CURSOR`, `INVALID_FILTER`. |
| 401 | Existing authentication failure; preserve token-refresh behavior. |
| 403 | `WRITING_ROLE_REQUIRED`, `ADMIN_REQUIRED`; existing auth dependencies may retain their current HTTPException shape. |
| 404 | `RESOURCE_NOT_FOUND`; includes other owners' drafts and invisible resources. |
| 409 | `DAILY_POST_LIMIT_REACHED`, `STALE_WRITE`, `PUBLISHED_METADATA_IMMUTABLE`, `ACTIVITY_NOT_ELIGIBLE`, `POST_NOT_EDITABLE`, `COMMENT_UNAVAILABLE`, `COLLECTION_NAME_EXISTS`, `REPORT_ALREADY_RESOLVED`. |
| 422 | FastAPI-style `detail` list for malformed request/type/unknown-field validation; redact input/context per the writing boundary below. |
| 500 | `WRITING_INTERNAL_ERROR`; sanitized writing-boundary failure, with no raw SQL, parameters, or identity. |
| 503 | `WRITING_DISABLED`; no sensitive content returned. |

Length errors may include field, normalized_length, min, max. Never echo body text or anonymous author identity in errors. Unknown database errors remain server failures; do not expose raw constraint/SQL parameters. The existing global database handler logs the exception and may return database details in DEBUG, so C1 must supply a **writing-scoped route error boundary** in `app/api/endpoints/writing/route.py`: sanitize DBAPI failures to 500 `WRITING_INTERNAL_ERROR`, redact exception SQL/parameters from writing logs, and preserve existing handling for expected domain/auth errors. Sanitize writing RequestValidationError responses to 422 without submitted `input` values or sensitive context; keep the usual `detail` list of field locations/types/messages. This scope includes auth/DB work invoked by writing routes. Do not change global error behavior for other domains. `GET /writing/config` and admin moderation remain available while writing is disabled; all student/public writing operations return 503 while disabled, so the rollout switch can stop new interactions without removing moderation access.

## 14. Transaction, locking, and counter contract

All mutating feature services share these rules; no agent invents its own lock order:

1. Lock relevant **posts in ascending ID**, then collections (if needed) in ascending ID, then comments (root before reply), then reports. Publication may acquire shared activity/evidence locks after its post lock as specified in §6; writing never waits for a different post after acquiring those locks.
2. Standalone collection metadata/delete operations lock only the collection; membership operations lock post then collection. A report resolution can lock only the report because it does not alter target state; target moderation is a separate transaction.
3. Never issue an earlier lock on a comment/report and later try to acquire its post. Locate target IDs first without a lock, then reload/check under the required locks.
4. All interaction creation/deletion and hide/restore operations recheck visibility and authorization after acquiring the post lock. A concurrent post hide/delete either wins before the interaction (interaction fails), or happens after a complete interaction (then content becomes inaccessible).
5. Shared `policy.py` owns SQL visibility predicates, `lock_post`, `apply_comment_visibility_delta`, anonymous-safe author/comment projections, a public-post summary projection from explicitly loaded scalar data, normalization, and cursor helpers. Other services call these helpers; they do not edit policy.py independently.
6. Update counters with SQL arithmetic in the same transaction as fact changes. Locking serializes likes/reads/comments per post in v1; acceptable for campus scale. No Redis source of truth or eventual background counter writes.
7. `like_count = COUNT(post_likes)`, `read_count = COUNT(post_reads)`, `comment_count = COUNT(effectively visible comments)`. These are invariant even while the post is hidden/deleted. Public endpoints cannot see the containing hidden/deleted post.
8. Build response schemas from known scalars/explicitly loaded projections. Avoid lazy-load errors and N+1 author/activity/reply-count fetches; batch join/select for a page.
9. Provide a read-only counter reconciliation query and a documented maintenance procedure. Any actual repair is an explicit admin/ops action with a transaction, not a write on normal GET requests.

No external mail, credit issuance, attendance mutation, or user notification is part of these transactions. A database failure rolls back both the fact and counter/audit change. Tests must use at least two independent sessions for real contention.

## 15. H5 experience and component boundaries

Use the existing visual vocabulary and responsive uni-app components. This is a functional spec; agents should reuse present typography/cards/forms rather than introduce a new design system.

### 15.1 Feed and post detail (F1)

- Add a reachable Writing entry in existing student navigation; retain Activities/Me/president flows. Integration owner edits shared navigation files once.
- Feed: heading, Write button, chronological cards, named author or Anonymous label, excerpt, local publication time, edited marker, visible activity chips, public likes/reads/comment counts. Collections never appear as feed cards.
- Provide first-load skeleton, empty state explaining the format, failed-load retry, pull refresh, load-more/end states. Deduplicate appended IDs; prevent overlapping load-more requests and ignore stale responses after filter/navigation changes.
- Detail: escaped body, author identity only when supplied, publication/edited time, readable activity links, counters, report action, owner edit/delete controls from viewer permissions. No anonymous author avatar initials, profile link, or cached author fallback.
- A 404 replaces the page with “This post is unavailable”; remove stale body and stop timers. Don't display a previously cached post behind the error.
- Likes use one in-flight request per post and reconcile to the server's response. On failure restore prior state and show retry feedback. Counts on feed cards update from returned detail interactions without fabricating totals.
- Comments: separate root/reply pagination; Reply only on a visible root; length counter; named identity reminder, or “Your reply will appear as Author” for the anonymous writer. Never offer reply-to-reply.
- Author comment hiding uses a small management sheet and private hidden-comment list. Show tombstones with “Comment unavailable” and retained visible replies. Delete/report/hide actions require clear target labels.
- Post deletion has a confirmation describing that today's posting slot is not restored. This UI confirmation is part of user interaction design, not permission for the implementation agent to stop work.
- Public profile page shows only named posts and collections; collection detail lists visible posts in owner order.

### 15.2 Editor and My Writing (F2)

- My Writing has Drafts and Published filters. Published includes own anonymous and admin-hidden posts with clear labels; hidden posts show reason and no edit/publish action. Public profiles never reuse this private list.
- Editor uses a multiline plain-text body, normalized live character counters, activity chooser (up to three), and anonymity toggle for general posts. No title input or image toolbar/formatting controls.
- When choosing anonymous, display exactly: **“Other students can't see who you are. Administrators of this platform can identify authors if rules are broken.”**
- Adding activity links requires turning anonymity off explicitly in the UI; never silently publish with a different identity. Anonymous toggle is disabled until all links are removed.
- Published editor hides/locks anonymity and activity fields; sends only body/expected_version.
- Explicit Save Draft is required. Debounced server autosave is optional only if it uses expected_version and displays Saving/Saved/Failed honestly; it must not create multiple drafts per open editor. Do not persist private/anonymous draft bodies in localStorage in v1.
- Keep unsaved edits in component memory on recoverable errors. Prompt on leaving with dirty unsaved content. A 409 stale version offers reload with clear notice; never silently overwrite the server copy. On session expiration, avoid cross-account draft recovery.
- Publish flow shows a named/anonymous preview, activity links, slot/reset information, then a Publish action. Disable while in flight; server is final authority. On an uncertain network result, fetch the same private post to determine whether it published before retrying; never create a new post as a retry.
- A daily-limit conflict keeps the draft open and shows local `next_post_available_at`; saving remains available.
- Collections manager supports create/rename/description/delete, add/remove eligible own posts, and position-based ordering; refresh/reset pagination after membership reorder. Empty and hidden-member cases follow §11.

### 15.3 Reflection and administrator surfaces (F3)

- Activity detail has a Reflections section with a small first page and a View All link, plus eligibility-aware Write a reflection CTA. The preview and View All page fetch the same feed contract; never increment reads on cards.
- Use the dedicated writing-activities endpoint for editor eligibility, not registration status or completed-session flags. A reflected activity's unavailability placeholder is not clickable.
- Implement the administrator console in §12.2, including hidden-post recovery and audit review. Admin controls render only after server-verified role hydration; a 403 clears the privileged page state.
- Keep reveal results local to the reveal dialog. Copying identity to analytics, URLs, console logs, or general post stores is prohibited.

### 15.4 Accessibility, time, and lifecycle

All actions need accessible labels, keyboard focus, pending/disabled states, and readable error text. Plain-text body wraps without horizontal overflow. Show dates in client-local time using UTC input; countdowns use server_now to reduce local clock skew and refresh writing-state at reset. Cancel timers/listeners when pages hide/unmount. Retain scroll position on detail return and reset it on a new feed refresh. Minimum functional target is H5; do not claim mini-program timer verification from H5-only testing.

## 16. Acceptance and verification matrix

Each package owns tests for its invariants; Q1 owns cross-package acceptance. A row is done only with an assertion on responses **and** relevant database effects. No production credentials or deployed database are used for tests.

| Test ID | Scenario and required result | Owner |
|---|---|---|
| T01 | Empty/short draft saves; same draft fails publish until body minimum; trim/collapse cannot pad to minimum; raw/max limits enforced. | C1/B1 |
| T02 | Python/JS fixtures cover CJK, emoji, CRLF, Unicode whitespace, NFC, ZWJ, forbidden controls, literal HTML, and min/max boundaries identically. | C1/F0 |
| T03 | Two independent drafts publish concurrently for the same student/day: one success, one 409, exactly one published row. | B1/Q1 |
| T04 | Same draft concurrent/repeated publish returns one publication/slot; old draft version conflicts before publish, later successful-publish retry stays idempotent. | B1 |
| T05 | Named vs anonymous drafts compete for the same slot; delete/hide retains it; UTC rollover permits a new post with correct next availability. | B1/Q1 |
| T06 | Published metadata cannot change; body edit sets marker without moving feed order; stale PATCH cannot overwrite. | B1 |
| T07 | Other owner cannot fetch/edit/delete private draft; admin cannot post/comment/like; president cannot reveal/moderate. | All/Q1 |
| T08 | Anonymous post/reply author absent across every public/list/admin inspection/error schema; only audited reveal discloses. Include own top-level comment rejection. | All/Q1 |
| T09 | Public profile, collection, count, and cursor never correlate anonymous posts to their author; own private list does include them. | B1/B3/Q1 |
| T10 | One valid attendance check qualifies even with an incomplete multi-window session; invalid checks/registration-only/volunteer-role-only do not. | B1 |
| T11 | Max-three, duplicate, non-attended, anonymous-linked, and concurrently invalidated evidence cases reject atomically; publish rechecks stale draft links. | B1/Q1 |
| T12 | Feed cursor handles timestamp ties, insertions, deletes, malformed cursor, and permission rechecks; all other lists cover tie-breaking/terminal pages. | Each API owner |
| T13 | Concurrent duplicate likes/unlikes and reads insert at most one fact and keep exact nonnegative counters; self/admin reads ignored. | B2/Q1 |
| T14 | GET/detail/feed never change reads; timer counts foreground elapsed time only and stops on hide/navigation/logout; retry is deduplicated by DB. | B2/F1 |
| T15 | Cross-post parent and reply-to-reply fail; hidden/deleted parent cannot gain replies; root tombstone retains visible children without body/identity. | B2 |
| T16 | Author hide + admin hide + restores + delete in varied orders preserve all flags and exact comment_count. Concurrency with post hide/delete is serialized. | B2/B4/Q1 |
| T17 | Collection ownership, normalized duplicate names, ineligible membership, positions/NULL positions, soft deletion, hidden-member filtering, and repeated removal behave as specified. | B3 |
| T18 | Duplicate reports remain one lifetime row/receipt; status filtering paginates; resolving does not change target visibility. | B4 |
| T19 | Reveal without admin/reason fails; failed audit commit returns no identity; successful/repeated reveals each persist an audit row before response. | B4/Q1 |
| T20 | Moderation reason/action audit rolls back with failed visibility mutation; restore never undeletes; hidden queue makes restoration reachable. | B4/F3 |
| T21 | A post becoming hidden/deleted disappears from feed/profile/activity/collection/comments/read/like/report endpoints and stale H5 content clears. | All/Q1 |
| T22 | Upgrade from existing Alembic head on disposable PostgreSQL preserves prior tables, creates all constraints/indexes; metadata and migration agree; only one head. | C1/Q1 |
| T23 | Disabled feature stops normal operations, leaves config/admin moderation reachable, and UI hides navigation without assuming a deploy reverted data; injected DB/validation failures redact content/identity even with DEBUG enabled. | C1/F0/Q1 |
| T24 | Full H5 flow: reflection eligibility → save → reload → publish → peer read/like/reply → author hide → report → admin hide/reveal/resolve/restore. No stamp/registration mutations. | Q1 |

Suggested implementation verification (run only once the files exist):

```bash
# Backend, using the existing disposable PostgreSQL harness
uv run pytest tests/test_writing -q
uv run pytest tests/test_migration_history.py tests/test_deployment_migrations.py -q
# H5, from /home/chandra/Projects/cams-h5
npm run test
npm run type-check
npm run build:h5
```

Also run affected auth/attendance regression tests when changing their adapters or shared routing. Migration tests must apply Alembic revisions, not merely call metadata.create_all. For concurrency fixtures create committed seed data in a disposable DB and use independent sessions; document teardown so tests cannot hang behind a rollback fixture's uncommitted rows. UI timer and privacy behaviors require browser verification or a meaningful harness, not only screenshots.

## 17. Rollout and operational acceptance

1. C1 and integration owner inspect actual Alembic heads and working trees before changes. One migration owner creates the writing revision from the real current head; no guessed revision ID or parallel migrations for this feature.
2. Ship schema/backend with `WRITING_ENABLED=false`; the flag is environment-backed and consistent across instances, not a process-local mutable toggle.
3. Complete privacy, concurrency, moderator console, audit-failure, and attendance acceptance checks before exposing navigation. Moderation and reports ship with publication.
4. Configure request body limits and evaluate existing account-deletion behavior with the new RESTRICT FKs. Do not deploy a cascade that erases daily-slot or audit evidence.
5. Enable for a controlled campus trial using the same configured flag on all instances. Seed writing only with real volunteer/president consent and real student authorship; no fabricated engagement or admin-authored student posts.
6. Track request latency/failures, expected daily-limit conflicts, moderation queue age, audit insert failures, and counter discrepancies. Logs use action/target IDs and error codes, not post bodies, reasons, or anonymous-to-student mappings.
7. Reconcile counts read-only after the trial. If problems require a stop, disable new public operations and hide navigation; keep admin moderation available. Retain tables/data for investigation. Database downgrade is not a routine rollback after students publish.

Release evidence includes migration result, contract/API fixtures, relevant test results, a completed T01–T24 matrix, student/admin UI walkthrough, and any known limitations. “Implemented” is not a release claim until backend and H5 have been verified together.

## 18. Decisions made explicit beyond the ADR

These v1 defaults are intentionally visible for product review rather than hidden inside an agent's code:

- Public audience is authenticated campus accounts; administrator interactions are moderation/read/report only.
- Partial/empty drafts are valid; strict minimums begin at publication. Unicode code-point counting and whitespace fixtures are shared.
- Comments have a 2,000-character maximum, cannot be edited, and use tombstones to preserve existing visible replies.
- Anonymous authors reply as Author but cannot make a top-level comment on their own anonymous post.
- Author/admin hiding are independent; both have reachable restore flows. No author undelete or unpublish.
- Collections normalize case-insensitive names, soft-delete, and use integer positions with stable tie-breaking.
- Published activity verification is a publication-time fact; later invalidation is handled by moderation, without awarding or revoking academic credit.
- Post edits use expected_version; read timing is a 600-character/minute heuristic with the ADR's 10–30 second clamp.
- Writing routes use a scoped sanitized error boundary because existing global database debug errors can include sensitive SQL parameters.
- Reports are deduplicated for the lifetime of a reporter/target; resolution and visibility actions are separate.
- Minimal moderator UI and hidden-post recovery are required, rather than leaving moderation accessible only through API calls.

Changing an ADR invariant requires an explicit ADR amendment. Changing one of these defaults requires a spec/contract update and a message to affected work-package owners before dependent code changes. Neither route authorizes agents to quietly diverge from the shared baseline.
