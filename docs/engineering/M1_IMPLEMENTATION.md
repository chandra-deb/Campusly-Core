# M1 activity messaging — implementation and verification record

**Review status:** Engineering draft for owner review. The approved scope is [v0.4](../specs/Campusly_Activity_Messaging_Business_Spec_DRAFT_v0.4.md) and [ADR-0024](../decisions/0024-activity-messaging-domain.md). The implementation revision is `7a75c0a3b2403f4dd38160d2ca59316f44b8d406`; this evidence record was committed at `757c768738c0e6761751ce4cfff970725a56a0a6` on `feature/activity-messaging-m1`, based on `02e6682615c413151f8cca5fccc81baf66561f48`. Commands below were re-run and verified at the evidence commit on 2026-11-21.

## Proposed

The future dispatcher will claim pending outbox work, retry delivery, deduplicate by event ID and retire the deletion event after dispatch. The M1 contract supplies durable work items. Browser navigation from a shared link, pending/failed-send presentation, notice banners and the mobile discussion screen belong to the client milestone. Notices and pinning (UC-06/UC-07) are implemented and tested at the **domain/API level only**: notice kind, attribution, pin action and history response are verified, but the user-visible banner and notice-history UI are deferred to M5. The latency and capacity hypotheses remain unmeasured.

## Implemented

Messaging never reads registration, waitlist or participation-status state; group membership is link-join only.

| Boundary | Behavior and implementation decision |
|---|---|
| Activity creation | The existing create permission admits a president or admin. The president path commits the activity and a provisioning intent together. The admin path preserves its previous behavior. Migration defaults old activities to no intent. |
| Room creation and recovery | A second transaction locks the activity, checks for an existing room and pending intent, then creates one unique room, enqueues its event and clears the intent. An interrupted write returns the created activity with “Discussion temporarily unavailable”. The current president can retry explicitly. Reads, session creation and publication cannot provision. |
| Admission | Enabled student authentication, an opaque token and the matching room digest are required. A unique membership key makes reopening a link harmless. A president also follows the link before reading or sending messages. |
| Management | The capability resolves the stored activity organization and takes a shared lock on the matching active presidency. Membership alone grants ordinary chat. Changing who holds the presidency affects subsequent privileged requests. |
| Sending | A room lock serializes key lookup, rate checking, sequence allocation, message insertion and outbox insertion. The UUID key is scoped to room and sender. A matching normalized body and kind returns the canonical message. Conflicting reuse returns 409. Text is limited to 4,000 characters and 60 new sends per sender per room per minute. |
| Reading | History is ascending and exclusive of `after_sequence`. Page size defaults to 50 and is capped at 100. Each membership holds one explicit, monotonic last-seen cursor. Published notices retain their author and kind. Pin and unpin actions retain actor and time until deletion. |
| Erasure | Confirmed deletion locks the room and cascades memberships, cursors, messages, pin actions and prior outbox work. A minimal deletion audit stores actor, activity and time. A separate deletion event survives the transaction. |
| Configuration | Managers retrieve an HTTPS fragment link for the last line of an ordinary writing post. The writer remains the president's student account. `FRONTEND_BASE_URL` sets the public origin. Keep `CHAT_LINK_KEY` stable across instances. It defaults to `SECRET_KEY`; changing the effective key prevents redisplaying old links, while previously shared links still redeem against their stored digests. Writing retains its own feature flag and publishing rules. |

The [route contracts](../../app/api/endpoints/activity_chat.py), [transaction code](../../app/services/activity_chat.py), [records](../../app/models/chat.py) and [migration](../../alembic/versions/d410c76bb321_activity_messaging.py) describe the implemented boundary. The [sequence diagram](ARCHITECTURE.md) shows where a send becomes durable.

### HTTP contract for client integration

All paths below begin with `/api`. The discussion base is `/activities/{activity_id}/discussion`. The bearer authentication header identifies the caller. The manager appends the returned `announcement_line` to the writing post. The client extracts the token from the HTTPS fragment and submits it in the join request body.

| Operation | Method and path | Request or result |
|---|---|---|
| Get share text | GET base + `/announcement-link` | Manager receives `url` and `announcement_line`; pending provisioning returns 503 |
| Recover provisioning | POST base + `/recover` | Manager receives the canonical room ID; deleted or unprovisioned historical activity returns 404 |
| Join | POST `/discussions/join` | `{"token":"<opaque token>"}` returns activity and room IDs |
| Send or publish notice | POST base + `/messages` | `client_message_id` (UUID), `body`, optional `kind` (text or notice). First commit returns 201, matching retry returns 200 |
| Fetch a page | GET base + `/messages?after_sequence=0&limit=50` | Messages, room ID, latest pin action and member's last-seen sequence |
| Acknowledge read | PUT base + `/read-state` | `{"sequence":2}` advances the cursor only as far as an existing sequence |
| Pin or unpin | PUT base + `/pin` | `{"sequence":2}` selects a notice in this room; null unpins |
| Delete | DELETE base | JSON `confirmation` must match the exact approved text below; success returns 204 |

> Permanently delete this group, its membership and all message history? The activity and its registration and attendance records will stay intact. This cannot be undone.

## Tested

The tests use synthetic users, JWTs, a disposable PostgreSQL 15 container and the real Alembic chain. The committed-transaction test starts Uvicorn twice on loopback with independent database connections. Lifespan is disabled for that test to isolate messaging from the existing scheduler and notification workers. The writing test enables writing only inside its fixture. Development and staging databases were outside the test setup.

