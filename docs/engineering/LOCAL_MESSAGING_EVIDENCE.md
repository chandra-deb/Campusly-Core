# Local messaging engineering record

## L00 — ENGINEERING_VERIFIED

Inspected feature/activity-messaging-m1 at 683e2b4 with git status, git log, git ls-files and source inventory. The planning pack was already modified/untracked. The tip changes report and engineering files. HTML, PDF, historical experiment files, both messaging migrations, app/models/chat.py, app/services/activity_chat.py, activity_chat HTTP routes, Redis dispatcher, ticket, FastAPI relay, Go gateway, scripts/m2 launchers and tests/test_activity_chat are present. No explicit messaging revert appeared in the inspected history. File presence does not reproduce the old runs. The adjacent cams-h5 checkout contains an H5 build and src/pages.json but no discussion page. No tests needed for inventory. No restoration.

## L01 — ENGINEERING_VERIFIED

Reviewed v0.4 sections on exclusions, notice authority and future organization roles, ADRs 0024/0025 and UC-13–18. The amendment below adds only activity inquiry handling. The existing shared sequence, unfiltered history, read-state range check, broadcast dispatcher and admission-only socket authorization require changes. No new organization-wide role, registration gate or delegation. No code test for contract review.

## L11 — ENGINEERING_VERIFIED

Loopback startup and two-client functional smoke passed with scripts/m2/start-b0.sh .venv/bin/python -m scripts.m2.smoke and the identical start-b1.sh command. Each used temporary PostgreSQL 15 and Redis, migrated schema, REST and dispatcher. Go 1.24.10 was absent on PATH and recovered from the cached gateway builder image. Set PATH=/tmp/cams-local-toolchain/go/bin:$PATH and GOPROXY=off for this session. In ../cams-h5, npm run dev:h5 -- --host 127.0.0.1 --port 39261 served the entry HTML (2812 bytes); discussion UI integration belongs to L4.

## L20 — ENGINEERING_VERIFIED

Migration f013ac420001 stores the assigning president on the joined membership. PUT responders/{student_id} changes only that room. The centralized capability checks current presidency or assignment. Initial check failed before the endpoint edit had been applied. After correction, .venv/bin/pytest -q tests/test_activity_chat/test_inquiries.py passed (1), covering assignment, denial for unrelated president/member, revocation and pin separation.

## L21 — ENGINEERING_VERIFIED

Migration f013ac420002 adds nullable private owner and parent with same-room foreign keys and a public-notice constraint. .venv/bin/pytest -q tests/test_activity_chat/test_migration.py passed both disposable PostgreSQL upgrade/downgrade tests, including a populated legacy message, invalid references and refusal to downgrade with private data.

## L22 — ENGINEERING_VERIFIED

Private sends and inherited replies are authorized inside the locked write transaction. Normalized retries must match parent and audience. Shipped the basic history predicate and held private dispatcher rows here to keep this intermediate commit safe. Changed sequence assertions to require ordered unique cursors. .venv/bin/pytest -q tests/test_activity_chat/{test_inquiries,test_http,test_committed}.py passed all 7, including six simultaneous retries and committed restart recovery.

## L23 — ENGINEERING_VERIFIED

History filters in PostgreSQL before pagination. Read-state validates visible messages and projects an old cursor onto visible history after revocation. No search or direct message GET exists. .venv/bin/pytest -q tests/test_activity_chat/test_inquiries.py::test_scoped_history_and_cursor passed (1), including cross-room parent denial and indistinguishable invalid read cursors.

## L30 — ENGINEERING_VERIFIED

Private message outbox events resolve joined active owner, assigned responders and president when dispatched. A single Redis Lua operation deduplicates all recipient publications. Public traffic keeps its original channel and payload. A test fixture initially touched expired ORM actors after an idle worker rollback; limited the fixture drain to its one creation event. .venv/bin/pytest -q tests/test_activity_chat/test_inquiries.py::test_private_dispatch tests/test_activity_chat/test_dispatcher.py passed both channel isolation and retry tests.

## L31 — ENGINEERING_VERIFIED

Both gateways derive the private channel from the verified ticket subject, subscribe before admission, and recheck current room, account and message authorization before a private frame. An expired ticket closes on the next private delivery attempt; the client needs a fresh ticket and history sync. In services/realtime-gateway, go test ./... passed. .venv/bin/pytest -q tests/test_activity_chat/{test_ticket,test_socket}.py passed (2); .venv/bin/pytest -q tests/test_activity_chat/test_inquiries.py::test_private_frame_check passed (1); scripts/m2/start-b1.sh .venv/bin/python -m scripts.m2.smoke passed.

## L32 — ENGINEERING_VERIFIED

Ran scripts/m2/start-b0.sh .venv/bin/python -m scripts.m2.inquiry_smoke and scripts/m2/start-b1.sh .venv/bin/python -m scripts.m2.inquiry_smoke. Both passed with distinct synthetic accounts, actual Redis and PostgreSQL, live subscriptions, revocation including replay of an already routed event, bounded-queue overflow with stalled delivery, recovery through history, deletion and denied stale ticket. The slow path used a held PostgreSQL lock to stall authorization, not a network bandwidth simulation. The lab now authenticates Redis and both runs verified that a Redis account limited to public channels cannot subscribe to private traffic. The four-actor smoke supplements the original two-actor smoke. Go package race test and vet were also run locally. Full repository tests and external deployment are outside scope.

The next ready task is L40. Local PWA conversation flows and owner acceptance remain pending.

