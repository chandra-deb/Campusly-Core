# Member Invite Link Priority Registration

## Summary

The member invite feature lets organizers generate a secret activity-specific link that gives verified organization members higher registration priority treatment.

The flow has two goals:
- Keep registration fair for general users.
- Provide controlled priority for the organizing group without creating a separate private registration endpoint.

## Problem

Presidents often need to give their own organization members early or stronger placement, but a plain public registration endpoint cannot distinguish valid members from non-members who receive forwarded links.

Without server-side invite validation:
- Anyone with the link could claim priority.
- Organizers cannot rotate or revoke leaked links quickly.
- There is no audit trail for how many registrations used member-priority access.

## Solution

CAMS implements an activity-scoped secret token flow:

- President/Admin generates an invite token for a specific activity.
- Student registers through the normal registration endpoint with `?invite=<token>`.
- Backend validates both token match and active organization membership.
- Valid usage is persisted via `used_member_invite=true` for analytics and downstream ranking behavior.
- Regenerating or revoking invalidates old links immediately.

## User Flow

### Organizer Flow (President/Admin)

1. Open the target activity.
2. Generate invite link from activity management.
3. Share link with organization members.
4. Optionally view usage count.
5. Regenerate or revoke if leaked or no longer needed.

### Student Member Flow

1. Open shared invite URL (`/activities/{id}/register?invite=<token>`).
2. Submit normal registration.
3. Backend validates:
   - token belongs to this activity,
   - student is an active organization member.
4. Registration proceeds through normal registration logic with invite usage flag enabled.

### Failure Cases

- Invalid or stale token: registration is blocked.
- Activity has no active invite token: registration is blocked.
- Student is not an active member of the organizing organization: registration is blocked.

## Technical Details

### API Surface

Organizer endpoints:
- `POST /api/activities/{activity_id}/member-invite` (generate/regenerate)
- `GET /api/activities/{activity_id}/member-invite` (current token metadata + usage)
- `DELETE /api/activities/{activity_id}/member-invite` (revoke)

Student endpoint integration:
- `POST /api/activities/{activity_id}/register?invite=<token>`

Authorization:
- Organizer endpoints require activity modification permission (President of owning org or Admin).
- Student registration still requires authenticated student context.

### Data Model

Activity-level fields:
- `activities.member_invite_token`
- `activities.member_invite_created_at`

Registration-level tracking:
- `activity_registrations.used_member_invite`

This separation allows:
- Token lifecycle management at activity scope.
- Invite usage analytics at registration scope.

### Validation Rules

Invite generation is allowed only when:
- activity status is `PUBLISHED`, and
- registration has not already closed.

Invite usage on registration requires:
- token exact match with current activity token, and
- positive organization membership check through active org role.

### Priority Behavior

Current implementation has two layers:

1. Invite usage marker:
   - `used_member_invite=true` is recorded when validation passes.

2. Final ranking behavior (priority-finalization path):
   - In scheduler finalization, sort precedence is:
     - member invite usage first,
     - then department priority,
     - then registration timestamp (FCFS within each tier).

Important scope note:
- This ranking behavior is applied in the priority finalization workflow used for activities with department-priority finalization.

### Usage Metrics

`GET /member-invite` returns `usage_count` based on registrations that are:
- `used_member_invite=true`, and
- currently in `REGISTERED` status.

## Future Considerations

- Hash invite tokens at rest instead of storing raw token values.
- Add token expiration and/or one-time invite variants.
- Add per-token audit logs (who generated, regenerated, revoked, and when).
- Extend invite-priority handling for waitlist records where needed.
- Move invite base URL from service constant to environment/config.
