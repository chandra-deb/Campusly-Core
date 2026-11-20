# M1 Handoff — Activity Messaging (compact state snapshot)

**Created:** 2026-11-21. Read this first in a fresh session, before making code changes.
**Source of truth order:** repository code > approved spec/ADR > engineering docs.

**Subsequent M1 work:** This handoff records the pre-implementation state. See the [implementation and verification record](M1_IMPLEMENTATION.md) for the local feature branch, evidence and pending owner gates.

## 1. Milestone state

- **M0: accepted by user 2026-11-21**, with recorded evidence gaps (feature branch, test baseline, blog 001, ADR-0024 now drafted). See `docs/engineering/MILESTONES.md`.
- **M1: AUTHORIZED by the user 2026-11-21.** ADR-0024 is Accepted and its four defaults are approved. Implementation may begin; no deployment, publish, push or Notion action is authorized.
- Current branch: `staging` (with local doc changes). No dedicated feature branch yet.

## 2. Governing documents

- Business behavior (approved): `docs/specs/Campusly_Activity_Messaging_Business_Spec_DRAFT_v0.4.md`
- Technical decisions (Accepted 2026-11-21): `docs/decisions/0024-activity-messaging-domain.md`
- Rules/scope: `AGENTS.md`, `docs/engineering/CONSTITUTION.md`, `ARCHITECTURE.md`, `MILESTONES.md`, `DEFINITION_OF_DONE.md`, `LEARNING_WORKFLOW.md`
- ADR format/index: `docs/decisions/README.md`

The ADR was drafted by `codex/gpt-6.2-astra` and audited; it contains no registration/status drift.

## 3. Locked product + technical decisions (do not reopen)

1. One primary group per activity, auto-created when the president creates the activity; never duplicated; no per-session rooms.
2. Membership = any authenticated student following the group link in the Activity Announcement post. No registration, waitlist, status or allocation lookup; joining creates no registration record. Bearer-style, non-revocable until hard-delete.
3. No participation-status badges, status display or status mapping anywhere in messaging.
4. No member removal, blocking, suspension, moderation, message edit/delete, read-only or archived room state.
5. Only two room states: Exists / Deleted. President hard-deletes permanently; no restore, no auto-close, no auto-recreate.
6. President-only management through ONE `require_organization_manager(activity_id)` abstraction. Do not scatter `role == PRESIDENT` checks. Future organizers (org-wide eligibility, president selects per activity) are out of scope.
7. In-group notices + pinning ARE in the MVP (manual only; scheduled notices follow-up). Announcement post is an ordinary writing-feature post by the president as a student author.
8. FastAPI + PostgreSQL own durable messages and permissions; Redis is ephemeral fanout; Go WebSocket gateway is optional M2 only; AI is optional and never a privileged DB writer.
9. Contracts: `client_message_id` idempotency, canonical IDs, monotonic room sequence, `after_sequence` cursor, message + outbox event in one transaction.
10. Invariant sentence: "Messaging never reads registration, waitlist or participation-status state; group membership is link-join only."

## 4. ADR-0024 defaults — approved by the owner 2026-11-21

- Link format/placement: opaque token, digest on room, "Join the activity discussion" at end of announcement body, no expiry/rotation.
- Hard-delete confirmation wording + minimal audit record (actor, activity, time).
- Notice scheduling: follow-up, not M1.
- Provisioning failure: activity still created, "Discussion temporarily unavailable", idempotent recovery.

ADR Status is now `Accepted`; the index in `docs/decisions/README.md` is updated.

## 5. M1 scope

**In:** room ownership/membership, send message, paged history, idempotency, notice message type + pin state in the domain/API, DB migration, authorized/unauthorized tests, persistence across restart.
**Out:** Go gateway/Redis realtime, AI worker, status badges, removal/moderation, extra organizers, scheduled notices, banner/notice-history UI (M5), deployment, push, Notion.

## 6. Acceptance tests (from spec UC table + M1 gate)

- UC-01 one room per activity, no duplicates on republish.
- UC-03 link join for any authenticated student; no registration record created.
- UC-04 shared chat; no DM UI, no status labels.
- UC-05 cross-activity isolation; president authority org-scoped.
- UC-08 reconnect sees missed messages without duplicates.
- UC-09 non-member denied read/post; member cannot publish notices or delete group.
- UC-10 activity status changes leave room unchanged.
- UC-11 hard-delete removes group/membership/messages; link fails; no auto-recreate; activity/registrations unchanged.
- UC-12 failed send retry without duplicate posting.
- Negative/failure cases: denied read/write, duplicate send, reconnect, invalid/deleted link, hard-delete denial, cross-activity scope, provisioning failure.
- Gate: two authorized accounts exchange messages over HTTP; messages survive restart; denied users cannot read/write.

## 7. Drift risks when delegating

- Old registration logic (ADR-0004, `RegistrationStatus`, `UserRegistrationState`, waitlist docs) is valid only for the registration domain — never for messaging. Quarantine it in any agent brief.
- Scattered president checks instead of the single capability.
- Stale `app/ai/**/__pycache__` files are not implemented AI source.
- GPT-6.2 may stop and wait when intent is unclear; give explicit go-ahead and decision points.

## 8. Review gates

AI output is a draft, not a finished milestone. Required before claiming M1 done: tests pass, negative case recorded, diagrams/ADR/log updated, blog 002 + Cloud report §3 updated with PROPOSED/IMPLEMENTED/TESTED labels, commit/config recorded, user study + teach-back, explicit user acceptance. Never claim unrun benchmarks.
