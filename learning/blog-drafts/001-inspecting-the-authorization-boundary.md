# Inspecting the authorization boundary before adding chat — Campusly Engineering Diary

**Milestone:** M0 (drafted retrospectively during the M1 review) · **Date:** 2026-11-21 · **Commit:** `02e6682615c413151f8cca5fccc81baf66561f48` · **Status:** Draft for owner review

## The real problem

Campus activity organizers currently coordinate in external WeChat groups. Before adding a group conversation to Campusly, we needed to answer a narrower question first: **where does Campusly already decide who may create an activity and who is an active president?** If messaging invented its own role check, it could drift from the existing authorization rules and expose another student's activity data. M0 was therefore an inspection milestone, not a feature milestone.

## First principles

- Authorization is a business rule, so it belongs in the existing FastAPI dependency layer, not in the database client or the future gateway. The inspected code already had `ActivityPermissionVerifier.verify_create_permission` and `require_president_of_org`, both backed by an `OrganizationRole` row with role `PRESIDENT` and `is_active = true`.
- Durable conversation data belongs in PostgreSQL; Redis Pub/Sub is ephemeral fanout and cannot be the only history. A client that disconnects must be able to resume from a stable server-side cursor, not from its own clock.
- A join link is a bearer credential. The server must verify an enabled, authenticated student and resolve the link's digest to an existing room before inserting membership.

Worked example: a student follows a link shared in an Activity Announcement post. The server checks the bearer token, resolves the room digest, inserts one membership row and returns the room. That same student can later read messages after a sequence cursor; a president of a different organization cannot publish a notice there. This is the design recorded in M0 and **IMPLEMENTED** in M1 (`7a75c0a`).

## Before / after architecture

At M0 the chat module did not exist. The diagram shows the inspected authorization boundary and the module as **PROPOSED**; in M1 the same boundary is implemented in `app/services/activity_chat.py`.

```mermaid
flowchart LR
    U[Campusly client] -->|create activity| A[FastAPI activity endpoints]
    A --> V[ActivityPermissionVerifier / require_president_of_org]
    V --> R[(OrganizationRole: active presidency)]
    W[Writing post carries join link] --> C[Activity discussion module - PROPOSED at M0, IMPLEMENTED in M1]
    C --> V
    C --> P[(PostgreSQL: messages and outbox)]
```

## Options and tradeoffs

| Option | Advantage | Disadvantage | Evidence |
|---|---|---|---|
| Module in the existing FastAPI app | Reuses authentication, organization roles and SQL joins to activities | Shares the API process with other work | Inspected M0 dependencies; ADR-0024 |
| Separate chat service | Independent scaling | Second deployment and duplicated authorization, not justified before measurement | ADR-0024 alternatives |
| Room-local sequence number | Stable reconnect cursor even when client clocks disagree | Serializes writes to one room | ADR-0024; M1 implementation record |
| Client timestamps as cursor | No server counter | Ambiguous ordering on ties and clock skew | ADR-0024 alternatives |
| PostgreSQL history + outbox | Durable history and retryable delivery after commit | Needs a dispatcher (future work) | ADR-0024; M1 evidence |

## Implementation (and unexpected problems)

No feature code was written in M0. The inspection established that organization presidency is checked through `OrganizationRole`, and that the writing feature can carry a link in an ordinary post authored by the president as a student. During the M1 review we also found that the ADR index referenced an `ADR-0001` file that was never committed in this repository; the access and room-lifetime decisions are recorded in ADR-0024 and the approved spec v0.4 instead. That gap is recorded in `MILESTONES.md` rather than back-filled with invented content.

## Experiments and observed results

**PENDING / NOT MEASURED.** No benchmark was run in M0. Latency, throughput and capacity targets are proposals in [RESEARCH_PROTOCOL.md](../../docs/engineering/RESEARCH_PROTOCOL.md), not observations. The first executed checks are in the [M1 evidence record](../../docs/engineering/M1_IMPLEMENTATION.md).

## Lessons and next milestone

The main correction was scope: adding chat was less risky than agreeing on access rules first. The unsettled decision at M0 was how to recover when room provisioning fails after the activity commits; M1 resolved it with a durable pending bit and idempotent recovery. Live fanout and load measurement remain open for M2/M3.

## How this updates my coursework

- Cloud report subsection updated: [§1 Background and §2 Scope](../../docs/reports/CLOUD_REPORT_DRAFT.md).
- Figures and evidence: [architecture diagrams](../../docs/engineering/ARCHITECTURE.md), [M1 evidence](../../docs/engineering/M1_IMPLEMENTATION.md), [blog 002](./002-durable-activity-messaging.md).

## References

- [Approved business spec v0.4](../../docs/specs/Campusly_Activity_Messaging_Business_Spec_DRAFT_v0.4.md)
- [ADR-0024: Activity messaging domain](../../docs/decisions/0024-activity-messaging-domain.md)
- [Engineering constitution](../../docs/engineering/CONSTITUTION.md)
- [M1 implementation and verification record](../../docs/engineering/M1_IMPLEMENTATION.md)