| Acceptance scenarios | Observed evidence |
|---|---|
| UC-01 | Creating the activity, adding a session, publishing and attempting to republish left one room. Four simultaneous recovery requests after an injected room-event failure returned the same room and produced one creation event. |
| UC-02 and UC-03 | The existing writing API published the supplied announcement as a student-authored post. Two students redeemed its token and a repeated join added no member or message. Registration count stayed zero. Anonymous, admin, disabled-account and invalid-token cases were denied. The HTTP test extracted the token from the link; it did not exercise a browser landing page. |
| UC-04 and UC-05 | Two accounts shared an ordered conversation. Cross-activity history and cross-organization management requests were denied, including a foreign president who had joined the room. Message records identify sender, time, kind and president attribution. |
| UC-06 and UC-07 | The manager published a notice with both required events, pinned it and unpinned it. The notice remained in chronological history. A normal text sequence and a member's pin request were rejected. |
| UC-08 and UC-09 | Restarted API served missed messages in sequence order. Repeated cursor acknowledgement did not move the cursor backwards. Nonmembers could neither read nor send. Membership survived loss of the presidency, while notice and pin actions were denied. |
| UC-10 | The room retained its identity and history as the test changed the activity status through published, completed, cancelled and archived. Publish itself was also exercised through HTTP. |
| UC-11 | Bad confirmation and member deletion failed. Confirmed manager deletion removed chat data, invalidated the link and prevented recovery. The activity, registration and attendance check survived. A send racing deletion either committed before erasure or saw 404. Only the deletion event remained for the erased room. |
| UC-12 | A database constraint rejected the outbox insert, leaving history empty. After removing the fault, concurrent retries produced one 201 and five matching 200 responses at sequence 1. Six distinct sends occupied sequences 2–7. A retry across an API restart returned the same canonical record. |

Automated sources: [HTTP lifecycle and provisioning faults](../../tests/test_activity_chat/test_http.py), [committed concurrency and process restart](../../tests/test_activity_chat/test_committed.py), [migration over existing activity data](../../tests/test_activity_chat/test_migration.py).

## Verified and reproducible

On Linux x86-64 the run used Python 3.14.3, pytest 9.0.1, FastAPI 0.121.2, SQLModel 0.0.27, SQLAlchemy 2.0.44, Alembic 1.17.2, asyncpg 0.31.0 and Uvicorn 0.38.0. The database reported PostgreSQL 15.16. The local `postgres:15-alpine` image ID was `sha256:5fe8ca7fc662071188c30271cb870d1ce9a6ec4578c934b064697ae77a9241e1`. The repository fixture creates and drops a fresh database. Docker must be available, or a dedicated test admin connection can be configured as documented in [the test fixture](../../tests/database.py).

| Command | Evidence |
|---|---|
| `.venv/bin/pytest -q tests/test_teams/test_schedule_and_release.py` | Pre-change activity/team baseline, 9 passed |
| `.venv/bin/pytest -q` | Full regression sweep during implementation: 617 passed, 1 skipped, 9 warnings (historical snapshot at that revision). The existing opt-in Chromium writing walkthrough was skipped. The subsequently added historical upgrade test and final provisioning/authorization changes are covered by the final focused run below. Re-run at evidence commit `757c768` on 2026-11-21: **618 passed, 1 skipped, 13 warnings in 594.66 s** (reviewer verification). |
| `.venv/bin/pytest -q tests/test_activity_chat` | Final implementation revision: 6 passed, 4 serializer warnings from the reused legacy migration seed fixture. Re-run at evidence commit `757c768` on 2026-11-21: **6 passed, 4 warnings in 30.70 s** (reviewer verification). |
| `.venv/bin/alembic heads` | Single head `d410c76bb321`, parent `b5e9f2a4c7d1` |
| `.venv/bin/pytest -q tests/test_activity_chat tests/test_teams/test_migration.py tests/test_writing/test_privacy.py` | During implementation, 16 passed, including the neighboring migration and privacy checks |

Both re-runs used the disposable PostgreSQL fixture described above; no development or staging database was used.

An independent loopback smoke check exercised the following sequence. Read before joining returned 404. Join returned 200. The first send returned 201. After shutting down Uvicorn and starting a fresh process, replay returned 200 with the same ID. History contained one record. The automated restart test above reproduces this procedure. In a second manual run, the API was stopped and the disposable PostgreSQL container was restarted with its data volume retained. After TCP readiness, a new API process again returned the original ID on replay and exactly one message in history. This was a graceful restart on a single machine. Power loss, backup restoration and replica failover were outside the experiment.

### Failure log

- The first restart harness wrapped Alembic in an outer transaction. An existing historical enum migration needs an autocommit block, and setup failed before reaching M1. Passing an open connection while allowing Alembic to own the transaction fixed setup.
- While injecting the second database fault, the harness held a read transaction on the outbox and waited for DDL on a different connection. Closing the inspection transaction released the lock. The harness now sets a bounded lock timeout.
- Two legacy team migration assertions named the previous head literally. They failed after adding the migration. The tests now resolve the Alembic head and continue to verify team schema, catalog and existing records.

## Pending owner gates

The owner still needs to inspect the code and diagram, reproduce the checks, review and revise Cloud report §3 and blog 002, complete teach-back and give explicit M1 acceptance. By owner decision on 2026-11-21, this study/teach-back and acceptance is combined with M2–M4 and moved to **after M4 finishes**; it remains pending and is not evidence of acceptance. Browser integration, outbox dispatch, multi-worker fanout, load measurements and production rollout have separate gates.

1. After a lost acknowledgement, which database records distinguish a retry from a second intentional send?
2. Why can recovery provision an interrupted activity but cannot recreate a deleted discussion?
3. If a send races deletion, which transaction wins, and which outbox records can a later dispatcher see?
