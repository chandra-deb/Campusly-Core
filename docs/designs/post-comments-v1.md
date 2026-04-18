# Post Comments V1 - Design Document

> **Status:** Implemented  
> **Date:** 2026-04-18  
> **Author:** CAMS Backend Team  
> **Priority:** High

---

## Executive Summary
This document defines the V1 design for first-class, one-level comments on social posts.

The goal is to add a small discussion surface without turning feeds into heavy read paths or introducing threaded moderation complexity. The design uses a dedicated `post_comments` table, a split between base post payloads and post-detail payloads, and separate comment endpoints for create, list, update, and delete.

## Use Cases

| Scenario | Why this matters |
|----------|------------------|
| User opens a post detail page | The client needs the current comment list with author metadata. |
| User comments on a published post | Community engagement should happen on live content only. |
| Feed shows discussion activity | Clients need comment counts without paying for full comment hydration. |
| Comment author fixes a typo | Lightweight self-service editing reduces friction. |
| Admin removes an abusive comment | Moderation needs a simple override path. |

## Locked Design Decisions

| Decision | Choice | Rationale |
|----------|--------|-----------|
| Comment depth | Top-level only | Keeps moderation, API shape, and query cost simple for V1. |
| Storage model | Dedicated `post_comments` table | Avoids overloading `posts` and keeps comment lifecycle explicit. |
| Feed contract | Expose `comment_count` only | Preserves lightweight feed/list queries. |
| Detail contract | `GET /posts/{post_id}` returns full comments | Supports the common post-detail UI without an extra mandatory round trip. |
| Comment ordering | `created_at DESC, id DESC` | Keeps newest comments first and provides deterministic ordering when timestamps tie. |
| Create eligibility | Only on `PUBLISHED` posts | Prevents discussion on drafts and archived content. |
| Moderation rule | Comment author or admin | Clear, enforceable V1 ownership model. |
| Delete behavior | Hard delete | Simplifies schema and avoids moderation-state design work in V1. |
| Comment pagination | None in V1 | Expected comment volume is low enough to keep detail simple. |

## Architecture Overview

```mermaid
flowchart TD
    A[Client Feed] -->|GET /posts| B[Posts Endpoint]
    B --> C[PostService list query]
    C --> D[(posts)]
    C --> E[(post_comments COUNT by post_id)]
    C --> F[Base post payload with comment_count]

    G[Client Post Detail] -->|GET /posts/{post_id}| H[Post Detail Endpoint]
    H --> I[Read permission check]
    I --> J[PostService detail query]
    J --> D
    J --> K[(post_comments + authors)]
    J --> L[Post detail payload with comments ordered newest-first]

    M[Client Create/Edit/Delete Comment] --> N[Comment Endpoints]
    N --> I
    N --> O[(post_comments write path)]
```

## Data Model

### New table
Create `post_comments` with:
- `id`
- `post_id`
- `author_user_id`
- `content`
- `created_at`
- `updated_at`

### Foreign keys
- `post_id -> posts.id` with `ON DELETE CASCADE`
- `author_user_id -> users.id` with `ON DELETE CASCADE`

### Indexes
- `ix_post_comments_post_id (post_id)`
- `ix_post_comments_author_user_id (author_user_id)`
- `idx_post_comments_post_created (post_id, created_at)`
- `idx_post_comments_author_created (author_user_id, created_at)`

### Explicit exclusions
The V1 schema must not include:
- `parent_comment_id`
- reply depth columns
- threading metadata
- moderation status columns

## API Endpoints

### Base post response change
Add `comment_count` to the shared post payload used by feed and list responses.

### Detail response split
Introduce a dedicated post-detail schema:
- base post payload fields
- `comments: list[PostCommentResponse]`

### Comment endpoints
- `POST /posts/{post_id}/comments`
- `GET /posts/{post_id}/comments`
- `PATCH /posts/{post_id}/comments/{comment_id}`
- `DELETE /posts/{post_id}/comments/{comment_id}`

## Core Logic

### Read path
1. Resolve the target post.
2. Reuse existing post read authorization.
3. For feed/list endpoints:
   - fetch posts only,
   - batch count comments by post ID,
   - do not load full comment bodies.
4. For post detail and comment list:
   - load comments with author data,
   - order by `created_at DESC, id DESC`.

### Create path
1. Resolve the target post.
2. Reuse post read authorization.
3. Reject if post status is not `PUBLISHED`.
4. Trim and validate comment content.
5. Insert comment row and return mapped `PostCommentResponse`.

### Update/Delete path
1. Resolve the target post and comment.
2. Ensure the comment belongs to the post in the route.
3. Allow action only if:
   - current user is the comment author, or
   - current user is an admin.
4. Apply update or hard delete.

## Validation Rules
- `content` is trimmed before validation.
- Empty or whitespace-only values are invalid.
- Maximum length is 1000 characters.

## Security Considerations
- Reuse existing social post read checks to avoid exposing comments on restricted posts.
- Do not allow comment creation on drafts or archived posts.
- Restrict comment mutation to author or admin.
- Keep route shape nested under post IDs to reduce accidental cross-post comment operations.

## Implementation Status
- [x] Phase 1: Add migration, ORM wiring, and model exports
- [x] Phase 2: Add schemas, service helpers, and endpoint contracts
- [x] Phase 3: Add tests for validation, permissions, ordering, and cascade delete
- [ ] Phase 4: Update frontend clients to use `comment_count` in feeds and full comments in detail

## Test Plan
- Create comment on a published post succeeds and increments `comment_count`.
- Creating a comment on a draft or archived post is rejected.
- Empty or whitespace-only comment content is rejected.
- Content over 1000 chars is rejected.
- `GET /posts` returns `comment_count` but not full comment bodies.
- `GET /posts/{post_id}` returns comments newest-first with author info.
- `GET /posts/{post_id}/comments` matches post-detail ordering and content.
- Comment author can update and delete their own comment.
- Non-author cannot update or delete another user's comment.
- Admin can update and delete another user's comment.
- Deleting a post cascades to delete its comments.

## Dependencies and Notes
- Reuse the existing `PostComment` SQLModel definition as the canonical comment entity.
- Reuse existing post read permission checks from the social module.
- Keep this rollout independent from reports, reactions-on-comments, and nested replies.
- Implemented migration: `alembic/versions/4a8c2d9f0b71_add_post_comments_table.py`
- Implemented tests: `tests/test_social/test_posts_mvp.py`

## Assumptions
- V1 clients need separate comment endpoints and comments embedded in post detail.
- Feed payloads should remain compact and unambiguous.
- Archived posts may retain historical comments in storage, but new comments are blocked unless the post is currently `PUBLISHED`.
