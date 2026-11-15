# ADR-0023: Campus Writing Feature (Reflective Posts)

## Status
Accepted

## Context

We want students to use CAMS daily, not only when an activity is running. The idea is a **reflective writing space**: students publish carefully written, text-only posts that other students can read, like and comment on.

This is deliberately *not* a generic social network. The constraints below are the product:

- Text only (no photos), so the writing is the content.
- At most one published post per student per day, so posts are scarce.
- A minimum length, so "Hi everyone" is not a post.
- Everything is public, so there are no private groups or private posts.
- CAMS already knows which activities a student attended, which no generic platform can offer. This lets students write *verified* reflections about activities.

Alternatives considered for the implementation:

| Option | Verdict |
|---|---|
| Separate Go (or Rust) service for social | Rejected. The goal is to ship the product quickly. A second service means a second deployment, duplicated auth, and no SQL joins to users/activities. The feature is I/O-bound and campus-scale, so the language is not the bottleneck. |
| Module inside the existing FastAPI app | **Chosen.** |

## Decision

### 1. Architecture

- Implement as a new domain module in the existing FastAPI app, following the established patterns (thin endpoints, services return Pydantic schemas, custom exceptions, auth/ownership via dependencies).
- Writing tables reference users/students/activities by ID only. Other domains must not reach into writing internals. This keeps a future extraction cheap, but extraction is **not** planned.
- Keep the API stateless so horizontal scaling stays a matter of running more instances. Use cursor pagination on every list endpoint.
- **UTC everywhere in the backend.** All timestamps are stored and returned in UTC, and the client converts them to local time. The "day" for the posting limit is the **UTC calendar day**, stored as `published_date` (`published_at` in UTC, date part). The API returns `next_post_available_at` (UTC) so the client can show students when they can post again in their own local time.

### 2. Posts

| Rule | Decision |
|---|---|
| Content | Plain text only. Required `title`. Rendered escaped, newlines preserved, never as HTML. |
| Drafts | Unlimited per student. Visible only to the author. |
| Publishing | Max **one published post per student per UTC day**. Enforced by a unique constraint on `(student_id, published_date)`, so races cannot bypass it. |
| Anonymous posts | Count toward the same daily slot, because the constraint is on the real author. |
| Deleting | Soft delete. Does **not** refund the daily slot. |
| Editing | Allowed after publishing, with an "edited" marker. Does not use another slot. |
| Length | Min and max are **characters**, not words. Whitespace is trimmed and collapsed before counting, so padding with spaces or newlines does not count. Initial values (config): post body 500-10,000, title 5-150. |
| Who can post | Students (presidents are students). Admin accounts do not post. |

### 3. Anonymity

Anonymous means **anonymous to other users, identifiable to platform admins**.

- Only **general writing posts** can be anonymous. A post that is linked to an activity can never be anonymous.
- **Comments and replies are never anonymous.**
- The real author is always stored (`student_id` is never null). `is_anonymous` is a flag on the post.
- `is_anonymous` and the activity links are **fixed once published**. A draft can change freely. This prevents "publish named, then hide" and "publish anonymous, then add an activity tag", both of which would break the rules above.
- Rule "anonymous XOR activity-linked" spans two tables, so it is enforced in the service layer (with the post row locked) and covered by tests. It is not a DB CHECK.
- **No identity leaks in public responses.**
  - Public responses for an anonymous post contain `author: null`. They never include `student_id`, user ID, name, department or year.
  - Feed cursors must be based on `(published_at, post_id)` only.
  - Anonymous posts are excluded from the author's public profile, collections, post counts, streaks and any public statistics.
  - The author sees their own anonymous posts through a private endpoint.
- **Admin reveal is audited.**
  - Only platform admins can reveal an author. Presidents cannot.
  - Revealing requires a written `reason` and writes a row to `admin_audit_log` (`admin_id`, `action`, `target_type`, `target_id`, `reason`, `created_at`).
  - The reveal endpoint is a `POST`, because it writes the audit row.
- **Transparency to students.** The UI must say, at the point of choosing anonymous: *"Other students can't see who you are. Administrators of this platform can identify authors if rules are broken."* We must not present this as true anonymity.

### 4. Comments, replies, likes, reads

- **Comments:** top-level comments plus **one level of replies**. A reply cannot have replies. The service rejects a reply whose parent already has a parent. Comments have a minimum length (initial value 50 characters), also applied to replies. Short reactions are what likes are for.
- **Moderation:** report button for everyone. Post authors can hide comments on their own posts. Admins can hide any post or comment.
- **Likes:** one per user per post (unique `(post_id, student_id)`). `like_count` is a denormalized counter on the post. The count is **public**.
- **Reads (not "views"):** a read counts only when the reader actually read the post.
  - List and feed endpoints never count reads.
  - The client starts a visible-tab timer on the post page. After a threshold based on post length (initial: about 30% of estimated reading time, min 10 s, cap 30 s), it sends `POST /posts/{id}/reads`.
  - The server inserts into `post_reads` with a unique `(post_id, reader_id)` using `ON CONFLICT DO NOTHING`, and increments `read_count` only if a row was inserted. The author's own reads are ignored.
  - `read_count` is **public**.
  - A determined user can fake the request. This is accepted for a vanity metric. If it ever matters, issue a signed open-timestamp token and reject reads that arrive too early.

