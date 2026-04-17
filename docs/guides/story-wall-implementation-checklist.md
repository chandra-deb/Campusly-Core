# Story Wall Implementation Checklist

## Summary
This checklist turns Story Wall decisions into an execution sequence across backend, frontend, migration, and QA.

## Working Agreement
- single logic model: posts + activity tags + media assets
- Story Wall entry type: MOMENT
- repeated uploads by same student create new posts
- one or more images required for MOMENT support

## Normative Defaults (Current Phase)
- eligible creator: authenticated student eligible for target activity
- visibility: authenticated users can read only activities they are authorized to view
- allowed mime types: image/jpeg, image/png, image/webp
- max image size: 10 MB each
- images per MOMENT post: min 1, max 10
- caption length: 1 to 1000 characters
- anti-spam: max 5 MOMENT posts per student per activity per 24h + 60s cooldown

## Phase 0: Pre-Implementation Decisions
- Confirm multi-image data model: junction table post_media_assets
- Confirm title policy: optional for MOMENT only
- Confirm posting guardrail policy values if overriding defaults
- Confirm max images per MOMENT post if overriding defaults

Exit criteria:
- all policy values documented in environment/config notes

## Phase 1: Database and Migration
- Add MOMENT to post type enum
- Make posts.title nullable
- Add post_media_assets table
- Add uniqueness and ordering constraints
- Add query indexes for gallery performance
- Prepare migration rollback notes (non-destructive)

Exit criteria:
- migration applied successfully in local and staging
- no schema drift between SQLModel and Alembic

## Phase 2: Backend Domain Layer

### Models
- Update post enum model with MOMENT
- Add PostMediaAsset model and relationships
- Add relationship loading paths for ordered media

### Schemas
- Add MOMENT in API enums
- Add request field media_asset_ids for moment creation
- Add response field images as ordered URL list
- Apply conditional validation:
  - title required for BLOG/NOTICE/RECAP
  - title optional for MOMENT

### Services
- Create moment-post creation path using existing post service
- Validate activity tag eligibility for student
- Validate all media assets are READY and linkable
- Reject duplicate or unauthorized media references
- Enforce anti-spam guardrails (cooldown/cap)
- Ensure create-post + media-link write is atomic in one transaction
- Ensure media confirm endpoint is idempotent for retries

### Endpoints
- Support create moment flow in post endpoints
- Support activity feed filtering by post_type=MOMENT
- Ensure post detail returns images array

Exit criteria:
- service-level tests pass for all validation and authorization rules

## Phase 3: Frontend Integration
- Activity detail page:
  - render Story Wall image grid from MOMENT posts
- Composer:
  - allow text + multi-image upload
  - upload via presigned URLs, then confirm assets
  - submit moment post with media_asset_ids and activity tag
- Detail page:
  - open via post id when grid image is tapped
  - show image carousel and full caption
- Refresh behavior:
  - after successful upload, fetch latest MOMENT posts

Exit criteria:
- end-to-end user path works without manual data fixes

## Phase 4: Testing and QA

### Backend tests
- enum and schema validation tests for MOMENT
- create post tests with multiple media assets
- rejection tests for non-READY assets
- ownership and activity-tag authorization tests
- anti-spam rule tests

### API integration tests
- create MOMENT then fetch from activity feed
- click-through path simulated via detail fetch
- mixed feed filters do not regress existing post types

### Frontend QA scenarios
- upload 1 image and many images
- upload later again in same activity creates new post
- failed upload confirm path handling
- deleted/archived post disappears from gallery

Exit criteria:
- all critical scenarios pass in staging

## Phase 5: Operations and Observability
- Add logs for:
  - media linkage failures
  - rejected MOMENT creation reasons
  - activity gallery query latency
- Add metrics for:
  - MOMENT posts per activity
  - average images per post
  - media linkage validation failures
- Set alert thresholds for error spikes

Exit criteria:
- dashboards show baseline after release

## Definition of Done
- Schema migrations are merged and deployed
- MOMENT posts work with multi-image support
- Story Wall gallery and detail views are functional
- Existing post flows remain stable
- Docs are updated:
  - feature
  - api
  - architecture
  - decisions
  - changelog
