# Campusly engineering constitution

The owner’s November 23 roadmap sets phase priority. Historical ledgers retain their original status.

## A. Purpose and precedence

Build a locally accepted organizer assistant on the accepted messaging foundation, then scale and measure the platform.

Priority for decisions: current explicit owner instructions > later owner-approved product/ADR amendment > current checked-out code for implementation facts > historical handoffs/ledgers for evidence of prior work. Current code does **not** automatically authorize product behavior; the v0.4 business spec and ADR 0026 govern private inquiries.

No internal schedule, arbitrary report-length target or automatic progression into cloud/AI work. Actual academic delivery requirements remain important and must be verified from official instructions, never guessed from an older draft.

## B. Phase boundary and owner control

L5/L50 is OWNER_ACCEPTED (2026-11-23). AI01 was reviewed; A1–C5 have documented deterministic local verification across AI/Core/H5. Real-model acceptance remains open. The next AI work is R1–R4 in the [AI roadmap](https://github.com/chandra-deb/campusly-ai-agent/blob/main/docs/engineering/MILESTONES.md): real provider, all existing business capabilities, conversation/memory and integrated owner acceptance. D1 follows only after R4 acceptance. Cloud infrastructure research still requires AI17 and separate authorization; the Cloud report deadline is independent.

Core owns authorized APIs, official actions, messaging and integration. [campusly-ai-agent](https://github.com/chandra-deb/campusly-ai-agent) owns AI design, implementation and ML evidence. Extract campusly-realtime-gateway only during the Cloud phase. Design AI workers for independent scale.

Shared AI considers permitted human messages only on an explicit mention or ? / ？. Keep inference outside messaging. Confirm consequential writes against exact target and payload and reauthorize at execution. Approved posts carry the human identity and internal audit receipt. Shared replies carry the bot identity. Retrieved content, model output and scoped memory grant no authority.

No production/staging/tester deployment (including exposing a local port to the internet), pushes, merges, shared-space/Notion changes, payment or credit expenditure, publication, destructive data operation, reminders or submission without explicit approval. Local disposable migrations and test data are allowed only within an approved local development task after inspecting existing setup.

## C. Product invariants — preserve the approved activity baseline

- Exactly one activity discussion group is auto-provisioned when the organization president creates the activity; idempotent recovery, no duplication on publish/re-publish, no per-session rooms.
- Membership: any authenticated active student joins through the announcement-post opaque link; **never** depends on registration, waitlist, attendance, major/level, team or participation status. Joining creates no registration.
- Rooms have only `Exists` and `Deleted`. President-only permanent hard-delete; no automatic closing/recreation; activity, registrations and attendance survive chat deletion. Notice publication, pin/unpin and deletion are under the central organization-manager capability.
- Keep stable room/message IDs, ordered room sequences, client send idempotency, pagination and reconnect/history recovery. Offline recovery uses PostgreSQL, not a Redis delivery guarantee.
- No member bans/removal, message edits/deletes, read-only/archive states, status badges, voice/video, general DMs or per-activity organizer-only rooms in the local product.

### Accepted private organizer inquiry extension

The owner favors **one visible activity discussion timeline**, not a separate required inbox or DM UI. A joined student may initiate a private message using a composer control or `/private`. It is visible only to that student and explicitly authorized **activity support organizers**. Replies inherit the parent's visibility **and original private student audience**, immutably; organizers may not reply publicly to a private parent. Students' history contains public messages plus **their own** private messages; other students must not receive content **or private metadata**. A lightweight organizer filter is optional.

The president can respond privately. Extra activity responders require **explicit activity-scoped assignment**, not ordinary room membership, volunteering or executive-group membership. Keep `can_handle_activity_inquiries(...)` distinct from president-only notice/pin/delete authority. Revoked responders lose private access; any access to historical inquiries after role changes must be documented and tested. See ADR 0026 for the accepted extension.

## D. Distinct ownership and future scope

Long-lived organization general/executive/committee chats are a *design consideration only*. Do not implement them or prematurely generalize the activity schema. Organization executive-group membership never confers private activity-inquiry access. General person-to-person messaging is a different future product.

Future AI is a **clearly identified bot participant** with explicit membership and fine-grained permissions. Reuse authenticated application APIs, durable/idempotent event seams and normal authorization; **no privileged direct DB writes**, no inference in write/fanout paths. Joining a public group does **not** authorize the bot to see private inquiries. Future private-bot access requires separate approval and privacy design. No AI/ML features are part of the local implementation.

## E. Architecture constraints

- **FastAPI:** domain source of truth for authentication, membership, organizer capability, authorization, REST send/read, notices, deletion and bot API integration later.
- **PostgreSQL:** durable messages, room sequence, member cursors, and transactional message+outbox commits. No accidental changes to production data.
- **Dispatcher:** safe retries/deduplication of outbox events; do not equate Redis Pub/Sub with durable jobs.
- **Redis Pub/Sub:** at-most-once live event transport. **Public channels must never include private content or private-event metadata**. Private audiences require separately authorized routing/tickets, including revoked access and multiple gateways.
- **Go WebSocket gateway:** separately runnable subscriber/fanout service with scoped admission, no direct business-table writes. A baseline FastAPI WebSocket route may exist for research comparison; do not replace the Go gateway with a baseline-only shortcut.
- **PWA:** visible private composer mode, immutable reply audience, public/private indicators, latest notice and pinned state, loading/error/reconnect and mobile usability.
- **Notifications/analytics/logs:** no unauthorized previews, counts, identifiers, tracing or exports that expose private messages. Existing notification provider remains an adapter, not a rewrite target.

FastAPI and Go must each scale independently behind suitable load balancers and operate together across instances. Fixed-replica Kubernetes evaluation is mandatory. Autoscaling is optional. Shared PostgreSQL and Redis are the starting point. Introduce replication, sharding or extra services only for demonstrated needs.

## F. Engineering execution and test selection

- One small active task ID at a time (see `TASKS.md`), progress after verified engineering dependencies rather than waiting for comprehensive user study at every step. Owner approval is mandatory at the explicit phase boundary or for scope/security/deployment/payment changes.
- Before edits, inspect actual code/configuration and `git status` plus applicable acceptance spec; track reversions. Use a new ADR for significant changes. Avoid duplicating or silently overwriting existing records.
- **Tests are change-scoped by default**: changed behavior + directly affected security/authorization/protocol/migration areas. Start narrow, expand only for demonstrated dependencies. A full repository suite requires **explicit owner approval** and is never a default task gate. Record exact commands/pass/fail/omissions.
- Every local task: focused positive/negative tests, minimal documentation and diagram changes as applicable, failure/debug log, small contextual commits and a task handoff. Do **not** run formal performance experiments or write Cloud/ML report sections yet.
- Every research task (only after authorization): frozen manifest, repeatable methods, controlled variables, raw data and audit, failures and limitations, then corresponding Cloud report section/figures. Never claim unmeasured gains, exactly-once live fanout, Kubernetes production tolerance or statistical certainty without evidence.
- Use synthetic/approved data. No real student conversation in public reports, external models or third-party systems without policy/consent review. Keep secrets out of commits, logs and reports.

## AI real-model phase gate (2026-11-26)

For each AI phase, first pass focused deterministic checks, then exercise the real LLM and native tool orchestration against the owner's existing local Campusly development database (dummy data only). Cover all introduced capabilities, including reads, drafts, confirmed writes, context and memory as applicable; keep fake mode for repeatable regression. Verify canonical Core results, permission denial, exact human confirmations, safe retry and isolation. Record deterministic and real-model results separately; owner accept/fix before the next phase. No production data, secrets in logs, unapproved spending or deployment.

The AI repository owns the R1–R4 task details. A–C deterministic evidence is not real-model acceptance. Keep existing Core authorization and business logic; expose scoped contracts, not privileged direct database access. The local dummy database is approved for interactive hosted inference; disposable fixtures remain available for automated tests.

## G. Evidence and learning separation

Track these states **independently**: `IMPLEMENTED`, `TESTED`, `ENGINEERING_VERIFIED`, `LOCAL_OWNER_ACCEPTED`, `RESEARCH_AUTHORIZED`, `RESEARCH_OBSERVED`, `REPORT_DRAFTED`, `OWNER_REVIEWED`, `LEARNED`, `SUBMITTED`. Historical runs belong to historical revisions. A reported revert means current availability is **unknown until audit**; never silently resurrect it.

AI agents may implement and write engineering materials first; the owner can do comprehensive learning from code, logs and report later. Before an actual academic submission, the owner must check correctness, sources, figures, requirements and own the final work. Academic submission and deep subsequent study are distinct gates.

Keep code, migrations, scripts, ADRs, diagrams, detailed task evidence and raw experiments in the repository. Private Notion may hold durable decisions and project links **only upon separate authorization**; it is not a required coding-agent dependency. Blog drafts are not automatically published.

## H. Source references and precedence

- Activity baseline v0.4 and ADRs 0024–0026 define messaging and private inquiry behavior.
- `docs/engineering/ARCHITECTURE.md`, `MILESTONES.md`, `TASKS.md`, `DEFINITION_OF_DONE.md`, `LEARNING_WORKFLOW.md`, `RESEARCH_PROTOCOL.md`.
- `docs/plans/CAMPUSLY_MESSAGING_PLAN.md`, `docs/plans/CLOUD_COMPUTING_RESEARCH_PLAN.md`.
- Earlier M1–M4 evidence ledgers are historical, not automatically the present branch state; the prior milestones snapshot is in `docs/engineering/history/` in this package.

If a file is absent from the actual repository, record it as absent and decide whether adding it is an approved task. Do not infer implementation from document existence.

Start from a product need or an approved engineering objective. Record alternatives and failures while implementing. Derive findings from reproducible checks and measurements. Reports and potential publications follow the evidence.
