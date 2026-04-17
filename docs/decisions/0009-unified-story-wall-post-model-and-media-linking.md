# ADR-0009: Unified Story Wall Post Model and Media Linking

## Status
Accepted

## Context
CAMS needs a Story Wall experience on activity detail pages where students upload photos with text. The team considered creating a separate Story Wall data model, but the platform already has a social post model with activity tagging and likes.

Key concerns:
- Avoid duplicate content models and duplicated moderation logic.
- Support multi-image uploads per story entry.
- Keep feed reads efficient for mobile clients.
- Preserve media ownership and cleanup traceability in Cloudflare R2.

## Decision
Use a unified social model for Story Wall:

- Story Wall entries are `Post` records with dedicated type `MOMENT`.
- Activity association uses the existing activity-tag relation (`PostActivityTag`).
- Each moment post supports multiple images.
- Images are uploaded through existing media presigned-url flow and tracked in `media_assets`.
- Post detail remains canonical source of truth. Activity gallery is a projection of moment posts.

Behavior decision for repeated uploads:
- If the same student uploads again later in the same activity, create a new moment post (live-feed behavior).
- Apply service-layer anti-spam guardrails (cooldown/cap) instead of auto-merging into prior post.

## Consequences
### Positive
- Reuses existing post infrastructure (permissions, likes, moderation lifecycle).
- Avoids extra Story Wall-specific table and endpoint duplication.
- Keeps product semantics clear: one content system, multiple views.
- Supports gallery-to-detail UX naturally using `post_id`.

### Trade-offs
- Requires schema extension for multi-image support on posts.
- Requires explicit media-link validation to avoid dangling assets.
- Feed ordering and anti-spam policy must be clearly defined.

### Operational impact
- Async cleanup policy needed for orphan media assets after post deletion or moderation removal.
- Mobile clients need gallery projection and post-detail navigation support.

## Alternatives Considered
1. Separate `story_wall_entries` table.
- Rejected due to duplicated social behaviors and future maintenance overhead.

2. Single image only using `cover_image_url`.
- Rejected due to poor UX for activity moment sharing and limited content richness.

3. Auto-append later uploads into existing student post for same activity.
- Rejected for now; reduces live-feed freshness and complicates post editing semantics.
