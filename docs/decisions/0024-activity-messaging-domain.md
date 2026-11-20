# ADR-0024: Activity messaging domain

## Status

Accepted — 2026-11-21, user-approved. The four defaults below were approved; implementation may begin under M1.

## Context

The [approved v0.4 business specification](../specs/Campusly_Activity_Messaging_Business_Spec_DRAFT_v0.4.md) governs messaging behavior as of 2026-11-21. This ADR records the accepted M1 persistence design. The existing [activity service](../../app/services/activity_service.py) commits the new activity. The [authorization dependency](../../app/api/dependencies/auth.py) checks the active presidency of a specific organization. The [writing service](../../app/services/writing/posts.py) stores post text under a student author.

Messaging never reads registration, waitlist or participation-status state; group membership is link-join only.

## Alternatives

Ordering by client timestamps would make reconnect cursors ambiguous when clocks disagree or timestamps tie. A room-local sequence costs one serialized write per send but supplies a stable cursor. Publishing directly after a message commit would leave a crash window in which the message exists with no event to retry. A transactional outbox adds a dispatcher and makes that retry possible.

## Decision

**Room and access.** Creating the president's activity triggers provisioning of exactly one primary room. Only that operation provisions a room. Republishing, opening an old link and creating sessions cannot create one. If provisioning fails, the **activity is still created and remains usable**, but its discussion shows an explicit “Discussion temporarily unavailable” state; recovery must be idempotent and must never leave duplicate rooms. The only room states are **Exists** and **Deleted**. Activity changes never close or archive a room. Only the president can hard-delete it, permanently, without restore or automatic recreation.

The president publishes the link as a student author in an ordinary Activity Announcement post. Any authenticated student with the bearer link can join, including via a forwarded copy. Joining creates no registration record and involves no allocation lookup. Membership and the link are non-revocable until group deletion. For history, sends and subscriptions, verify the caller's access to the specific existing room. Messaging has no participation-status badges, display or mapping, member removal, blocking, suspension, moderation, message editing or individual message deletion.

**Management.** Route manual official notice publication, pinning, unpinning and room deletion through one proposed capability, `require_organization_manager(activity_id)`. Resolve the organization from the stored activity and apply the existing active-presidency rule at call time. Only that organization's president qualifies. Keep role checks inside the capability. Organization-wide organizer eligibility and president selection of an organizer per activity are future work.

**Proposed PostgreSQL records**

| Table | Responsibility and invariant |
|---|---|
| `chat_rooms` | One row per existing room, unique activity ID, room sequence counter and optional reference to a pinned notice in the same room. |
| `chat_members` | One row per room and student. Reopening the link returns the existing membership without creating a message. |
| `chat_messages` | Canonical server ID, room, sender, text, kind, server time, room sequence and client_message_id. An official notice is an attributed message in the same history. Unpinning preserves it. |
| `chat_read_state` | One last-seen sequence per room and member, advanced monotonically across devices. |
| `outbox_events` | Versioned events with unique event ID, type, organization, room and entity IDs, and dispatch/retry metadata. Message events carry the room sequence. Omit text and join secrets. |

**Send and recover.** Under a room-row lock, check the unique key (room, sender, `client_message_id`). An identical retry returns the original server ID and sequence. Conflicting reuse fails. For a new send, increment the counter and insert the message and its outbox event in one transaction. Return canonical IDs only after commit. History takes an exclusive `after_sequence` cursor and a bounded page size, ordered by ascending sequence.

**Events and erasure.** Emit `chat.room.created` on provisioning, `chat.message.created` on message insertion and `chat.announcement.published` for an official in-group notice. Notice publication commits both message and notice events together. There is no `chat.member.revoked`. On confirmed hard-delete, serialize against room writes and cascade the room's memberships, messages (including notices), read-state and prior outbox events. In that transaction enqueue a minimal `chat.room.deleted` event independent of the deleted row so it survives the cascade. Dispatchers retry by event ID, consumers deduplicate, and live subscribers close on deletion. Retire the deletion event after dispatch. Prior message events are dispatch work items, not durable history; after hard delete there is no message left to deliver, so dispatching them would publish deleted content. The deletion event is the only event live subscribers need, so it must live outside the cascade's reach and be dispatched after commit.

FastAPI enforces permissions and PostgreSQL holds durable history. Redis Pub/Sub provides ephemeral fanout. Clients recover missed messages from history. A Go WebSocket gateway is optional in M2. Optional AI runs outside persistence and fanout and has no privileged database writes.

### Defaults approved by the owner (2026-11-21)

- **Accepted default** — Place “Join the activity discussion” and a shareable HTTPS URL on the last line of the announcement body. Use a high-entropy opaque token and store its digest on the room. FastAPI verifies an enabled, authenticated student, resolves the digest to an existing room and inserts membership idempotently in one transaction. Reject invalid tokens and deleted rooms. The link stays valid without expiry or rotation.
- **Accepted default** — Confirm with “Permanently delete this group, its membership and all message history? The activity and its registration and attendance records will stay intact. This cannot be undone.” Recommend a separate minimal audit record of actor, activity and deletion time, containing no conversation or membership data.
- **Accepted default** — Keep manual notice publishing and pinning in M1. Schedule timed publication as a follow-up so durable sends and recovery receive the first implementation and test effort.
- **Accepted default** — If room provisioning fails, keep the activity and show an explicit “Discussion temporarily unavailable” state instead of a broken link. Retry provisioning idempotently so recovery never creates a second room; after an uncertain commit, resolve the original provisioning outcome before retrying.

## Consequences

Forwarding the link admits another authenticated student. Hard deletion ends access for everyone and erases the shared history. A room-write failure leaves the activity intact with an unavailable discussion, so recovery must be idempotent. Per-room serialization can limit throughput in a busy discussion.

## Revisit condition

Revisit sequence allocation if measured lock contention delays sends. Revisit provisioning and dispatch mechanics if concurrent retries, crashes or a send racing deletion produce duplicates, stale delivery or room recreation. Verify those cases alongside cross-activity denial, replay after a lost acknowledgement and reconnect pagination before accepting an implementation.

## M1 implementation note

The unique activity foreign key identifies the primary room. The activity stores one provisioning-intent bit. It starts false on pre-migration rows and is cleared in the room-creation transaction. Manual recovery cannot recreate a deleted room. The per-member read cursor is a column of the composite membership row, so its lifetime and uniqueness follow from that row's primary key. Pin actions record actor, target sequence (null for unpin) and time. They cascade with the room.

The announcement URL uses a private random nonce and a domain-separated HMAC. The room stores the nonce and a SHA-256 token digest. Retrieval reproduces the original link for the current manager. Redemption compares the digest and works with an already shared token independently of the signing key. Keep the link key stable across workers and restarts. The tests and outstanding client integration are recorded in the [M1 evidence](../engineering/M1_IMPLEMENTATION.md).
