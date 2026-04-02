# Activity Registration

## Summary

The Activity Registration feature lets students join activities through one consistent experience while still supporting different policies such as approval-required tracks, waitlists, and team-based participation.

This document is intentionally behavior-focused. For implementation internals, see:
- `docs/architecture/activity-registration.md`
- `docs/decisions/0011-hybrid-activity-registration-architecture.md`
- `docs/decisions/0012-registration-consistency-hardening-roadmap.md`

## Problem

Campus activities are not all the same:
- Some activities need fast first-come-first-served registration.
- Some need manual review before acceptance.
- Some require team formation before submission.
- All of them need clear status communication to students.

Without one coherent flow, students and organizers get confused by inconsistent outcomes and unclear next steps.

## Solution

CAMS provides a single registration feature with policy-driven behavior:
- Students register from one primary entry point.
- Activity tracks define whether registration is direct, approval-based, or team-based.
- Waitlist behavior is automatic when capacity is full.
- Presidents/Admins can review, approve, reject, or cancel according to role permissions.
- Students can always see a current registration state and allowed next actions.

## User Flow

### Student: Individual registration

1. Student opens an activity and starts registration.
2. Student selects a track when multiple tracks are available.
3. Student submits required answers if the track has a questionnaire.
4. System returns one of the visible outcomes:
   - `REGISTERED`
   - `WAITING`
   - `PENDING_APPROVAL`
5. Student can later:
   - withdraw if policy allows,
   - leave waitlist if still waiting,
   - edit pending answers before review/closure window ends.

### Student: Team registration

1. Team leader creates a team under a team-enabled track.
2. Members join using the join token/link.
3. Leader submits the team once team requirements are met.
4. System places the team in one of the states:
   - `PENDING_APPROVAL`
   - `APPROVED`
   - `WAITLISTED`
5. Team members can track team status from the team endpoints.

### President/Admin: Review and control

1. Organizer manages track settings (capacity, waitlist, approval rule, questionnaire).
2. Organizer reviews pending individual or team applications.
3. Organizer approves or rejects applications.
4. Organizer may cancel registrations when operationally required.

## Technical Details

### Role boundaries

- Student:
  - register,
  - withdraw,
  - leave waitlist,
  - update pending answers,
  - view personal status.
- President/Admin:
  - configure tracks,
  - review pending applications,
  - approve/reject,
  - cancel registrations.

### Core business rules

- One student can have at most one active registration identity per activity.
- Team-enabled tracks must use team endpoints, not individual registration endpoints.
- Approval-required tracks do not immediately grant `REGISTERED`.
- Waitlist behavior is FIFO for individual promotions.
- In track-based flows, waitlist promotion is scoped to the same `track_id`.
- MVP guardrail: do not combine `priority_departments` with multi-track activities.
- Withdrawal and waitlist leave can be blocked near event start by lockdown policy.
- Registration window and activity publication rules are always enforced.

### User-visible state model

Individual states:
- `PENDING_APPROVAL`
- `REGISTERED`
- `REJECTED`
- `WITHDRAWN`
- `CANCELLED`

Waitlist states:
- `WAITING`
- `PROMOTED`
- `EXPIRED`
- `CANCELLED`

Team states:
- `FORMING`
- `PENDING_APPROVAL`
- `WAITLISTED`
- `APPROVED`
- `REJECTED`
- `CANCELLED`

### API surfaces (feature-level map)

Student flows:
- `POST /api/activities/{id}/register`
- `POST /api/activities/{id}/withdraw`
- `POST /api/activities/{id}/waitlist/leave`
- `PATCH /api/activities/{id}/registrations/me/pending-answers`
- `GET /api/activities/{id}/for-student`

Organizer flows:
- `GET /api/activities/{id}/tracks`
- `POST /api/activities/{id}/tracks`
- `PATCH /api/activities/{id}/tracks/{track_id}`
- `GET /api/activities/{id}/registrations/pending`
- `POST /api/activities/{id}/registrations/{registration_id}/approve`
- `POST /api/activities/{id}/registrations/{registration_id}/reject`

Team flows:
- `POST /api/activities/{id}/teams`
- `POST /api/activities/{id}/teams/join`
- `POST /api/activities/{id}/teams/{team_id}/submit`
- `GET /api/activities/{id}/teams/{team_id}/me`
- `GET /api/activities/{id}/teams/pending`
- `POST /api/activities/{id}/teams/{team_id}/approve`
- `POST /api/activities/{id}/teams/{team_id}/reject`

For complete request/response contracts, see `docs/api/activities.md` and `docs/api/registration.md`.

## Future Considerations

- Improve UX clarity for mixed outcomes across multiple tracks in one activity.
- Expose clearer student timeline messaging for transitions such as waitlist promotion and approval decisions.
- Add richer organizer analytics specific to conversion funnel:
  - started registration,
  - submitted registration,
  - approved/rejected,
  - waitlist promoted.
- Continue reliability hardening based on ADR-0012 roadmap.

## Related Documents

- Architecture: `docs/architecture/activity-registration.md`
- Design spec: `docs/designs/multitrack_activity_registration.md`
- Member invite flow: `docs/features/member-invite-link.md`
- ADR-0007: `docs/decisions/0007-atomic-registration-vending-machine.md`
- ADR-0011: `docs/decisions/0011-hybrid-activity-registration-architecture.md`
- ADR-0012: `docs/decisions/0012-registration-consistency-hardening-roadmap.md`
- Priority finalization: `docs/features/priority-registration-finalization.md`
