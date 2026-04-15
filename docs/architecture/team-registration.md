# Team Registration Architecture

## Summary

Team registration in CAMS is a track-scoped workflow for activities that require group participation.

- Teams are created and managed under a specific registration track.
- Capacity decisions are made for the full team as one unit.
- Approval and waitlist behavior are track-driven.
- Team approval produces per-student records in `activity_registrations` for leader and members.

> Decision context: see [ADR-0013: Team Registration Architecture and Capacity Semantics](../decisions/0013-team-registration-architecture-and-capacity-semantics.md).

This architecture is implemented primarily in:

- `app/api/endpoints/team_registration.py`
- `app/services/team_registration_service.py`
- `app/models/team.py`
- `app/models/registration_track.py`
- `app/services/registration_service.py` (integration points)

## Problem Statement

Individual registration is not enough for competition-style and collaborative activities.

The system must support:

- Team formation before submission.
- Separate questionnaire ownership:
  - Leader-owned team answers.
  - Member-owned answers.
- Minimum and maximum team size constraints.
- Optional manual approval by president/admin.
- Fair capacity handling when only full-team admission is allowed.

## Scope And Boundaries

Team registration is enabled per track using `registration_tracks.team_mode_enabled`.

- If a track is team-enabled, individual track registration is blocked.
- Team mode uses PostgreSQL transactional logic, not Redis Lua atomic intake.
- Team waitlist uses `teams.status = WAITLISTED` (no `registration_waitlist` rows for teams).

## Runtime Components

```mermaid
flowchart TD
  A["Student Leader"] -->|Create Team| B["POST /api/activities/:activity_id/teams"]
  C["Student Member"] -->|Join by Token| D["POST /api/activities/:activity_id/teams/join"]
  B --> E["TeamRegistrationService"]
  D --> E
  E --> F[("teams")]
  E --> G[("team_members")]

  H["Leader Submit"] --> I["POST /api/activities/:activity_id/teams/:team_id/submit"]
  I --> E
  E --> J[("registration_tracks")]

  K["President/Admin Review"] --> L["POST /api/activities/:activity_id/teams/:team_id/approve or reject"]
  L --> E
  E --> M[("activity_registrations")]
  E --> N[("registration_waitlist")]

  O["Withdraw/Cancel in main registration flow"] --> P["RegistrationService._promote_from_waitlist"]
  P -->|if no individual waitlist entry| E
```

## Data Model Contracts

### Track-Level Configuration (`registration_tracks`)

Team behavior is driven by track fields:

- `team_mode_enabled`
- `team_size_min`
- `team_size_max`
- `team_questions_schema`
- `member_questions_schema`
- `requires_approval`
- `max_participants`
- `has_waitlist`
- `waitlist_max`

Important DB guardrails:

- Team bounds constraint enforces:
  - Team mode OFF: team fields must be null.
  - Team mode ON: size bounds must exist and satisfy `team_size_min >= 2` and `team_size_max >= team_size_min`.

### Team Aggregate (`teams`)

Key fields:

- Identity: `id`, `activity_id`, `track_id`, `leader_student_id`
- Collaboration: `team_name`, `join_token`
- State: `status` (`FORMING`, `PENDING_APPROVAL`, `WAITLISTED`, `APPROVED`, `REJECTED`, `CANCELLED`)
- Questionnaire: `team_answers`, `team_answers_submitted_at`
- Review: `reviewed_by`, `reviewed_at`, `review_note`
- Audit: `created_at`, `updated_at`, `submitted_at`

Indexes and constraints:

- `uq_teams_join_token`
- `idx_teams_activity_track_status`
- `idx_teams_leader_status`
- FK pair constraint binds `activity_id + track_id` to `registration_tracks`.

### Team Members (`team_members`)

Each non-leader participant has one member row:

- `team_id`, `student_id`
- `status` (`COMPLETED`, `LEFT`)
- `answers`, `answers_submitted_at`

Constraint:

- `uq_team_members_team_student`

## Permission Model

### Student Operations

Student-only dependencies (`get_student_profile`) protect:

- Team creation
- Join by token
- Leader/member answer updates
- Team submission
- Team self-view

### Reviewer Operations

Activity ownership dependency (`ActivityPermissionVerifier.verify_modification_permission`) protects:

- Team listing
- Pending queue listing
- Team approve/reject

Admins are always allowed. Presidents are scoped to the organization that owns the activity.

## API Surface

### Student Endpoints

- `POST /api/activities/{activity_id}/teams`
- `POST /api/activities/{activity_id}/teams/join`
- `PATCH /api/activities/{activity_id}/teams/{team_id}/leader-answers`
- `PATCH /api/activities/{activity_id}/teams/{team_id}/members/me/answers`
- `POST /api/activities/{activity_id}/teams/{team_id}/submit`
- `GET /api/activities/{activity_id}/teams/{team_id}/me`

### President/Admin Endpoints

- `GET /api/activities/{activity_id}/teams`
- `GET /api/activities/{activity_id}/teams/pending`
- `POST /api/activities/{activity_id}/teams/{team_id}/approve`
- `POST /api/activities/{activity_id}/teams/{team_id}/reject`

