# Stamps and Certificates

## Summary
The stamp system evaluates attendance against activity-wide stamp rules and tracks earned stamps per student. Rules can be combined to support flexible participation logic, including overlapping session ranges, per-session issuance, and optional custom stamp images backed by uploaded media assets.

## Problem
University activities need a transparent way to reward participation quality, not only simple check-in presence.

Core gaps this feature solves:
- Multi-day participation needs rule-based validation.
- Presidents need visibility into who is eligible before issuance workflows.
- Students need clear progress and earned-stamp feedback per activity.

## Solution
Stamp logic is rule-driven and activity-wide.

Current behavior:
- Multiple SESSION_RANGE rules are supported per activity.
- ALL_SESSIONS rules are supported per activity.
- Exactly one PER_SESSION rule is allowed per activity.
- MANUAL rule creation is temporarily disabled until manual issuance and audit constraints are finalized.
- A stamp rule may optionally reference one uploaded `MediaAsset` as its custom display image.

Eligibility is evaluated against completed sessions, where a session is complete only when all windows in that session are scanned.

## User Flow
1. President creates sessions for an activity.
2. President optionally uploads a custom stamp image through the media upload flow.
3. President configures stamp rules on the activity and may attach the uploaded image.
4. While the activity is still `DRAFT`, president may replace or clear the image.
5. Students attend and complete session windows.
6. System evaluates each student against all configured rules.
7. President reviews eligibility and issued/pending counts.
8. Student progress page shows rule status and all earned stamps for that activity.

## Technical Details
### Rule Scope
- Rules belong to activity_id and are not session-owned rows.
- SESSION_RANGE rules validate requested ranges against existing session numbers.
- Optional custom images are stored in `media_assets`; stamp rules only keep a nullable foreign key reference.

### Rule Validation Constraints
- Activity must have at least one session before adding any stamp rule.
- Rule names must be unique within an activity.
- PER_SESSION rule is unique per activity.
- MANUAL creation currently returns a validation error by design.
- If a custom image is attached, the asset must be `READY`, must be an image MIME type, and must belong to the same organization or exact activity.
- Rule image changes are allowed only while the parent activity remains `DRAFT`.

### Custom Stamp Image Flow
1. Frontend requests a media presigned upload URL with organization/activity context.
2. Frontend uploads bytes directly to R2.
3. Frontend confirms the media asset so its status becomes `READY`.
4. Frontend sends that `asset_id` as `stamp_image_asset_id` when creating or updating the rule.
5. API responses expose the derived `stamp_image_url` for rendering.

### Student Progress Payload
Student stamp status now includes:
- Aggregate eligibility and pending counts.
- Rule-by-rule status.
- General-rule aggregate sets:
  - general_eligible_rule_ids
  - general_issued_rule_ids
  - general_pending_rule_ids
- earned_stamps list (all non-revoked stamps in this activity context).

### Eligibility Aggregation
General rules are evaluated independently. A student may be eligible for multiple general rules in the same activity.

## Future Considerations
- Re-enable MANUAL rules after finalizing issuance permissions and audit policy.
- Add DB-level uniqueness and integrity constraints for stamp issuance hardening.
- Add per-session provenance field for PER_SESSION stamp auditability.
- Add optional alt text if the product wants rule-specific accessibility copy beyond the rule name.
- Snapshot image metadata onto issued `Stamp` records if post-publish visual history ever needs to be preserved.
