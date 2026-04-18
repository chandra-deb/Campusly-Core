# Story Wall API

## Overview
Story Wall reuses the existing social post APIs with activity tagging and media uploads. A Story Wall entry is a post of type `MOMENT` linked to an activity.

OpenAPI spec: `docs/api/openapi_story_wall.yaml`

## Design Contract
- Single backend model: posts + activity tags + media assets.
- Frontend renders two views from same data:
  - Activity gallery view (image-first).
  - Post detail view (full content).

## Normative Rules (Current Phase)
- Eligible creator: authenticated student who is activity-eligible by registration/attendance policy.
- Visibility: authenticated users can read only posts for activities they are authorized to view.
- Media type: image only (`image/jpeg`, `image/png`, `image/webp`).
- File size limit: 10 MB per image.
- Image count: minimum 1, maximum 10 images per MOMENT post.
- Content length: 1 to 1000 characters.
- Posting guardrails: maximum 5 MOMENT posts per student per activity per 24h, with 60s cooldown.
- Ordering: list responses are newest-first by `created_at`.
- Idempotency: `PATCH /media/{asset_id}/confirm` must be safe to retry.
- Atomicity: MOMENT post creation and media linking must commit in one transaction.
- Ownership: only the uploading user can link a media asset to a post.
- Asset state: only `READY` assets can be attached.

## Endpoints

### POST /media/presigned-url
**Summary:** Request a direct Cloudflare R2 upload URL.

**Auth:** Authenticated user authorized for provided activity/org context.

**Request Body:**
| Field | Type | Required | Description |
|-------|------|----------|-------------|
| filename | string | Yes | Original file name |
| content_type | string | Yes | Must be image/* |
| file_size_bytes | integer | Yes | File size in bytes |
| organization_id | integer | No | Org context |
| activity_id | integer | No | Activity context |

**Response:** `201 Created`
```json
{
  "asset_id": "uuid",
  "upload_url": "https://...",
  "public_url": "https://cdn...",
  "expires_in": 300
}
```

**Errors:**
- `400` - Invalid media request.
- `403` - Access denied for context.
- `503` - Media service unavailable.

### PATCH /media/{asset_id}/confirm
**Summary:** Confirm upload completion and mark asset ready.

**Auth:** Authenticated uploader.

**Response:** `200 OK` with confirmed asset metadata.

**Idempotency:** Repeating confirm for an already confirmed asset returns `200` with current metadata.

**Errors:**
- `403` - Not uploader.
- `404` - Asset not found.
- `409` - Invalid asset status transition.

### POST /posts
**Summary:** Create a post. For Story Wall usage, set `post_type=MOMENT`.

**Auth:** Authenticated student eligible to post for the target activity.

**Request Body:**
| Field | Type | Required | Description |
|-------|------|----------|-------------|
| post_type | enum | Yes | Must be `MOMENT` for Story Wall |
| title | string | No | Optional for MOMENT |
| content | string | Yes | Student caption/text |
| media_asset_ids | array[string] | Yes | Uploaded image assets |
| activity_id | integer | Yes | Activity to tag |

**Response:** `201 Created`
```json
{
  "id": 245,
  "post_type": "MOMENT",
  "content": "Great workshop today.",
  "images": [
    "https://cdn/.../img1.jpg",
    "https://cdn/.../img2.jpg"
  ],
  "linked_activities": [
    { "id": 101, "title": "AI Lab Day 1" }
  ],
  "created_at": "2026-04-17T13:20:00Z"
}
```

**Errors:**
- `400` - Validation error.
- `403` - Student not eligible to tag activity.
- `400` - Guardrail triggered (cooldown or per-activity limit).
- `409` - Duplicate/invalid media linkage.

### POST /posts/{post_id}/media-assets
**Summary:** Append additional media assets to an existing post.

**Auth:** Post owner, org president (with scope), or admin.

**Request Body:**
| Field | Type | Required | Description |
|-------|------|----------|-------------|
| media_asset_ids | array[string] | Yes | Assets to append; 1 to 10 items |

**Response:** `200 OK` with updated post payload.

**Errors:**
- `400` - Invalid payload, duplicate IDs, or max media exceeded.
- `403` - Caller cannot edit post or does not own media assets.
- `404` - Post or media asset not found.

### DELETE /posts/{post_id}/media-assets/{media_asset_id}
**Summary:** Remove one linked media asset from a post.

**Auth:** Post owner, org president (with scope), or admin.

**Response:** `200 OK` with updated post payload.

**Errors:**
- `403` - Caller cannot edit post.
- `404` - Post or media link not found.

### PATCH /posts/{post_id}/media-assets/reorder
**Summary:** Replace media order for the post.

**Auth:** Post owner, org president (with scope), or admin.

**Request Body:**
| Field | Type | Required | Description |
|-------|------|----------|-------------|
| ordered_media_asset_ids | array[string] | Yes | Full ordered set of linked media IDs |

**Response:** `200 OK` with updated post payload.

**Errors:**
- `400` - Missing IDs, duplicates, or mismatched set.
- `403` - Caller cannot edit post.
- `404` - Post not found.

### GET /activities/{activity_id}/posts
**Summary:** Fetch activity-tagged posts for gallery and feed.

**Auth:** Authenticated user authorized to view the target activity.

**Query Params:**
| Field | Type | Required | Description |
|-------|------|----------|-------------|
| post_type | enum | No | Set `MOMENT` to fetch Story Wall only |
| skip | integer | No | Pagination offset |
| limit | integer | No | Pagination size |

**Response:** `200 OK`
```json
{
  "items": [
    {
      "id": 245,
      "post_type": "MOMENT",
      "content": "Great workshop today.",
      "images": ["https://cdn/.../img1.jpg"],
      "author": { "user_id": "u_1", "name": "Alex" },
      "created_at": "2026-04-17T13:20:00Z"
    }
  ],
  "total": 1,
  "skip": 0,
  "limit": 20,
  "has_next": false
}
```

### GET /posts/{post_id}
**Summary:** Open full post detail when a gallery image is clicked.

**Auth:** Authenticated user authorized to view the post's linked activity.

**Response:** `200 OK` with full post content, media, author, likes, and activity tags.

## Frontend Rendering Notes
- Activity detail page should render an image grid from `post_type=MOMENT` posts.
- On image click, navigate to post detail using `post_id`.
- Support multi-image carousel in post detail.
- If student uploads later, create a new moment post and show newest first.

## Validation and Guardrails
- Allow only image media (`image/jpeg`, `image/png`, `image/webp`).
- Enforce 1 to 10 images per MOMENT post.
- Enforce per-activity post limits and cooldown (5 posts/24h, 60s cooldown).
- Enforce media ownership and READY-state checks before linking.
- Return ordered media metadata in post responses.