## Core Lifecycle

```mermaid
stateDiagram-v2
    [*] --> FORMING
    FORMING --> PENDING_APPROVAL: submit + requires_approval
    FORMING --> APPROVED: submit + no approval + capacity fits
    FORMING --> WAITLISTED: submit + no approval + full + waitlist fits
    PENDING_APPROVAL --> APPROVED: reviewer approve + capacity fits
    PENDING_APPROVAL --> WAITLISTED: reviewer approve + full + waitlist fits
    PENDING_APPROVAL --> REJECTED: reviewer reject
    WAITLISTED --> APPROVED: later promotion when capacity opens
```

### 1. Create Team

`TeamRegistrationService.create_team`:

1. Validates activity exists and registration window is open.
2. Validates track exists, belongs to activity, is active, and is team-enabled.
3. Prevents duplicate participation in the same track (registration, leader role, or member role).
4. Validates leader team-level answers against `team_questions_schema`.
5. Creates team in `FORMING` with generated `join_token`.

### 2. Join Team

`TeamRegistrationService.join_team`:

1. Resolves team by `activity_id + join_token`.
2. Requires team status `FORMING`.
3. Blocks leader from joining via invite link.
4. Enforces max team size.
5. Validates member answers against `member_questions_schema`.
6. Inserts `team_members` row with status `COMPLETED`.

### 3. Update Answers (Before Submission)

- Leader can update only team-level answers.
- Member can update only their own answers.
- Both require team status `FORMING`.

### 4. Submit Team

`TeamRegistrationService.submit_team`:

1. Requires caller to be leader.
2. Requires team status `FORMING`.
3. Re-validates registration window.
4. Enforces `team_size_min` and `team_size_max`.
5. Re-validates leader/member questionnaires.
6. Branches:
   - `requires_approval = true` -> `PENDING_APPROVAL`
   - `requires_approval = false` -> immediate capacity decision

### 5. Approve/Reject Team

`approve_team` supports `PENDING_APPROVAL` and `WAITLISTED`.

- Approve path calls `_create_registrations_for_approved_team`.
- Reject path transitions team to `REJECTED` and stores reviewer note.

## Capacity And Waitlist Algorithm

Team approval is all-or-nothing.

Inside `_create_registrations_for_approved_team`:

1. Load and lock track row (`SELECT ... FOR UPDATE`).
2. Compute `slots_needed = leader + active_members`.
3. Compute current registered count for the track.
4. If not enough capacity:
   - If waitlist disallowed -> fail.
   - If waitlist allowed:
     - Compute current individual waiting slots (`registration_waitlist`).
     - Compute current team waitlisted slots (`teams` with `WAITLISTED`, summed by team size).
     - If total waitlist slots exceed `waitlist_max` -> fail.
     - Else set team status to `WAITLISTED`.
5. If capacity fits, create one `activity_registrations` row per student and set team `APPROVED`.

This guarantees partial-team registration never happens.

## Integration With Main Waitlist Promotion

When a registered individual withdraws or is cancelled, `RegistrationService._promote_from_waitlist` runs.

- It promotes FIFO individual waitlist first.
- If no individual waitlist entry exists for that track, it attempts one team promotion via:
  - `TeamRegistrationService.promote_waitlisted_team_if_possible`

Team promotion ordering:

- `submitted_at` ASC
- then `created_at` ASC
- then `id` ASC

## Consistency And Transactions

Team operations are DB-first and transaction-based:

- Team create/join/update/submit each commit state changes directly.
- Approval and registration row creation happen in one DB transaction.
- Track row locking serializes capacity decisions for team approvals.

Unlike Redis atomic registration, team mode does not rely on stream-based eventual persistence.

## Validation Rules (Current)

Questionnaire validation reuses shared rules from `RegistrationService._validate_questionnaire_answers`:

- Required fields must be present.
- Unknown keys are rejected.
- Value types must match schema type.
- Choice fields must use declared options.

Duplicate protection checks:

- Existing `REGISTERED` or `PENDING_APPROVAL` registration in same track.
- Existing active team leadership in same track.
- Existing active team membership in same track.

## Known Limitations And Risks

1. Team join and answer-update flows enforce `FORMING` status, but do not independently enforce registration window timestamps.
2. There is no public endpoint yet for members/leaders to leave a team, although model status supports `LEFT`/future cancellations.
3. Pre-check duplicate logic is track-scoped, while final registration uniqueness is activity-scoped (`activity_id + student_id`), so cross-track edge cases can fail late at insert time.
4. Automated tests currently emphasize individual waitlist flows; dedicated team-mode integration coverage is limited.
5. Member-invite priority links are part of individual registration flow and are not applied in team mode.

## Related Documents

- `docs/architecture/activity-registration.md`
- `docs/features/activity-registration.md`
- `docs/features/registration.md`
- `docs/decisions/0011-hybrid-activity-registration-architecture.md`
- `docs/decisions/0012-registration-consistency-hardening-roadmap.md`