### 5. Collections (author-organized lists)

- A collection is an author-owned, named list of the author's own **published, non-anonymous** posts. It is shown on the author's profile.
- Collections do **not** appear in the main feed.
- A post can be in several collections or none (`collection_posts`, with optional `position`).
- There are no global topic tags in v1. This avoids spelling variants, spam tags and tag moderation, and can be added later without breaking anything.

### 6. Activity-linked posts (reflections)

- A post can link to **1-3 activities**, only activities the student **attended**. Attended means at least one valid attendance check (`attendance_checks.is_valid`) in a window of a session of that activity. The exact definition must be aligned with the existing attendance-progress logic during implementation.
- Activity-linked posts are always named (see section 3).
- Activity pages list their reflections (`GET /activities/{id}/posts`). This gives future participants real feedback and gives admins a better engagement signal than attendance alone.
- Reflections are **recognition only**. They do not grant stamps, certificates or any other credit, because credit would encourage filler text. Revisit only with data.

### 7. Feed

- A single chronological feed with cursor pagination. No follows and no ranking in v1.
- Volume is naturally bounded (at most one post per student per day), so an index on `published_at` is enough and no fan-out is needed.

### 8. Data model summary

Table design (exact columns, enums and migrations) is the next step. Planned tables:

| Table | Notes |
|---|---|
| `posts` | `student_id`, `title`, `body`, `status`, `is_anonymous`, `published_at`, `published_date`, `like_count`, `comment_count`, `read_count`, `edited_at`, `deleted_at`. Unique `(student_id, published_date)`. |
| `post_activities` | PK `(post_id, activity_id)`. |
| `collections`, `collection_posts` | Unique `(student_id, name)`. |
| `post_likes` | PK `(post_id, student_id)`. |
| `post_reads` | PK `(post_id, reader_id)`. |
| `comments` | `post_id`, `student_id`, `parent_id` (nullable, one level), `body`, `hidden_at`, `deleted_at`. |
| `reports` | Unique per reporter and target. |
| `admin_audit_log` | See section 3. |

Indexes: `posts(published_at DESC)`, `posts(student_id, published_at DESC)`, `comments(post_id, created_at)`. Schema changes go through Alembic.

### 9. Initial API shape

```
POST   /posts                          # create draft
PATCH  /posts/{id}
POST   /posts/{id}/publish
GET    /posts?cursor=...               # feed
GET    /me/posts                       # my drafts and posts, including anonymous
POST   /posts/{id}/likes
DELETE /posts/{id}/likes
POST   /posts/{id}/comments            # body.parent_id optional (one level)
POST   /posts/{id}/reads
POST   /posts/{id}/reports
GET    /students/{id}/posts            # named posts only
GET    /students/{id}/collections
GET    /activities/{id}/posts          # reflections
POST   /admin/posts/{id}/reveal-author # requires reason, writes audit log
```

## Consequences

**Positive**
- One codebase, one deployment. Shared auth and direct joins to activities and attendance make reflections cheap to build.
- The reflection loop ("you attended X, write about it") ties the feature to what students already do in CAMS.
- Database constraints, not application code, enforce the one-post-per-day rule.

**Negative / risks**
- Anonymous posting reduces accountability. Moderation (reports, hide tools) must ship together with the feature, not later.
- Admin reveal power is a trust and privacy risk. The audit log reduces it but does not remove it.
- Minimum length does not guarantee quality. Students can write filler. The mitigation is culture, featured examples and moderation, not spam algorithms.
- Public like and read counts encourage popularity-chasing. Accepted by product decision. Revisit if the feed turns into a popularity contest.
- Cold start: an empty feed will kill adoption. Seed it with posts from presidents or early volunteers and launch with a prompt.
- The UTC day boundary falls in the middle of the local day for most students (for example 08:00 at UTC+8). The limit is still one post per UTC day, so the client should always show `next_post_available_at` in local time to avoid confusion.
- Plain text means no formatting. Markdown can be added later but needs sanitization on render.

**Additional decisions (confirmed)**
- If the author of an **anonymous** post replies to a comment on their own post, the reply is shown as "Author", not with their name. Otherwise any reply would identify them. The real `student_id` is still stored and visible to admins. This is the one exception to "replies are never anonymous".
- Likers are not listed publicly in v1, only the count.

**Out of scope for v1**
Follows, bookmarks, search, global topic tags, images, Markdown, writing prompts, notifications, streaks, and any credit or analytics weight for writing.
