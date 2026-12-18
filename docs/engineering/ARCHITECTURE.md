# Campusly Messaging — Architecture & Event Contracts

**Status:** Proposed architecture; not proof of implemented services. Verify against staging backend before coding.  
**Product shape:** One primary activity room for each activity, linked to organizers and participating students; multiple activities supported, though most organizations have one current activity.

## Boundaries

- **FastAPI messaging domain (first):** existing authentication, activity/member authorization, room lifecycle, durable message writes and paged history, organizer controls.
- **PostgreSQL:** source of truth for chat and transactional outbox; room sequence/cursor to recover offline messages.
- **Outbox dispatcher (after persistence):** reliable dispatch after commit, retries, idempotency, redacted event payloads.
- **Redis Pub/Sub:** ephemeral live fanout across processes; not the only durable path.
- **Go gateway (later):** authenticated WebSocket connections, scoped room subscriptions, heartbeat, slow-client handling and fanout. No direct writes to business tables.
- **Future AI worker:** separate durable work consumption, read-only authorized tools first, post replies through FastAPI; messaging continues if AI fails.
- **Notifications:** existing SMS/email/Webpushr providers retained; Core Android FCM push was added as an additional provider behind `notification_service` without redesigning the messaging outbox.

## Logical deployment

```mermaid
flowchart TD
    U[Campusly PWA or Android] -->|REST: send, fetch, authorize| A[FastAPI Messaging Module]
    U <-->|WebSocket: live events| G[Go Gateway - later milestone]
    A --> P[(PostgreSQL messages and outbox)]
    P --> D[Outbox Dispatcher]
    D --> R[(Redis Pub Sub)]
    R --> G
    D --> Q[Durable work queue]
    Q --> W[Future AI Worker]
    W -->|Authorized API calls| A
```

## Message creation sequence

```mermaid
sequenceDiagram
    autonumber
    participant U as PWA client
    participant A as FastAPI
    participant P as PostgreSQL
    participant O as Outbox dispatcher
    participant R as Redis
    participant G as Go Gateway
    U->>A: POST message with client_message_id
    A->>A: Authenticate, authorize membership and validate text
    A->>P: BEGIN, insert message and outbox event, COMMIT
    P-->>A: canonical message ID and room sequence
    A-->>U: 201 Created or idempotent response
    O->>P: Read committed pending event
    O->>R: Broadcast small room event
    R-->>G: Deliver to current gateway subscribers
    G-->>U: WebSocket room event (if online)
    Note over U,P: On reconnect, GET messages after last persisted room sequence
```

## Room lifecycle proposal

```mermaid
stateDiagram-v2
    [*] --> Provisioned
    Provisioned --> Open: Activity published / organizer opens
    Open --> ReadOnly: Completion and support window end
    ReadOnly --> Archived: Retention policy
    ReadOnly --> Open: Authorized reopening
```

These states must be reconciled with the actual Campusly activity statuses, cancellation behavior, waitlist/registration rules and organizer authorization.

## Non-negotiable message contracts

- `SendMessage(room_id, user_id, client_message_id, body)`: authorize current member, validate, rate-limit, deduplicate, persist, return canonical ID/sequence.
- `GetHistory(room_id, user_id, after_sequence or cursor, limit)`: authorize and return stable ordering/pagination.
- Events: `chat.message.created`, `chat.room.created`, `chat.member.revoked`, `chat.announcement.published` with `event_id`, version, tenant/organization, room and entity IDs. Minimize event contents.
- WebSocket subscriptions are short-lived and independently authorized; revoke access after membership changes. Do not treat a room identifier as an authorization token.
- Acknowledgements and message delivery are different: successfully committed message does **not** guarantee everyone received it live.
- All message consumers retry/deduplicate; monitor failures. The event bus and AI worker cannot bypass the FastAPI authorization service.

## What is still undecided

- Exact representation of organizers, approved/registered/waitlisted membership, activity cancellations, room creation trigger, retention and moderation policy.
- Whether room provisioning is automatic at activity publication or enabled explicitly; confirm against staging models before migrations.
- Current repo paths and internal service interfaces; inspect actual code rather than treating proposed paths as existing.

## Core notification delivery (implemented 2026-12-18; outside messaging outbox)

The existing Core notification boundary delivers waitlist promotions, activity
reminders and published-activity announcements. FCM push is an extra channel;
email, SMS and Webpushr behavior stays intact. The ledger and job-claim tables
give cross-worker idempotency under the current five-Gunicorn-worker deployment.

```mermaid
flowchart LR
    W[Gunicorn worker pool] -->|claim job run| JC[(scheduler_job_claims)]
    W --> N[notification_service]
    N -->|claim event/recipient/channel| ND[(notification_deliveries)]
    ND --> SMS[SMS provider]
    ND --> EM[Email queue -> provider]
    ND --> WP[Webpushr queue -> provider]
    ND --> FCM[FCM HTTP v1 sender]
    FCM -->|OAuth service-account JWT| Google[Google FCM]
    Google --> App[Android cams-fcm UTS plugin]
    App -->|one native notification| Tap[Tap / cold-start routing]
    Tap --> Route[Existing internal app route]
    AppClient[cams-h5 consent + login lifecycle] -->|register/unregister token| API[Authenticated /api/notifications/devices]
    API --> PD[(push_devices)]
```

Routing data contains only generic event type/activity id (and optional
validated route); no one-time auth codes or PII. See
[`docs/decisions/0028-core-fcm-push-notifications.md`](../decisions/0028-core-fcm-push-notifications.md).

## Core benchmark designs

See `docs/engineering/RESEARCH_PROTOCOL.md`. Key measurements: p50/p95/p99 delivery latency, throughput, CPU/memory, disconnected-client recovery, error/duplicate rates, and failure isolation; distinguish API write latency from fanout time.
