# ADR-0013: Team Registration Architecture and Capacity Semantics

## Status

Accepted

## Date

2026-04-03

## Context

The registration domain supports both individual and team participation. Team-enabled tracks need different guarantees than individual flows:

1. Teams must be admitted or waitlisted as a complete unit.
2. Capacity checks must prevent partial team admission.
3. Team waitlist behavior must coexist with individual waitlist entries in the same track.
4. Approval and non-approval tracks must follow one consistent capacity contract.

Without explicit semantics, team registration can produce unfair outcomes (for example, admitting part of a team) and inconsistent state across team records and per-student registrations.

## Decision

We adopt the following team registration architecture and capacity semantics:

1. Team registration is track-scoped.
   - Team workflows are allowed only when `registration_tracks.team_mode_enabled = true`.
   - Team size constraints are enforced by both model constraints and service validation (`team_size_min`, `team_size_max`).

2. Capacity is all-or-nothing for teams.
   - Required slots are calculated as `1 + active_member_count` (leader plus non-left members).
   - If full team fit is not possible, no partial registrations are created.

3. Capacity decisions are made under track lock.
   - The track row is locked via `SELECT ... FOR UPDATE` before admission decision.
   - Current `REGISTERED` count for that track is used to decide approval or waitlist placement.

4. Approval policy is track-driven.
   - `requires_approval = true`: submission transitions to `PENDING_APPROVAL`.
   - `requires_approval = false`: submission immediately attempts approval path with capacity checks.

5. Team waitlist is atomic and team-native.
   - When capacity is insufficient and waitlist is allowed, team status becomes `WAITLISTED`.
   - Team waitlist does not create per-member rows in `registration_waitlist`.

6. Waitlist capacity is shared across individual and team demand.
   - Used waitlist slots are:
     - individual waiting count (`registration_waitlist` WAITING), plus
     - sum of sizes of all waitlisted teams in that track.
   - A team can only be waitlisted if its full size fits in remaining waitlist slots.

7. Promotion semantics are deterministic.
   - Earliest waitlisted team is chosen by `submitted_at`, then `created_at`, then `id`.
   - Promotion succeeds only when full team capacity is available.

8. Approval/promotion materializes per-student registrations.
   - One `activity_registrations` row is created for each participant (leader + members).
   - Team metadata and questionnaire snapshots are persisted in each participant record.

## Consequences

### Positive

- Prevents partial team admission and preserves team integrity.
- Provides clear, deterministic behavior for approval and promotion.
- Keeps capacity accounting explicit and track-local.
- Aligns team lifecycle (`FORMING`, `PENDING_APPROVAL`, `WAITLISTED`, `APPROVED`) with per-student registration records.

### Negative

- Shared waitlist accounting is more complex because team size and individual waitlist entries are combined.
- Team waitlist is represented in `teams` rather than a unified queue table, increasing cross-entity reasoning cost.
- Promotion may skip when only partial capacity opens, which can delay team movement.

## Alternatives Considered

1. Partial team admission.
   - Rejected because it breaks team semantics and creates inconsistent participant state.

2. Per-member waitlist rows for teams.
   - Rejected because it fragments a team into independent units and complicates fairness.

3. Separate team waitlist pool from individual waitlist pool.
   - Rejected for now; current product behavior uses a shared track-level capacity budget.

## Related

- Architecture: `../architecture/team-registration.md`
- Architecture: `../architecture/activity-registration.md`
- ADR-0011: `0011-hybrid-activity-registration-architecture.md`
- Service implementation: `../../app/services/team_registration_service.py`
- Track model constraints: `../../app/models/registration_track.py`