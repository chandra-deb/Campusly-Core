# Student Journey

## Why this chapter matters

The student journey is the highest-frequency path in CAMS and the one most
directly tied to trust. If students cannot understand their registration state,
attendance proof, or participation history, the rest of the platform loses
credibility.

This chapter follows the student from account readiness to verified
participation evidence, including the edge cases students feel first.

## User goals and UX pain points

Student goals:

- Discover relevant activities quickly and understand eligibility.
- Register with confidence that seat allocation is fair.
- Prove attendance without paper cards or manual signatures.
- Track personal participation history for scholarship and portfolio use.

Student-facing pain points the system must reduce:

- "I clicked register and now my status looks inconsistent."
- "I was waitlisted, but I do not know whether I can still act."
- "The QR says expired even though I am in the room."
- "I attended, but I need reliable evidence later for evaluation."

## User journey and key states

1. Account and identity readiness: student verifies email, logs in, and accesses student-scoped endpoints.
2. Activity discovery and detail check: student opens activity detail and sees current user state and allowed actions.
3. Registration decision and visible outcome: depending on policy, the student is placed into `REGISTERED`, `WAITING`, or `PENDING_APPROVAL`.
4. Pending synchronization window (high-traffic path): right after atomic registration, state can be shown as pending while Redis and PostgreSQL synchronize.
5. Attendance execution: student scans time-bound QR windows and receives immediate eligibility and duplicate-check feedback.
6. Participation proof and progress tracking: student reviews attendance progress and history through personal views.

Common edge states students feel directly:

- Registration window closed or capacity fully consumed.
- Waitlist position changes after withdrawals or processing jobs.
- Temporary `is_pending` state after successful registration response.
- Attendance window not yet open, expired, manually closed, or already scanned.

## How CAMS solves it (feature and API behavior)

Student flow is implemented through consistent student-facing APIs and
role-aware behavior:

- Identity and profile access:
  `GET /auth/me` and student `/me` namespace establish role context and return student-linked data without exposing student ID in URLs.
- Registration actions:
  `POST /api/activities/{id}/register`, `POST /api/activities/{id}/withdraw`, `POST /api/activities/{id}/waitlist/leave`, and `PATCH /api/activities/{id}/registrations/me/pending-answers`.
- Student detail read model:
  `GET /api/activities/{id}/for-student` overlays durable DB state with fresher Redis receipt when needed and exposes `is_pending` explicitly.
- Attendance actions:
  `GET /attendance/check?token=...` and `POST /attendance/mark` validate token, registration, window timing, and duplicate scan rules.
- Participation review:
  attendance progress and personal activity history are surfaced in student views to replace fragile paper-based evidence.

UX impact:

- Faster feedback under load without hiding eventual consistency.
- Clearer student action boundaries (`can_withdraw`, `can_leave_waitlist`) in time-sensitive windows.
- Stronger attendance trust with anti-replay and duplicate-prevention logic.

## Design trade-offs and key decisions

- Hybrid registration path (ADR-0011):
  very fast intake for burst traffic plus transactional policy flows for track and team complexity.
- Pending-state overlay (ADR-0019):
  prefer user-facing freshness after registration while signaling temporary synchronization via `is_pending`.
- Attendance token strategy (ADR-0017):
  short database-backed tokens as primary path, signed JWT fallback for compatibility.
- Session completion strictness:
  requiring all windows for a session improves anti-cheat confidence but can feel strict for late arrivals.
- Safety locks near transition periods:
  short action lock periods reduce inconsistent operations but may surprise students without clear messaging.

## What can evolve next

- Add timeline-first status explanations in student detail (for example:
  "registered pending sync", "waitlist promoted", "window closed").
- Add optional notifications for registration transitions and attendance windows.
- Add stronger identity assurance options for high-stakes activities (device binding or step-up verification).
- Add policy-aware guidance text per activity so students understand constraints before clicking register.

## Read deeper

- [Authentication feature](../../features/authentication.md)
- [Users and students feature](../../features/users-students.md)
- [Activity registration feature](../../features/activity-registration.md)
- [Registration feature](../../features/registration.md)
- [Attendance feature](../../features/attendance.md)
- [Volunteer operations feature](../../features/volunteer-operations.md)
- [Activity registration architecture](../../architecture/activity-registration.md)
- [Attendance architecture](../../architecture/attendance.md)
- [Attendance token security architecture](../../architecture/attendance-token-security.md)
- [ADR-0011 Hybrid Registration Architecture](../../decisions/0011-hybrid-activity-registration-architecture.md)
- [ADR-0019 Pending State Overlay](../../decisions/0019-redis-first-read-model-and-pending-state-overlay-for-student-activity-detail.md)
- [ADR-0017 Attendance Token Strategy](../../decisions/0017-attendance-token-strategy-short-db-token-primary-with-jwt-fallback.md)


## Chapter Navigation

- Previous: [Feature Map At A Glance](04-feature-map.md)
- Next: [President Journey](02-president-journey.md)
