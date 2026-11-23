# Campusly Messaging — Product and Engineering Plan

**Document type:** Planning baseline and coding-agent handoff  
**Status:** Consolidated from the owner's discussion; **not yet applied to or verified against the working repository**.  
**Mission:** Complete and validate the full activity-messaging experience **in the owner’s existing local development environment**. Only after the owner manually reviews and approves the end-to-end feature may a separate Cloud Computing research phase begin. Preserve extension points for future AI participation and organization-wide groups without building those now. **No external testers or deployment are authorized.** Work is decomposed into atomic task IDs in `docs/engineering/TASKS.md` (L00–L50).

## 1. Authority, scope, and source of truth

- The current repository state and tested code govern implementation facts. Inspect the current branch, commits, migrations, and working tree before changing anything; earlier M1–M4 ledgers are historical evidence, and some previously prepared work has been reverted.
- Existing approved activity-discussion rules remain binding unless explicitly amended here and subsequently approved in the repository's business spec/ADR. See the existing v0.4 business spec, ADR-0024 and ADR-0025, and `docs/engineering/{ARCHITECTURE,MILESTONES,CONSTITUTION,DEFINITION_OF_DONE,LEARNING_WORKFLOW}.md`.
- The immediate goal is a **working locally tested Campusly feature**, not a report-only demonstration. During implementation, keep code, automated tests, ADRs, architecture notes and debugging/failure logs current. **Formal benchmark campaigns, horizontal-scale infrastructure, Kubernetes, Docker cloud credit use, result figures and Cloud report assembly are deferred until after the owner approves the local end-to-end implementation.**
- AI agents may implement, test, investigate and document. The owner manually tests the complete local experience before authorizing the research phase. Comprehensive owner study/teach-back may occur after engineering/report preparation, but engineering verification is mandatory throughout. No unapproved push, deployment (including test/pilot environments), production mutation, Notion edit, publication, credit expenditure or submission.
- Do not place internal calendar windows, milestone target dates or arbitrary page-count claims in this plan. Actual course instructions and delivery obligations remain binding separately.

## 2. Product model and agreed boundaries

### Activity discussion (current implementation target)

- Exactly **one primary discussion room per activity**. Provision it when the organization president creates the activity; provisioning is idempotent and recoverable; republishing does not create another room.
- Any authenticated, enabled student may join using the opaque invitation link included in the activity announcement. **Joining never depends on registration, attendance, waitlist, team membership or participation status**, and never creates a registration.
- A room has only **Exists** or **Deleted** states. It persists independently of activity status, until the president explicitly hard-deletes it. Hard-deletion is permanent and does not affect activity/registration/attendance records.
- Shared discussion, chronological history, messages attributed to senders, official notices and pin/unpin actions remain in scope. Notices and pinning are president-controlled under the approved management capability. Read cursors, idempotent send and reconnect/history recovery must work.
- No status badges, member suspension/removal, message edit/delete, archived/read-only room state, registration-driven membership, per-session rooms, automatic organizer-only rooms, or general user-to-user DMs in this release.

### Organization-level chats (design-aware, **not** an MVP blocker)

- Future long-lived organization conversations: general members, executives, and optional committees/subgroups. They are **organization-owned**, not tied to individual activities, and should be created/managed intentionally rather than automatically for every activity.
- Preserve the conceptual distinction between `ACTIVITY` and `ORGANIZATION` conversation ownership and between membership and operational authority. Reuse storage/delivery components when justified, but **do not generalize or migrate the existing activity schema preemptively**.
- Organization executive-group membership does **not** imply permission to view all private activity inquiries. General DMs belong to a separate future feature.

## 3. New functional use cases — private organizer inquiries

This is an explicit *proposed extension* to the previously approved v0.4 scope. The owner favors **a single visible activity timeline** rather than a separate private-thread/inbox screen.

| ID | User goal / expected behavior |
| --- | --- |
| UC-13 | A joined student sends a private inquiry from the activity's regular composer by choosing a lock/private control or starting with `/private`. |
| UC-14 | An authorized activity organizer replies directly to that private message; the reply is **automatically private** to the same student and authorized organizers. The organizer cannot choose to publish that reply. |
| UC-15 | A student sees ordinary public messages plus **only their own** private inquiries and replies in the same ordered history. Other students receive neither content nor private metadata. |
| UC-16 | Authorized organizers see public activity messages plus private inquiries from students they are authorized to support; a lightweight All / Public / Private filter may simplify their UI. |
| UC-17 | A reply inherits both `visibility` and `private_owner_id` from its parent. Privacy cannot be downgraded or redirected by client payloads or forged reply IDs. |
| UC-18 | Authorized WebSocket delivery, reconnect/history, notifications and message count/cursor handling preserve exactly the same audience restrictions. |

