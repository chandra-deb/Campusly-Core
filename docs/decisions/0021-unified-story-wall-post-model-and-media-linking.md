# ADR-0021: Unified Story Wall Post Model and Media Linking

## Status
Accepted

## Date
2026-04-17

## Context

Activities in CAMS generate rich visual memories — team photos, award ceremonies, candid moments — that participants want to share and revisit. A "Story Wall" feature is needed to let presidents and students post moment entries (photos + optional caption) linked to a specific activity. The design must:

- Support multiple images per moment post.
- Reuse the existing `media_assets` infrastructure (Cloudflare R2 presigned uploads) rather than embedding binary data.
- Allow gallery-style projection for the activity detail page.
- Remain decoupled from attendance and registration concerns.

## Decision

Introduce a unified `story_wall_posts` table with a one-to-many link to `media_assets`:

- One `StoryWallPost` record per moment entry (author, activity, caption, timestamps).
- `media_assets.story_wall_post_id` FK links each uploaded asset to exactly one post.
- A post is considered "published" when at least one asset transitions to `READY` status via the R2 upload callback.
- Media assets are uploaded before the post is finalised; the client sends `asset_ids` when creating the post record.

This keeps the post model simple (no embedded blobs, no separate join table) and aligns with the existing presigned-upload flow.

## Consequences

**Positive**
- Reuses `MediaAsset` upload flow — no new upload infra required.
- Gallery queries are a single `SELECT` on `media_assets WHERE story_wall_post_id = ?`.
- Posts can be created without images and updated later (draft → published lifecycle).

**Negative / Trade-offs**
- A post with zero `READY` assets is invisible in the gallery until at least one upload completes.
- Deleting a post requires cascading delete (or soft-delete) of linked `media_assets`; orphaned R2 objects must be cleaned up via a background job.
- The `media_assets` table gains an optional FK column (`story_wall_post_id`), making its purpose slightly broader than pure media storage.

## Related

- [Media Storage Architecture](../architecture/media-storage.md)
- [Story Wall Feature](../features/story-wall.md)
- [Story Wall Schema Migration](../architecture/story-wall-schema-migration.md)
