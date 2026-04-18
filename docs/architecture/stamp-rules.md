# Stamp Rules Architecture

## Purpose
This document defines the current stamp-rule architecture and clarifies service-layer semantics for eligibility and aggregation.

## Domain Scope
Stamp rules are activity-wide policy objects.

Model-level shape:
- stamp_rules.activity_id defines ownership scope.
- Rules can reference other rules via dependent_on_rule_id.
- Rules can optionally reference `media_assets.id` via `stamp_image_asset_id`.
- Stamps reference student_id, activity_id, and stamp_rule_id.

## Rule Types and Current Constraints
- SESSION_RANGE: supported, multiple per activity.
- ALL_SESSIONS: supported.
- PER_SESSION: supported, currently one rule per activity.
- MANUAL: temporarily disabled at service validation level.

## Evaluation Semantics
### Session Completion
A session is counted as completed only when all windows in that session are scanned by the student.

### General Rules
General rules are evaluated independently. A student may be eligible for multiple general rules in one activity.

### Per-Session Rule
Per-session eligibility is session-count based and currently summarized by the configured PER_SESSION rule.

## API Contract Implications
- Student progress returns all earned stamps, not a single deduplicated general outcome.
- Eligibility responses return issued and pending general rule ID lists.
- Clients should display aggregate status plus per-rule detail.
- Activity detail responses may include `stamp_image_asset_id` and derived `stamp_image_url` on each rule.
- Custom stamp images are not stored as raw URLs on stamp rules; `MediaAsset.public_url` remains the source of truth.

## Custom Image Attachment Rules
- The asset must be `READY`.
- The asset MIME type must start with `image/`.
- The asset must belong to the same organization or exact activity scope as the rule's activity.
- The linked image may be attached, changed, or cleared only while the activity is still `DRAFT`.
- If the media asset is deleted later, `ON DELETE SET NULL` clears the rule reference and the API returns `stamp_image_url = null`.

## Deferred Database Hardening
The following are intentionally deferred and tracked in project TODOs:
- Unique active issuance constraint for student + rule.
- Unique rule name per activity at DB level.
- Optional source session reference for PER_SESSION stamp provenance.
- Cross-table integrity guard ensuring stamp.activity_id matches stamp_rule.activity_id.

## Trade-offs
Current design prioritizes fast behavior alignment at service/schema level without migration overhead. This enables immediate product iteration while keeping DB hardening work explicitly queued.