**No separate student DM conversation UI.** `reply_to_message_id` may link messages in a private exchange without requiring new top-level rooms. The first private message is student-initiated; organizer-initiated private conversations are deferred.

### Message audience rules

| Message | Audience |
| --- | --- |
| Ordinary public post | Joined members of the activity room |
| Student-initiated private post | Originating student + explicitly authorized activity support organizers |
| Organizer reply to private post | **Same** student + authorized support organizers, inherited and immutable |
| Student reply to private post | Same private audience, inherited and immutable |
| Any reply to public post | Public audience; separate private inquiry must be initiated to ask privately |

The public timeline UI should show a visible lock indicator and clear text, e.g., “Only you and activity organizers,” whenever a student is composing or viewing a private message. Slash syntax is a convenience, not the only discoverable control.

### Authorization boundary for private support

- Existing room membership remains link-join. **Private support privileges are separate from ordinary membership and separate from the existing president-only notice/pin/delete capability.**
- The president is an authorized private-inquiry responder. Additional responders must be **explicitly assigned for the activity** by authorized management; neither organization executive-chat membership, volunteer status, nor normal room membership is sufficient by itself.
- Implement one centralized authorization abstraction (e.g., `can_handle_activity_inquiries(activity_id, user_id)`) backed by the *real current* Campusly role/assignment model. If explicit activity assignments do not exist, design the smallest controlled mechanism before enabling non-president access. Do not guess that all existing role names are equivalent.
- Check private audience authorization for every HTTP history read, message retrieval, send/reply, WebSocket subscription/fanout, and event/notification output. An ID or cursor alone is not proof of access. Revoked organizer access must no longer grant private history or subscriptions. Define whether newly assigned organizers can access historical inquiries in the access-control ADR; default is **yes, while actively authorized**, for continuity of support, with auditability.

## 4. Change-scoped test execution (mandatory agent rule)

- **Do not run the entire repository test suite for each implementation step, small fix, or documentation change.** The full suite currently takes approximately 6–7 minutes and is not an automatic milestone requirement.
- Before running tests, inspect the changed files and dependencies. Select **only the tests for changed behavior and directly related regression surfaces** (including nearby security, authorization, migration, or protocol tests when the change affects them). Create or update focused tests when needed.
- Run the smallest relevant test subset first; expand only when a failure or demonstrated dependency warrants it. For cross-service changes, run the relevant FastAPI/Go/Redis integration tests and negative privacy cases, not every unrelated repository test.
- Record the exact test commands, selected scope, results, and known untested areas in the engineering evidence. Do **not** imply an unrun full-suite regression passed.
- **Do not start a full-suite run without explicit owner approval.** If changes are too broad to scope confidently, identify that risk and ask the owner before running the expensive suite. Local owner acceptance still requires appropriate end-to-end tests for the affected messaging flows.

## 5. Technical implementation constraints

- Preserve FastAPI as the owner of business permissions, message writes and authoritative history; PostgreSQL as durable source of truth with transactional outbox; Redis for **ephemeral at-most-once live fanout**; and the Go gateway for WebSocket delivery. The gateway never writes business tables.
- Extend message records with a validated visibility value, optional private student owner, and optional parent-message reference **only after schema/migration inspection**. This is a conceptual contract, not a commitment to exact column names.
- The server derives reply visibility/owner from the authorized parent in the same transaction. Client-supplied `visibility` on a reply must not override the inherited audience. Preserve existing idempotency, rate limits, sequence ordering and send atomicity.
- History filtering occurs **server-side**. An `after_sequence` cursor may legitimately skip messages that are private to someone else; maintain monotonic paging/reconnect without leaking the existence or body of skipped messages.
- **Never send private messages or private-message metadata on a public room broadcast channel.** Use a separately authorized private delivery path (per-student or equivalent subscriber audience), scoped tickets, revocation handling and minimal events. Test that public subscribers and Redis listeners without the required privileges cannot obtain private data.
- Check that previews, push notifications, unread counts, logs, traces, exports, analytics and error messages do not leak private content to unauthorized people.
- Preserve the existing hard-delete policy: erased room history includes public and private messages. Confirm behavior when support privileges change.
- Document privacy expectations honestly: “private from other students,” but visible to authorized organizers. Use synthetic/approved data for testing, especially for anything processed by third parties.

## 6. User interface / local acceptance

- Build a usable responsive Campusly PWA activity discussion view: announcement entry/link redemption, message list, composer, replies, public/private indication, pinned notice, read history, reconnect, loading/error states, and clear activity context.
- A private message is presented inline, never in a separate mandatory screen. The organizer-only All / Public / Private filter is optional but recommended if the timeline becomes crowded. Students may be offered filtering later, but it is not required.
- Test keyboard/mobile and high-latency conditions; ensure `/private` mode cannot accidentally cause an intended private message to become public. Reply mode is visually locked when responding to a private parent.
- Run the complete experience **locally on the owner’s machine**, using synthetic/dev accounts and the existing development stack. The owner manually verifies join, public discussion, private organizer inquiry, inherited private replies, notice/pinning, deletion, reconnect, error states and mobile layout. Record defects and repeat local checks. **No external testers, local-to-public tunneling or remote pilot deployment are implied or authorized.**
- Existing notification integrations remain an adapter boundary; do not redesign providers as part of the messaging MVP.

