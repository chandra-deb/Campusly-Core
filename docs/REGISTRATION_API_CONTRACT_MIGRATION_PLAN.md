# Registration API Contract Migration Plan

## Objective
Make registration behavior explicit at API level by separating:
- Atomic activity-level registration
- Track-based registration
- Team registration

This removes hidden behavior from a single mixed endpoint and makes frontend integration safer.

## Current State
The legacy endpoint POST /activities/{activity_id}/register supports two behaviors:
- No body: atomic registration path (Redis + Lua)
- With body { track_id, answers }: track-based path (PostgreSQL lock path)

This dual mode is functional but ambiguous for clients and harder to test/document.

## Target Contract
### Student Registration Endpoints
1. POST /activities/{activity_id}/registrations/atomic
- Purpose: explicit atomic fast-path registration
- Request body: none
- Query: invite (optional)
- Behavior: Redis-first atomic flow

2. POST /activities/{activity_id}/registrations/tracks
- Purpose: explicit track-based registration
- Request body: RegisterForTrackRequest
- Query: invite (optional)
- Behavior: track policy evaluation (approval/capacity/waitlist)

3. Existing team endpoints remain unchanged
- POST /activities/{activity_id}/teams
- POST /activities/{activity_id}/teams/join
- POST /activities/{activity_id}/teams/{team_id}/submit
- Plus review endpoints

### Compatibility Endpoint (Temporary)
POST /activities/{activity_id}/register remains available but deprecated.
- If body is absent: delegates to atomic flow
- If body is present: delegates to track flow

## What Has Been Implemented (Phase 1)
1. Added explicit atomic endpoint:
- POST /activities/{activity_id}/registrations/atomic

2. Added explicit track endpoint:
- POST /activities/{activity_id}/registrations/tracks

3. Marked legacy mixed endpoint as deprecated:
- POST /activities/{activity_id}/register

No business logic changed in service layer; only API contract clarity improved.

## Rollout Plan
### Phase 1: Introduce and Deprecate (Done)
- Add explicit endpoints.
- Keep old endpoint as compatibility adapter.
- Mark old endpoint deprecated in OpenAPI.

### Phase 2: Frontend Migration
- Mobile/web clients stop calling /register.
- Use activity detail has_tracks to choose endpoint:
  - has_tracks=false -> /registrations/atomic
  - has_tracks=true -> /registrations/tracks
- For team_mode_enabled tracks, use team endpoints only.

### Phase 3: Monitoring Window (1-2 releases)
- Track request counts for:
  - /activities/{id}/register
  - /activities/{id}/registrations/atomic
  - /activities/{id}/registrations/tracks
- Ensure legacy usage is near zero before removal.

### Phase 4: Remove Legacy Endpoint
- Remove /activities/{id}/register route.
- Publish migration cutoff in release notes.
- Keep response semantics identical on explicit endpoints.

## Frontend Decision Logic
1. Fetch activity details.
2. If has_tracks is false: call atomic endpoint.
3. If has_tracks is true:
- Fetch tracks.
- If selected track.team_mode_enabled is true: use team endpoints.
- Else: call track endpoint with track_id + answers.

## Error Handling Contract (Unchanged)
- 400: ValidationError
- 403: AuthorizationError
- 404: NotFoundError
- 409: ConflictError

Error response body shape:
{
  "detail": "Error message"
}

## Request/Response Examples
### Atomic
POST /activities/48/registrations/atomic

Response 201:
{
  "status": "REGISTERED",
  "ticket_number": 1203,
  "waitlist_position": null,
  "registered_at": "2026-04-07T10:20:30Z",
  "activity_id": 48,
  "student_id": 301,
  "message": "Successfully registered.",
  "is_priority_activity": false,
  "is_student_priority": false,
  "final_position_at": null,
  "used_member_invite": false
}

### Track-Based
POST /activities/48/registrations/tracks
Body:
{
  "track_id": 2,
  "answers": {
    "motivation": "I want to contribute.",
    "availability": ["Day 1", "Day 2"]
  }
}

Response 201 (approval-required track):
{
  "status": "PENDING_APPROVAL",
  "ticket_number": 912,
  "waitlist_position": null,
  "registered_at": "2026-04-07T10:20:30Z",
  "activity_id": 48,
  "student_id": 301,
  "message": "Application submitted. Waiting for president approval.",
  "is_priority_activity": false,
  "is_student_priority": false,
  "final_position_at": null,
  "used_member_invite": false
}

## Implementation References
- app/api/endpoints/activities.py
- app/services/registration_service.py
- app/services/activity_service.py
- app/api/endpoints/team_registration.py

## Testing Checklist
1. Atomic endpoint returns same payload semantics as legacy no-body mode.
2. Track endpoint returns same payload semantics as legacy with-body mode.
3. Legacy endpoint still works for both modes during migration window.
4. Team-mode track cannot register via track endpoint and returns validation error.
5. OpenAPI shows legacy endpoint as deprecated.

## Notes
- This migration is API-contract focused and intentionally keeps internal service behavior unchanged.
- Future enhancement: split response models so atomic and track flows are represented with dedicated response types for stronger schema guarantees.
