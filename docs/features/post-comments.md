# Post Comments

## Summary
Post comments add lightweight, first-class discussion to social posts in CAMS.

This design is intentionally simple:
- comments are top-level only,
- feeds expose `comment_count` only,
- post detail returns the full comment list,
- comment moderation is limited to the comment author or an admin.

## Problem
The social module already supports posts and likes, but it does not yet provide a clean discussion model that stays easy to moderate and cheap to query.

Without a constrained design, comments can create:
- heavy feed payloads,
- unclear reply/thread behavior,
- moderation ambiguity,
- avoidable performance cost on list endpoints.

## Solution
Introduce a dedicated `post_comments` table and separate comment endpoints.

Behavior rules:
- Only published posts accept new comments.
- Comments are stored as a separate resource, not embedded directly in the `posts` table.
- Feed and list endpoints return `comment_count`, not comment bodies.
- `GET /posts/{post_id}` returns a detail payload that includes comments ordered by `created_at DESC, id DESC`.
- `GET /posts/{post_id}/comments` returns the same ordered comment collection for clients that refresh comments independently.
- Only the comment author or an admin can edit or delete a comment.

## User Flow
1. A user opens a published post detail page.
2. The post detail response includes the current comments list and `comment_count`.
3. The user writes a comment with non-empty trimmed content up to 1000 characters.
4. The client submits `POST /posts/{post_id}/comments`.
5. Backend verifies the post exists, the caller can read it, and the post is currently `PUBLISHED`.
6. Backend creates the comment and returns a `PostCommentResponse`.
7. The post detail page updates the local comments list and count.
8. If the user edits their own comment, or an admin moderates it, the client uses the comment-specific update or delete endpoint.

## Technical Details
### Data model
- Persist comments in a dedicated `post_comments` table.
- Store `post_id`, `author_user_id`, `content`, `created_at`, and `updated_at`.
- Use cascade delete from post to comments.
- Keep comments strictly one-level:
  - no `parent_comment_id`
  - no reply depth
  - no thread metadata

### Response model split
- Feed endpoints continue using the lightweight base post payload.
- Base post payload includes:
  - `comment_count`
- Post detail moves to a dedicated detail schema that extends the base payload with:
  - `comments: list[PostCommentResponse]`

### Validation rules
- `content` is trimmed before validation.
- Empty or whitespace-only comments are rejected.
- Maximum comment length is 1000 characters.

### Read behavior
- Reuse existing post read checks before exposing comments.
- Return comments ordered by `created_at DESC, id DESC`.
- Do not paginate comments in V1.

### Write behavior
- Create is allowed only when the target post is currently `PUBLISHED`.
- Update and delete require:
  - comment author, or
  - admin override
- Deletion is hard delete in V1.

### Query strategy
- Feed queries stay lightweight and do not eager-load comments.
- Services add a batch comment-count query for feed/list responses.
- Full comment loading happens only for:
  - post detail
  - comment list endpoint

## Future Considerations
- Add soft delete or moderation states if audit requirements increase.
- Add replies only if product needs justify the extra complexity.
- Add pagination if large comment volumes become a real performance problem.
- Add comment reactions or reporting only after moderation workflows are defined.

## Implementation References
- API contract: [../api/post-comments.md](../api/post-comments.md)
- Design spec: [../designs/post-comments-v1.md](../designs/post-comments-v1.md)
- Tests: `../../tests/test_social/test_posts_mvp.py`
