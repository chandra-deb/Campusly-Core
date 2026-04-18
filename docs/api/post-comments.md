# Post Comments API

> Status: Implemented for one-level social post comments.

## Overview
This document defines the implemented API contract for first-class post comments in the social module.

The design keeps list endpoints lightweight:
- feed responses expose `comment_count`,
- post detail embeds full comments,
- dedicated comment endpoints handle create, list, update, and delete.

## DTOs

### `PostCommentCreateRequest`

| Field | Type | Required | Description |
|------|------|----------|-------------|
| `content` | string | Yes | Trimmed non-empty comment body, max 1000 chars |

Validation rules:
- leading and trailing whitespace is trimmed,
- empty or whitespace-only values are rejected,
- values over 1000 characters are rejected.

### `PostCommentUpdateRequest`

| Field | Type | Required | Description |
|------|------|----------|-------------|
| `content` | string | Yes | Trimmed non-empty comment body, max 1000 chars |

### `PostCommentResponse`

```json
{
  "id": 501,
  "post_id": 145,
  "content": "This recap was really helpful.",
  "author": {
    "user_id": "usr_123",
    "name": "Amina"
  },
  "created_at": "2026-04-18T09:40:00Z",
  "updated_at": "2026-04-18T09:40:00Z"
}
```

## Post Payload Changes

### Base post payload for feeds and lists
All feed-style post responses continue using the lightweight `PostResponse` payload. The payload includes `comment_count` but does not include a `comments` array.

```json
{
  "id": 145,
  "post_type": "MOMENT",
  "title": null,
  "summary": "Great workshop and strong turnout...",
  "content": "Great workshop and strong turnout...",
  "cover_image_url": null,
  "images": [
    "https://media.cams.edu/organizations/3/activities/42/photo.jpg"
  ],
  "media_assets": [
    {
      "asset_id": "fbb7f3d0-f0f8-4497-a7b2-509de43f47f0",
      "public_url": "https://media.cams.edu/organizations/3/activities/42/photo.jpg",
      "content_type": "image/jpeg",
      "file_size_bytes": 845001,
      "order_index": 0
    }
  ],
  "status": "PUBLISHED",
  "organization": null,
  "author": {
    "user_id": "usr_123",
    "name": "Amina"
  },
  "linked_activities": [
    {
      "id": 42,
      "title": "AI Workshop",
      "start_date": "2026-04-18T08:00:00Z",
      "end_date": "2026-04-18T10:00:00Z",
      "organization": {
        "id": 3,
        "name": "Coding Club",
        "logo_url": "https://cdn.example.org/coding-club.png"
      }
    }
  ],
  "like_count": 12,
  "comment_count": 3,
  "liked_by_me": false,
  "published_at": "2026-04-18T08:10:00Z",
  "created_at": "2026-04-18T08:10:00Z",
  "updated_at": "2026-04-18T08:10:00Z"
}
```

Contract rule:
- feed responses include `comment_count`,
- feed responses do not include full comment bodies.

### Post detail payload
`GET /posts/{post_id}` returns `PostDetailResponse`, which extends `PostResponse` with `comments`.

```json
{
  "id": 145,
  "post_type": "MOMENT",
  "title": null,
  "summary": "Great workshop and strong turnout...",
  "content": "Great workshop and strong turnout...",
  "cover_image_url": null,
  "images": [
    "https://media.cams.edu/organizations/3/activities/42/photo.jpg"
  ],
  "media_assets": [
    {
      "asset_id": "fbb7f3d0-f0f8-4497-a7b2-509de43f47f0",
      "public_url": "https://media.cams.edu/organizations/3/activities/42/photo.jpg",
      "content_type": "image/jpeg",
      "file_size_bytes": 845001,
      "order_index": 0
    }
  ],
  "status": "PUBLISHED",
  "organization": null,
  "author": {
    "user_id": "usr_123",
    "name": "Amina"
  },
  "linked_activities": [
    {
      "id": 42,
      "title": "AI Workshop",
      "start_date": "2026-04-18T08:00:00Z",
      "end_date": "2026-04-18T10:00:00Z",
      "organization": {
        "id": 3,
        "name": "Coding Club",
        "logo_url": "https://cdn.example.org/coding-club.png"
      }
    }
  ],
  "like_count": 12,
  "comment_count": 3,
  "liked_by_me": false,
  "published_at": "2026-04-18T08:10:00Z",
  "created_at": "2026-04-18T08:10:00Z",
  "updated_at": "2026-04-18T08:10:00Z",
  "comments": [
    {
      "id": 503,
      "post_id": 145,
      "content": "Loved the final photo set.",
      "author": {
        "user_id": "usr_777",
        "name": "Lina"
      },
      "created_at": "2026-04-18T10:02:00Z",
      "updated_at": "2026-04-18T10:02:00Z"
    },
    {
      "id": 502,
      "post_id": 145,
      "content": "Thanks for sharing this.",
      "author": {
        "user_id": "usr_456",
        "name": "Chen"
      },
      "created_at": "2026-04-18T09:55:00Z",
      "updated_at": "2026-04-18T09:55:00Z"
    }
  ]
}
```