## 7. AI compatibility contract — **no AI implementation now**

The intended future assistant is an explicitly identified **bot participant**, not an invisible privileged database user. Build only stable integration seams:

1. Future AI users can be represented with verifiable identity and explicit allowed room membership, subject to room and tenant boundaries.
2. An event/outbox contract can later feed an independently operated, **durable and idempotent** AI worker; AI invocation must never block message persistence or live fanout.
3. Bot posting must go through authenticated, authorized FastAPI application actions and existing idempotency/audit rules. No database writes with special bypass privileges.
4. **Private student inquiries are not readable by the bot by default**. Any future grant to read/respond privately requires an explicit owner-approved privacy and authorization design, and must not be inherited merely from being in the public room.
5. The protocol can carry a typed bot author and optional mention metadata. Future autonomous response decisions, explicit mentions, tool catalog, model choice, prompts, workflow automation, data sets and ML experiments are **out of scope** until the owner approves local messaging and deliberately reopens AI-feature planning.
6. Existing messaging must remain fully operational if the eventual AI service is unavailable.

## 8. Engineering execution order (dependency-driven, no schedule)

**Executable task breakdown:** `docs/engineering/TASKS.md`, L00–L50. Gates below summarize those tasks; task state and evidence belong in the active `MILESTONES.md` and task handoffs.

**Gate A — Audit actual state.** Inspect the checked-out repository, recent reverts, current migrations, auth model, gateway, tests, PWA and existing report source. Confirm which earlier evidence is still reproducible. Record findings; do not silently restore reverted code or stale claims.

**Gate B — Business spec and ADR amendment.** Add these private-inquiry requirements as an explicit versioned amendment to the approved v0.4 baseline; update the permission matrix and relevant diagrams. Do not overwrite settled public membership/lifecycle behavior. Record alternatives and rejection rationale for separate DM screens.

**Gate C — Backend privacy and authorization.** Add migrations/permissions, private messages and immutable inherited replies, scoped history and tests. Verify migration, retry/idempotency, cross-room isolation, direct-ID denial and organizer authorization changes.

**Gate D — Realtime privacy.** Extend outbox/Redis/gateway events and tickets for audience-scoped fanout; prove public subscribers never receive private events; verify reconnect, duplicate sends and revocations with multiple clients.

**Gate E — Local end-to-end integration.** Integrate the PWA activity discussion, private mode, replies, pinned notice, loading/error handling and existing local services. Run automated and negative integration tests; no multi-replica orchestration or cloud setup is required.

**Gate F — Owner manual acceptance.** The owner exercises the entire messaging workflow on their own local machine. Agents resolve issues and rerun relevant tests. **Stop after local completion. Do not deploy to testers, begin Cloud experiments, use Docker credits or assemble the Cloud report until the owner explicitly authorizes the next phase.**

For every development gate, deliver tests and negative cases, code/revision IDs, updated diagrams/ADRs where needed, and a concise failure/decision log. These materials are **inputs for the later Cloud report**, not a requirement to conduct performance measurements or write report sections now. Mark `PROPOSED`, `IMPLEMENTED`, `TESTED`, `OBSERVED`, or `PENDING` accurately. Owner manual feature acceptance and later in-depth study are different gates; neither may be claimed before it happens.

## 9. Definitively deferred

- All implemented LLM/AI assistant behavior, tool design, model selection, prompt engineering, moderation by AI, autonomous reply policy, ML dataset/evaluation/report finalization.
- Organization general/executive/committee group creation and management UI (design-aware only); general one-to-one messaging.
- Automatic per-activity organizer-only groups, arbitrary hierarchies, complex moderation, room archives, per-user message editing/deletion and media/voice/video.
- External testing/pilot rollout, any deployment to remote or production systems, cloud-credit use, research benchmarks, Kubernetes, publication, academic submission or Notion writes without separate explicit approval.

## 10. Exit definition

This plan's **local development phase** exits when: the owner can join an activity discussion on their local machine, exchange public messages, submit a private inquiry and receive a private organizer reply without leakage, survive reconnect, see notices and history, and inspect documented functional/security/fault checks. The owner then explicitly accepts the functionality or requests fixes. **No pilot or remote deployment is part of this exit definition.** Cloud measurement/scaling/report work is a separate, subsequently authorized phase. This does **not** mean an AI assistant, organization-wide group product or research paper is complete.
