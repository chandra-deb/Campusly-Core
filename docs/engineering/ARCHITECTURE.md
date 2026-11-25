# Campusly Messaging — Architecture & Event Contracts

**Original baseline notes (prior evidence, NOT current-branch verification):** Earlier M1 persistence, M2 live delivery and M3 loopback experiments were documented on a prior feature branch. The owner reports reverts; the active code and report artifacts must be audited under task L00 before claiming they remain implemented. Dotted links show proposed future consumers.
**Approved business baseline:** [`Campusly_Activity_Messaging_Business_Spec_DRAFT_v0.4.md`](../specs/Campusly_Activity_Messaging_Business_Spec_DRAFT_v0.4.md) (approved 2026-11-21). This document implements that business contract; where they conflict, the approved spec wins.  
**Product shape:** One primary activity room for each activity, joined by students through the announcement-post link and managed by the organization president; multiple activities supported, though most organizations have one current activity.

## Boundaries

- **FastAPI messaging domain (first):** existing authentication, link-based member authorization, room lifecycle, durable message writes and paged history, president-only controls.
- **PostgreSQL:** source of truth for chat and transactional outbox; room sequence/cursor to recover offline messages.
- **Outbox dispatcher (after persistence):** reliable dispatch after commit, retries, idempotency, redacted event payloads.
- **Redis Pub/Sub:** at-most-once live fanout across processes. PostgreSQL owns durable history.
- **Go gateway (M2, mandatory):** authenticated WebSocket connections, scoped room subscriptions, heartbeat, slow-client handling and fanout. No direct writes to business tables.
- **Future AI worker:** separate durable work consumption, read-only authorized tools first, post replies through FastAPI; messaging continues if AI fails.
- **Notifications:** existing provider retained behind replaceable interface; do not redesign now.

## Access model (approved business baseline)

- A group member is any authenticated student who followed that activity's group link in the Activity Announcement post. No registration, waitlist, participation status or allocation is consulted, and joining creates no registration record.
- Group access ends **only** when the president hard-deletes the group. There is no member removal, suspension, blocking or read-only room state in this release.
- Management capability (notice publishing/pinning and group deletion) is president-only. Future organizers are eligible at organization level but are selected per activity by the president; that capability is explicitly not in this release.
- Therefore the gateway authorizes a subscription against "is this user a joined member of a still-existing group?", **not** against registration status. A group-deleted event must close active subscriptions for that room.

## Logical deployment

```mermaid
flowchart TD
    U[Campusly PWA or Android] -->|REST: send, fetch, authorize| A[FastAPI Messaging Module]
    U <-->|B0 WebSocket| A
    U <-->|B1 WebSocket| G[Go Gateway]
    A --> P[(PostgreSQL messages and outbox)]
    P --> D[Outbox Dispatcher]
    D --> R[(Redis Pub Sub)]
    R -->|B0 room subscription| A
    R -->|B1 room subscription| G
    G -->|Admission recheck| A
    D -.-> Q[Future durable work queue]
    Q -.-> W[Future AI Worker]
    W -.-> A
```

## M1 committed write and reconnect

```mermaid
sequenceDiagram
    participant C as Authenticated student
    participant A as FastAPI discussion API
    participant P as PostgreSQL
    C->>A: POST messages with client UUID
    A->>P: Lock activity's room and check joined membership
    A->>P: Resolve active presidency and look up sender's key
    alt Matching retry
        A-->>C: 200 with original ID and sequence
    else Key reused for different content
        A-->>C: 409
    else New send within limit
        A->>P: Advance room counter and insert attributed message and event(s)
        P-->>A: Commit
        A-->>C: 201 with canonical ID and sequence
    end
    C->>A: GET messages after last sequence
    A->>P: Check membership and page in ascending order
    A-->>C: Messages, last-seen cursor and current pin action
```

Recovery takes an activity-row lock and inspects the durable provisioning intent. Hard deletion takes the room-row lock used by sends, erases dependent records and commits an independent deletion event. Outbox rows are pending work for a future dispatcher. [ADR-0024](../decisions/0024-activity-messaging-domain.md) · [Implementation evidence](M1_IMPLEMENTATION.md)

## Room lifecycle (approved business baseline)

```mermaid
stateDiagram-v2
    [*] --> Exists: President creates activity
    Exists --> Deleted: President hard-deletes group
```

Only two states exist: **Exists** and **Deleted**. Hard delete permanently removes the group, its membership records and its messages; there is no restore path and no automatic recreation. Activity status changes (publish, complete, cancel, archive), registration windows and waitlist changes do **not** move the room state and never create, close or remove a group. There are no read-only or archived room states in this release.

## Non-negotiable message contracts

