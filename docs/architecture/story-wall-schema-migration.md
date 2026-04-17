# Story Wall Schema Migration Spec

## Summary
This document defines database-level changes required to support Story Wall as unified social posts with multi-image support.

## Goal
Enable activity-tagged moment posts with multiple images while preserving:
- existing social post behavior
- media ownership tracking
- predictable query performance for activity gallery views

## Scope
In scope:
- Post type extension for moment content
- Multi-image relation from post to media assets
- Optional title handling for moment posts
- Performance indexes for activity gallery reads

Out of scope:
- frontend editor implementation
- moderation queue implementation
- background cleanup worker implementation details

## Current Baseline
Current social schema already includes:
- posts table with post_type, content, cover_image_url, status
- post_activity_tags relation for activity linkage
- media_assets table for Cloudflare R2 asset tracking

Current limitation:
- only one image is directly represented on post via cover_image_url

## Decision Summary
Use unified post model with explicit media linking:
- Story Wall entries are Post rows with post_type MOMENT
- Multi-image support is implemented via new junction table post_media_assets
- media_assets remains source of truth for ownership and upload lifecycle

## Migration Plan

### Migration 1: Extend Post Type
Change:
- add MOMENT to post type enum

Why:
- avoid creating a separate Story Wall table
- keep one content lifecycle model

Validation impact:
- existing NOTICE, RECAP, BLOG behavior unchanged

### Migration 2: Support Optional Title for MOMENT
Change:
- make posts.title nullable

Why:
- moment uploads are caption-first and should not require formal titles

Compatibility:
- keep title required in request validation for non-moment post types
- enforce service-level rule:
  - BLOG, NOTICE, RECAP require title
  - MOMENT may omit title

### Migration 3: Add Post-Media Junction Table
Create table: post_media_assets

Suggested columns:
- id: bigint primary key
- post_id: int not null, foreign key to posts.id on delete cascade
- media_asset_id: uuid not null, foreign key to media_assets.id on delete restrict
- order_index: int not null default 0
- created_at: timestamptz not null default now()

Suggested constraints:
- unique(post_id, media_asset_id)
- check(order_index >= 0)

Suggested indexes:
- index on post_id, order_index
- index on media_asset_id

Why restrict delete on media_assets:
- prevent accidental asset deletion while still linked to a post

### Migration 4: Add Read Performance Indexes
Add or confirm indexes:
- posts(post_type, status, created_at)
- post_activity_tags(activity_id, post_id)
- post_media_assets(post_id, order_index)

Why:
- activity gallery query filters by post type/status/activity, then needs ordered images

## Query Model After Migration

### Activity Gallery Query
Filter:
- post_type = MOMENT
- status = PUBLISHED
- tagged to target activity

Projection:
- first image for grid preview
- post id for click-through to detail
- author and created_at metadata

### Post Detail Query
Load:
- post core fields
- ordered image list via post_media_assets
- likes and activity tags

## Data Backfill Strategy
Backfill existing posts with cover_image_url only:

Option A (recommended): no historical backfill
- keep cover_image_url support for legacy posts
- new moment posts use post_media_assets

Option B (strict normalization): backfill where possible
- map cover_image_url to existing media_assets.public_url
- create post_media_assets row with order_index 0

Recommendation:
- start with Option A to reduce migration risk
- keep compatibility in serializers during transition

## API and Schema Contract Impact
Expected contract changes:
- PostType includes MOMENT
- post create payload for MOMENT accepts media_asset_ids
- post response includes ordered images array
- title optional only for MOMENT

Service invariants:
- only READY assets can be linked
- uploader/ownership checks must pass before linking
- duplicate media ids in one post request rejected

## Rollout Strategy
Phase 1:
- deploy schema changes behind feature flag for MOMENT creation

Phase 2:
- enable backend MOMENT create/list/detail paths
- keep legacy cover_image_url behavior for old posts

Phase 3:
- enable frontend Story Wall gallery and detail navigation

Phase 4:
- add orphan cleanup worker and monitoring

## Rollback Strategy
If feature must be rolled back:
- disable MOMENT endpoint paths first
- keep schema in place to avoid destructive rollback
- do not drop post_media_assets in hot rollback

Reason:
- non-destructive rollback is safer under active writes

## Acceptance Criteria
- MOMENT posts can be created with multiple images
- Activity gallery can render image-first cards from MOMENT posts
- Clicking image opens full post detail with ordered image list
- Existing BLOG/NOTICE/RECAP flows remain unaffected
- No orphan-link integrity violations in post-media relations
