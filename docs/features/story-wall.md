# Story Wall

## Summary
Story Wall is the activity-centric social feed where students share MOMENT posts with photos and short text after joining campus activities.

## Problem
The original social post flow only handled single-image assumptions (`cover_image_url`) and did not define Story Wall-specific posting guardrails. This created risk for:

- inconsistent frontend and backend behavior,
- weak spam protection for activity galleries,
- unclear media ordering for multi-image posts.

## Solution
Use the existing social post domain with a dedicated `MOMENT` post type:

- MOMENT posts are created through `POST /posts`.
- Each MOMENT post requires an `activity_id` and at least one uploaded media asset.
- Media is linked via `post_media_assets` with deterministic `order_index`.
- Gallery pages fetch `MOMENT` posts from `GET /activities/{activity_id}/posts`.
- Detail pages fetch a full post from `GET /posts/{post_id}`.

This keeps likes, moderation, ownership, and visibility logic in one shared post model.

## User Flow
1. Student opens an activity detail page.
2. Student taps "Share a Moment".
3. Student writes text and uploads one or more photos.
4. Frontend uploads files directly to Cloudflare R2 using media presigned URLs.
5. Frontend confirms uploads and submits a MOMENT create payload with `activity_id` and `media_asset_ids`.
6. Backend validates ownership, READY status, limits, and cooldown.
7. Backend creates post, links activity tag, and links ordered media in one transaction.
8. Activity page gallery updates and displays the new photos.
9. Clicking a gallery image opens the related post detail.

## Technical Details
### Content model
- `Post.post_type` includes `MOMENT`.
- `PostActivityTag` links the MOMENT post to the activity.
- `PostMediaAsset` links post-to-media with ordered positions.

### Multi-image strategy
- MOMENT posts require 1 to 10 images.
- Image order is persisted using `order_index` in `post_media_assets`.
- Response payload includes both `images` (URL list) and `media_assets` (full ordered metadata).

### Policy defaults (current phase)
- Eligible creator is an authenticated student who passes activity eligibility checks.
- Story Wall reads are limited to authenticated users authorized to view the target activity.
- Allowed media types: image/jpeg, image/png, image/webp.
- Image constraints: minimum 1 and maximum 10 images per MOMENT post, up to 10 MB each.
- Guardrails: maximum 5 MOMENT posts per student per activity per 24h with 60s cooldown.
- Only READY assets uploaded by the same user can be linked.

### Rendering pattern
- Gallery view (activity page): show image-focused cards from moment posts.
- Post detail view: show full text, all images, author metadata, likes, and linked activity context.

### Repeat uploads behavior
Adopt a live-feed model:

- If the same student uploads again later for the same activity, create a new moment post.
- Do not auto-append into an old post by default.
- Apply service-level guardrails (cooldown and per-activity posting cap) to prevent spam.

### Post-media mutation APIs
Story Wall supports media maintenance after creation:

- `POST /posts/{post_id}/media-assets`: append additional assets.
- `DELETE /posts/{post_id}/media-assets/{media_asset_id}`: remove one asset.
- `PATCH /posts/{post_id}/media-assets/reorder`: reorder full media list.

### Media ownership and lifecycle
- Upload path remains decoupled via R2 presigned URLs.
- Keep backend tracking in `media_assets` and link media to post entities.
- On post deletion or moderation removal, run async cleanup policy for orphaned files.

## Future Considerations
- Add carousel and mixed-media support (image + short video).
- Move posting caps/cooldown into runtime config instead of hardcoded constants.
- Add moderation queue for Story Wall specific abuse reports.
- Add ranking options for activity galleries (recent, trending, organizer picks).

## Implementation References
- Schema migration details: `docs/architecture/story-wall-schema-migration.md`
- API contract: `docs/api/story-wall.md`
- Execution checklist: `docs/guides/story-wall-implementation-checklist.md`