- `SendMessage(room_id, user_id, client_message_id, body)`: authorize current member, validate, rate-limit, deduplicate, persist, return canonical ID/sequence.
- `GetHistory(room_id, user_id, after_sequence or cursor, limit)`: authorize and return stable ordering/pagination.
- Events: `chat.message.created`, `chat.room.created`, `chat.room.deleted`, `chat.announcement.published` with `event_id`, version, tenant/organization, room and entity IDs. Minimize event contents. There is no `chat.member.revoked` event in this release because there is no member removal.
- WebSocket subscriptions are short-lived and independently authorized; close them when the group is hard-deleted, since that is the only access-terminating event in this release. Do not treat a room identifier as an authorization token.
- Acknowledgements and message delivery are different: successfully committed message does **not** guarantee everyone received it live.
- All message consumers retry/deduplicate; monitor failures. The event bus and AI worker cannot bypass the FastAPI authorization service.

## Historical M1 open items (resolved through L5)

- M5 browser integration for the HTTPS fragment link and member navigation. The M1 join API verifies the digest and inserts the membership.
- Exact scope and data model of the future organizer capability (organization-wide eligibility, president-selected per activity). Not in this release.

**Settled by the approved business spec:** room creation is automatic when the president creates the activity (not at publication); membership is link-based and independent of registration; no moderation, blocking, member removal, status badges or read-only/archive states; group hard-delete is the only deletion policy.

## Core benchmark designs

See `docs/engineering/RESEARCH_PROTOCOL.md`. Key measurements: p50/p95/p99 delivery latency, throughput, CPU/memory, disconnected-client recovery, error/duplicate rates, and failure isolation; distinguish API write latency from fanout time.

### M2 outbox and subscription flow

```mermaid
sequenceDiagram
    participant C as Member
    participant A as FastAPI
    participant D as Outbox worker
    participant R as Redis
    participant W as B0 FastAPI or B1 Go
    C->>A: Request room ticket
    A-->>C: Scoped ticket after membership check
    C->>W: Subscribe with ticket
    W->>R: Subscribe to room
    W->>A: Validate ticket and recheck active member after Redis acknowledgement
    A-->>W: Admission decision
    W-->>C: Ready on success
    D->>R: Publish committed event metadata
    R-->>W: Event on room channel
    W-->>C: Sequence for history sync
    D->>R: Publish committed room deletion
    R-->>W: Close room subscription
```

IMPLEMENTED: dispatcher to Redis, membership tickets and FastAPI delivery. Go delivery is described below.

**IMPLEMENTED** — B1 uses the same first-frame ticket, per-socket Redis subscription and readiness acknowledgement. The Go process needs a Redis URL, the dedicated subscription key and the FastAPI admission URL. It has no PostgreSQL dependency.


## Current checkout and integration boundary

At 16e8aa6, app/services/activity_chat.py and app/api/endpoints/activity_chat.py implement durable discussion and authorized history. ADR 0026 extends ADRs 0024/25 with activity-scoped responder assignment. app/services/chat_dispatcher.py claims committed rows with SKIP LOCKED and publishes private change metadata only to recipient-specific channels. services/realtime-gateway verifies admission through FastAPI. Human history stays canonical in PostgreSQL.

The proposed standalone AI service uses versioned FastAPI tools for scoped reads, proposals and execution. Redis publication completes live dispatch only. Agree a separate durable AI acknowledgement, replay key and retry contract before adding a queue. Shared AI receives no private inquiry metadata. Reauthorize references and posts at use time. Keep human-approved messages and bot replies distinguishable.

## Proposed Cloud topology

HTTP load balancer → independent FastAPI replicas → shared PostgreSQL and Redis. WebSocket-aware load balancer → independent Go replicas → shared Redis fanout and FastAPI admission. Background workers coordinate claims through shared durable state. Default to no affinity. Test the API and gateway separately, then together. Extract the Go service during C09. AI worker concurrency and backlog scale separately from socket and API capacity.

## Local president assistant

The A1 H5 entry calls `/api/organizations/{org_id}/personal-assistant/v1`.
Core uses the active presidency dependency for that organization, signs one
short-lived request to the Go service and verifies its response scope. It
releases the authorization transaction during inference and checks the
president again before returning the complete reply. The local assistant
uses its own key and loopback port. Set `PERSONAL_ASSISTANT_KEY` and
`PERSONAL_ASSISTANT_PORT` to match the Go service in the disposable lab.
An unset key or a nonlocal environment disables the route.

Normal discussion messages still use the existing database and delivery
paths. The assistant does not receive discussion messages or inquiry
metadata. The versioned AI request and the AI01/AI17 task history are
maintained in campusly-ai-agent. See `scripts/m2/assistant_lab.py` for the
cross-repository synthetic run.

A3 adds a private PostgreSQL conversation and turn table. Both the current
presidency and the owner/organization predicate gate access. Core passes
up to two completed turns over the signed v2 boundary. It releases the
database connection during generation, then rechecks the role and locks
that conversation to save one canonical turn. Deletion cascades from the
conversation to its turns. See [A3 storage](PERSONAL_ASSISTANT_A3.md).

A4 adds owner-scoped listing, explicit creation and title changes to that
same store. Listing returns IDs and titles. Opening an ID loads only
that conversation. Create, rename and delete share short authorization
locks and the same v1 browser API prefix. See [A4 management](PERSONAL_ASSISTANT_A4.md).