Contract rule:
- comments are ordered newest-first by `created_at DESC, id DESC`,
- comments are top-level only,
- post detail and comment list endpoint must return the same ordering and comment content.

## Endpoints

### POST /posts/{post_id}/comments
**Summary:** Create a top-level comment on a published post.

**Auth:** Required (`get_current_user`)

**Permissions:**
- caller must have read access to the target post,
- target post must exist,
- target post must currently be `PUBLISHED`.

**Request Body:**

| Field | Type | Required | Description |
|------|------|----------|-------------|
| `content` | string | Yes | Trimmed comment body, 1 to 1000 chars after trim |

**Response:** `201 Created`

```json
{
  "id": 501,
  "post_id": 145,
  "content": "This recap was really helpful.",
  "author": {
    "user_id": "usr_123",
    "name": "Amina"
  },
  "created_at": "2026-04-18T09:40:00Z",
  "updated_at": "2026-04-18T09:40:00Z"
}
```

**Errors:**
- `400` — Post exists but is not commentable in current state
- `401` — Authentication required
- `403` — Caller cannot read the target post
- `404` — Post not found
- `422` — Empty, whitespace-only, oversized, or otherwise invalid request body

### GET /posts/{post_id}/comments
**Summary:** Return all comments for a post ordered newest-first.

**Auth:** Required (`get_current_user`)

**Permissions:**
- caller must pass the same post read checks used by post detail.

**Response:** `200 OK`

```json
[
  {
    "id": 503,
    "post_id": 145,
    "content": "Loved the final photo set.",
    "author": {
      "user_id": "usr_777",
      "name": "Lina"
    },
    "created_at": "2026-04-18T10:02:00Z",
    "updated_at": "2026-04-18T10:02:00Z"
  },
  {
    "id": 502,
    "post_id": 145,
    "content": "Thanks for sharing this.",
    "author": {
      "user_id": "usr_456",
      "name": "Chen"
    },
    "created_at": "2026-04-18T09:55:00Z",
    "updated_at": "2026-04-18T09:55:00Z"
  }
]
```

Contract rules:
- no pagination in V1,
- ordering must match `GET /posts/{post_id}` detail ordering.
- comments are ordered by `created_at DESC, id DESC`.

**Errors:**
- `401` — Authentication required
- `403` — Caller cannot read the target post
- `404` — Post not found

### PATCH /posts/{post_id}/comments/{comment_id}
**Summary:** Update an existing top-level comment.

**Auth:** Required (`get_current_user`)

**Permissions:**
- comment author may update their own comment,
- admin may update any comment,
- non-author non-admin users are rejected.

**Request Body:**

| Field | Type | Required | Description |
|------|------|----------|-------------|
| `content` | string | Yes | Trimmed comment body, 1 to 1000 chars after trim |

**Response:** `200 OK`

```json
{
  "id": 501,
  "post_id": 145,
  "content": "This recap was really helpful. Thanks for posting it.",
  "author": {
    "user_id": "usr_123",
    "name": "Amina"
  },
  "created_at": "2026-04-18T09:40:00Z",
  "updated_at": "2026-04-18T09:45:00Z"
}
```

**Errors:**
- `401` — Authentication required
- `403` — Not comment author or admin
- `404` — Post or comment not found
- `422` — Empty, whitespace-only, oversized, or otherwise invalid request body

### DELETE /posts/{post_id}/comments/{comment_id}
**Summary:** Delete a comment.

**Auth:** Required (`get_current_user`)

**Permissions:**
- comment author may delete their own comment,
- admin may delete any comment,
- non-author non-admin users are rejected.

**Response:** `204 No Content`

Contract rules:
- deletion is hard delete in V1,
- deleting a post must cascade-delete its comments at the database level.

**Errors:**
- `401` — Authentication required
- `403` — Not comment author or admin
- `404` — Post or comment not found

## Authorization Rules
- Reuse existing post read permission checks before listing comments or returning comments in post detail.
- Allow comment creation only on posts in `PUBLISHED` status.
- Do not allow draft or archived posts to accept new comments.
- Author-or-admin moderation applies to comment update and delete.

## Query and Performance Rules
- `GET /posts` and other list endpoints must return `comment_count` only.
- Feed queries must not eager-load full comments.
- Services should use a batch count query for post ID sets used by feed/list endpoints.
- Full comments with author data load only for:
  - `GET /posts/{post_id}`
  - `GET /posts/{post_id}/comments`

## Implementation References
- Endpoint wiring: `app/api/endpoints/posts.py`
- Service logic: `app/services/post_service.py`
- Schemas: `app/schemas/post.py`
- ORM model: `app/models/post_comment.py`
- Migration: `alembic/versions/4a8c2d9f0b71_add_post_comments_table.py`
- Tests: `tests/test_social/test_posts_mvp.py`

## Frontend Integration Notes
- Use `comment_count` from feed payloads to render badges or preview counts.
- Load full comments only from post detail or comment list endpoints.
- Treat comment bodies as newest-first collections with no threading UI in V1.
- Hide reply UI because nested replies are out of scope for this rollout.

## Related Documents
- Feature behavior: [../features/post-comments.md](../features/post-comments.md)
- Design spec: [../designs/post-comments-v1.md](../designs/post-comments-v1.md)
