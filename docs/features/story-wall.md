# Story Wall

## Summary
Story Wall is the activity-centric social feed where students share moments using photos and short text after joining campus activities.

## Problem
The current social model supports posts, but Story Wall needs a clear product behavior for:

- Activity-linked moments.
- Multi-image posts in a single submission.
- Feed rendering that shows images first, then full post detail on click.
- Repeat uploads by the same student at different times in one activity.

Without this definition, frontend and backend may diverge in implementation.

## Solution
Adopt a unified content model:

- Story Wall content is implemented as regular posts (`Post`) with a dedicated `post_type` (for example `MOMENT`).
- Each moment post is linked to one activity via activity tags.
- A moment post supports multiple images.
- Activity detail page renders a gallery from activity-tagged moment posts.
- Clicking an image opens the underlying post detail.

This avoids building a separate Story Wall table and keeps social capabilities (likes, moderation, ownership) reusable.

## User Flow
1. Student opens an activity detail page.
2. Student taps "Share a Moment".
3. Student writes text and uploads one or more photos.
4. Frontend uploads files directly to Cloudflare R2 using media presigned URLs.
5. Frontend confirms uploads and submits post creation payload with activity tag.
6. Backend creates a moment post and stores image references.
7. Activity page gallery updates and displays the new photos.
8. Clicking a gallery image opens the related post detail.

## Technical Details
### Content model
- Use `Post` as the core content entity.
- Use `PostActivityTag` to link post and activity.
- Extend post typing to include `MOMENT` for Story Wall content.

### Multi-image strategy
- Story Wall posts support one or more images per post.
- Store media as structured data (array relation or mapping table), not only inside free-form text.
- Keep an explicit relation to uploaded assets so cleanup, moderation, and ownership checks remain reliable.

### Policy defaults (current phase)
- Eligible creator is an authenticated student who passes activity eligibility checks.
- Story Wall reads are limited to authenticated users authorized to view the target activity.
- Allowed media types: image/jpeg, image/png, image/webp.
- Image constraints: minimum 1 and maximum 10 images per MOMENT post, up to 10 MB each.
- Guardrails: maximum 5 MOMENT posts per student per activity per 24h with 60s cooldown.

### Rendering pattern
- Gallery view (activity page): show image-focused cards from moment posts.
- Post detail view: show full text, all images, author metadata, likes, and linked activity context.

### Repeat uploads behavior
Adopt a live-feed model:

- If the same student uploads again later for the same activity, create a new moment post.
- Do not auto-append into an old post by default.
- Apply service-level guardrails (for example cooldown or per-activity posting cap) to prevent spam.

### Media ownership and lifecycle
- Upload path remains decoupled via R2 presigned URLs.
- Keep backend tracking in `media_assets` and link media to post entities.
- On post deletion or moderation removal, run async cleanup policy for orphaned files.

## Future Considerations
- Add carousel and mixed-media support (image + short video).
- Add admin configuration for posting caps per activity.
- Add moderation queue for Story Wall specific abuse reports.
- Add ranking options for activity galleries (recent, trending, organizer picks).

## Implementation References
- Schema migration spec: `docs/architecture/story-wall-schema-migration.md`
- Execution checklist: `docs/guides/story-wall-implementation-checklist.md`
