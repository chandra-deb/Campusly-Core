# Stamp Rules API

## Overview
Stamp endpoints support rule configuration, custom stamp-image attachment, student progress visibility, and president eligibility review.

## Endpoints

### POST /api/activities/{activity_id}/stamp-rules
Summary: Add a stamp rule to an activity.

Auth:
- President or Admin with activity modification permission.

Request Body:
| Field | Type | Required | Description |
|---|---|---|---|
| rule_type | string | Yes | SESSION_RANGE, ALL_SESSIONS, PER_SESSION, MANUAL |
| name | string | Yes | Unique rule name within activity |
| description | string | No | Rule description |
| required_sessions | int | Conditional | Required for SESSION_RANGE |
| from_session_number | int | Conditional | Required for SESSION_RANGE |
| to_session_number | int | Conditional | Required for SESSION_RANGE |
| dependent_on_rule_id | int | No | Optional prerequisite rule in same activity |
| stamp_image_asset_id | UUID | No | Optional READY image asset used as the rule's custom stamp image |

Key validation behavior:
- Activity must have at least one session.
- Multiple SESSION_RANGE rules are allowed.
- ALL_SESSIONS rules are allowed.
- Exactly one PER_SESSION rule is allowed per activity.
- MANUAL rule creation is currently disabled and returns validation error.
- If `stamp_image_asset_id` is provided, the asset must exist, be `READY`, have an `image/*` MIME type, and belong to the same organization or exact activity.

Response: 201 Created
Returns `StampRuleResponse`.

Response highlights:
- `stamp_image_asset_id`: linked media asset UUID or `null`
- `stamp_image_url`: derived public URL from the linked `MediaAsset`, or `null`

Errors:
- 400 Validation error
- 403 Authorization error
- 404 Activity or dependency rule not found

### PATCH /api/activities/{activity_id}/stamp-rules/{stamp_rule_id}
Summary: Update editable stamp-rule fields while the activity is still in draft.

Auth:
- President or Admin with activity modification permission.

Request Body:
| Field | Type | Required | Description |
|---|---|---|---|
| name | string | No | New unique rule name within activity |
| description | string or null | No | Update or clear the description |
| stamp_image_asset_id | UUID or null | No | Attach, replace, or clear the custom stamp image |

Key validation behavior:
- Only `DRAFT` activities allow stamp-rule updates.
- Rule names remain unique within the activity.
- Omitting `stamp_image_asset_id` leaves the current image unchanged.
- Sending `"stamp_image_asset_id": null` clears the linked image.
- If an asset ID is provided, the same READY/image/scope validation from create applies.

Response: 200 OK
Returns `StampRuleResponse`.

Errors:
- 400 Validation error
- 403 Authorization error
- 404 Activity or stamp rule not found

### GET /api/activities/{activity_id}/progress
Summary: Student attendance progress plus stamp status for one activity.

Auth:
- Student profile only.

Response highlights:
- stamp_status.rules: per-rule eligibility and issuance state.
- stamp_status.earned_stamps: all non-revoked stamps earned by this student for this activity.
- stamp_status.general_eligible_rule_ids: all eligible general rules.
- stamp_status.general_issued_rule_ids: issued general rules.
- stamp_status.general_pending_rule_ids: eligible but not yet issued general rules.

### GET /api/activities/{activity_id}/stamp-eligibility
Summary: President/Admin overview of stamp eligibility for all registered students.

Auth:
- President or Admin with activity modification permission.

Response highlights:
- students[].all_rules_evaluated: all rule evaluations per student.
- students[].general_eligible_rules: all eligible general rules.
- students[].general_issued_rule_ids: issued general rules.
- students[].general_pending_rule_ids: pending general rules.
- aggregate counters for issued/pending across general and per-session dimensions.

## Examples

### Example: Overlapping SESSION_RANGE rules
Rule A:
- from_session_number: 1
- to_session_number: 3
- required_sessions: 2

Rule B:
- from_session_number: 2
- to_session_number: 6
- required_sessions: 3

Both rules are valid if the referenced session numbers exist.

## Notes for Frontend
- Do not assume only one general rule can be eligible.
- Render all earned stamps from stamp_status.earned_stamps.
- Handle MANUAL creation errors as intentional temporary behavior.
- Prefer `stamp_image_url` when present and fall back to the default generic stamp icon when it is `null`.
- Use the rule name as fallback alt text if no dedicated accessibility label exists.