### Final scoped regression and assignment audit

At the L32 change set, .venv/bin/pytest -q tests/test_activity_chat/{test_inquiries,test_dispatcher,test_migration,test_http,test_committed,test_ticket,test_socket}.py passed all 15 tests. The eight warnings arose from enum serialization in the legacy migration fixture. In services/realtime-gateway, go test -race ./... and go vet ./... exited 0.

Final inspection identified that the membership column retained only the current assigning president. Migration f013ac420003 adds room-lifetime grant/revoke records (actor, subject, action, time), written in the same transaction and omitted on idempotent repeats. No message content or assignment changes enter public fanout. Downgrade refuses to discard assignment history. Ran .venv/bin/pytest -q tests/test_activity_chat/test_inquiries.py::test_responder_scope tests/test_activity_chat/test_migration.py (3 passed), then .venv/bin/pytest -q tests/test_activity_chat/test_migration.py::test_inquiry_upgrade_and_guarded_downgrade with the explicit audit rollback case (1 passed). Repeated both four-account L32 smoke commands against the final application and migration; both passed. Only ephemeral databases were migrated.

## L50 review fixes — IMPLEMENTED

The review started from CAMS `55082cd` on `feature/activity-messaging-m1` and cams-h5 `81f0786` on `feat/local-activity-messaging-l4`. The backend already enforced private inquiry audiences. The frontend already had the discussion route, a sender-name mapper and the Chats tab with mock entries.

- **Sender names.** Send acknowledgements and history include nullable `sender_name` from `Student.user_id → User.name`. History uses one bounded profile query per nonempty page after applying the existing message-visibility filter and limit. The UI keeps **You** for self, names other senders alongside any organizer or notice badge, and uses **Unknown sender** for a missing or blank name.
- **My Discussions.** Authenticated students fetch their existing memberships through `GET /api/me/discussions`. The query joins existing rooms, activities and organizations. It returns public message previews of up to 160 characters and their timestamps. Private messages do not affect results or ordering. Rooms with no public posts sort by join time. The page reloads on entry and can reopen each room through its existing membership-checked route.
- **Rollback and boundaries.** Both changes use the existing schema and require no migration or rollback SQL. Roll back the PWA and API commits together to restore the previous interface. Name and list enrichment run in FastAPI over REST. The Redis and Go protocols are unchanged.

### Focused verification

From CAMS, four cases passed on disposable migrated PostgreSQL 15. The strengthened list-only rerun also passed, including later private timestamps and a private-only room.

```sh
.venv/bin/pytest -q --show-capture=no tests/test_activity_chat/test_inquiries.py::test_scoped_history_and_cursor tests/test_activity_chat/test_inquiries.py::test_private_send_and_reply tests/test_activity_chat/test_http.py::test_activity_discussion tests/test_activity_chat/test_joined_discussions.py
.venv/bin/pytest -q --show-capture=no tests/test_activity_chat/test_joined_discussions.py
```

These cases covered named public text, notices, public and private replies, paginated history, blank-name fallback, idempotent sends, role and membership denials, deletion, and public-only list metadata including sort order. The sender payload adds only a name, and the list response omits message and private-audience identifiers.

From cams-h5, 22 focused Node tests passed. Type checking and the H5 build both exited successfully.

```sh
node --test src/modules/discussion/components/discussion-message.test.mjs src/app/data/models/discussion.models.test.mjs src/app/data/api/discussion.api.test.mjs src/modules/student/tests/my-discussions.test.mjs
npm run type-check
npm run build:h5
```

The committed PostgreSQL test also passed a separate local run. It checked matching retries, sender attribution after restart, and identical joined-room results with a newly issued token on a second Uvicorn process.

```sh
.venv/bin/pytest -q --show-capture=no tests/test_activity_chat/test_committed.py::test_committed_races_and_restart
```

The focused L5 mobile Chromium lab passed against disposable PostgreSQL, Redis, the Go gateway, FastAPI and Vite. It checked the empty list and nonmember denial, automatic appearance after joining, public and private timeline attribution, a second sign-in in a fresh browser context, refresh and direct room navigation, notice recovery after reconnect, peer privacy and removal from Chats after deletion.

```sh
PATH="/tmp/cams-local-toolchain/go/bin:$PATH" GOPROXY=off CHAT_LAB_WRITING_ENABLED=true scripts/m2/start-b1.sh .venv/bin/python -c 'import runpy, sys; sys.argv[0] = "../cams-h5/tests/discussion-lab.py"; runpy.run_path(sys.argv[0], run_name="__main__")' /tmp/cams-l5-browser/node_modules/puppeteer-core/lib/puppeteer/puppeteer-core.js l5
```

The lab's initial API setup hit a five-second read timeout. The runner now allows 20 seconds for fixture requests. The broader L4 browser workflow encountered login/composer input automation failures and an activity-detail Redis dependency that the launcher disables with its lifespan setting. The focused L5 mode used real login through the auth store and REST fixture sends. The existing L4 browser script remains available separately. The full repository suite, native clients, physical devices and manual owner review remain untested in this change set.

Backend commits `c968349` and `369d1e2`. PWA commits `45ad8f3` and `51e18c3`. Next task is **L50 owner manual acceptance**, pending the owner's decision.

## L50 owner decision — 2026-11-23

OWNER_ACCEPTED. The owner confirmed local messaging after reviewing the sender-name and persistent My Discussions fixes above. The prior pending entries describe earlier handoffs. This decision records manual review and adds no automated test result.
