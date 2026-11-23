# Campusly Messaging & Cloud Engineering — Constitution v0.3 (handoff draft)

**Authority:** This reconciles the user's latest local-first workflow with the existing engineering documents. It is a **proposed repository replacement**, not evidence of a code change, course submission or deployment. The checked-out repository and accepted business spec/ADRs govern what is currently implemented. See `MILESTONES.md` for current task state, not old target windows.

## A. Purpose and precedence

**Primary outcome:** a working, locally owner-validated Campusly activity discussion feature for organization presidents, authorized activity support organizers and students. **Secondary, subsequent outcome:** controlled cloud infrastructure experiments and an evidence-backed Cloud Computing report. **Future:** permitted AI participation and ML evaluation, deliberately deferred.

Priority for decisions: current explicit owner instructions > later owner-approved product/ADR amendment > current checked-out code for implementation facts > historical handoffs/ledgers for evidence of prior work. Current code does **not** automatically authorize product behavior; proposed private inquiries must be reconciled with the approved v0.4 messaging spec and an amendment before implementation.

No internal schedule, arbitrary report-length target or automatic progression into cloud/AI work. Actual academic delivery requirements remain important and must be verified from official instructions, never guessed from an older draft.

## B. Phase boundary and owner control

1. **LOCAL_PRODUCT:** Build public discussion, private organizer inquiries, notices/pinning, link join, reply/history/reconnect, PWA integration and local error states using the existing local dev environment. Run focused tests and write engineering evidence. Do not start formal Cloud benchmarking, Kubernetes, Docker credit use or Cloud report assembly.
2. **LOCAL_OWNER_REVIEW:** Owner manually exercises the integrated feature on their machine, reports issues and explicitly accepts or requests fixes. This is a functional approval gate, *not* an assertion that the owner completed comprehensive technical study.
3. **CLOUD_RESEARCH:** Only after the owner **separately authorizes** this phase, audit the current baseline and historical experiment evidence, inspect the entire system for scale-out constraints, design and execute fair comparison experiments, and draft the Cloud report.
4. **OWNER_ACADEMIC_REVIEW:** Verify sources, raw data, results, template, academic rules and final submission; no agent may claim the owner studied, defended or submitted work. Detailed technical study and teach-back can follow engineering/report preparation, but the owner must confirm accuracy and applicable course rules before submission.
5. **AI/ML_BRAINSTORM:** Future explicitly approved phase. Do not select models, design autonomous reply policies, implement agent workers, create ML benchmark data or draft the ML report now.

No production/staging/tester deployment (including exposing a local port to the internet), pushes, merges, shared-space/Notion changes, payment or credit expenditure, publication, destructive data operation, reminders or submission without explicit approval. Local disposable migrations and test data are allowed only within an approved local development task after inspecting existing setup.

## C. Product invariants — preserve the approved activity baseline

- Exactly one activity discussion group is auto-provisioned when the organization president creates the activity; idempotent recovery, no duplication on publish/re-publish, no per-session rooms.
- Membership: any authenticated active student joins through the announcement-post opaque link; **never** depends on registration, waitlist, attendance, major/level, team or participation status. Joining creates no registration.
- Rooms have only `Exists` and `Deleted`. President-only permanent hard-delete; no automatic closing/recreation; activity, registrations and attendance survive chat deletion. Notice publication, pin/unpin and deletion are under the central organization-manager capability.
- Keep stable room/message IDs, ordered room sequences, client send idempotency, pagination and reconnect/history recovery. Offline recovery uses PostgreSQL, not a Redis delivery guarantee.
- No member bans/removal, message edits/deletes, read-only/archive states, status badges, voice/video, general DMs or per-activity organizer-only rooms in the local product.

### Newly proposed private organizer inquiry extension

The owner favors **one visible activity discussion timeline**, not a separate required inbox or DM UI. A joined student may initiate a private message using a composer control or `/private`. It is visible only to that student and explicitly authorized **activity support organizers**. Replies inherit the parent's visibility **and original private student audience**, immutably; organizers may not reply publicly to a private parent. Students' history contains public messages plus **their own** private messages; other students must not receive content **or private metadata**. A lightweight organizer filter is optional.

The president can respond privately. Extra activity responders require **explicit activity-scoped assignment**, not ordinary room membership, volunteering or executive-group membership. Keep `can_handle_activity_inquiries(...)` distinct from president-only notice/pin/delete authority. Revoked responders lose private access; any access to historical inquiries after role changes must be documented and tested. Build this extension only after updating the business spec/ADR and checking real roles, schema and migrations.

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

Horizontal scaling is a **research-phase** question, not a prerequisite for local feature acceptance. After approval, inspect and modify FastAPI workers/DB pooling/PostgreSQL/Redis/dispatcher/load balancing/Go gateway only as justified; gateway independence does not prove system-wide horizontal scalability. Kubernetes is an isolated experiment, never an automatic production migration.

## F. Engineering execution and test selection

- One small active task ID at a time (see `TASKS.md`), progress after verified engineering dependencies rather than waiting for comprehensive user study at every step. Owner approval is mandatory at the explicit phase boundary or for scope/security/deployment/payment changes.
- Before edits, inspect actual code/configuration and `git status` plus applicable acceptance spec; track reversions. Use a new ADR for significant changes. Avoid duplicating or silently overwriting existing records.
- **Tests are change-scoped by default**: changed behavior + directly affected security/authorization/protocol/migration areas. Start narrow, expand only for demonstrated dependencies. A full repository suite requires **explicit owner approval** and is never a default task gate. Record exact commands/pass/fail/omissions.
- Every local task: focused positive/negative tests, minimal documentation and diagram changes as applicable, failure/debug log, small contextual commits and a task handoff. Do **not** run formal performance experiments or write Cloud/ML report sections yet.
- Every research task (only after authorization): frozen manifest, repeatable methods, controlled variables, raw data and audit, failures and limitations, then corresponding Cloud report section/figures. Never claim unmeasured gains, exactly-once live fanout, Kubernetes production tolerance or statistical certainty without evidence.
- Use synthetic/approved data. No real student conversation in public reports, external models or third-party systems without policy/consent review. Keep secrets out of commits, logs and reports.

## G. Evidence and learning separation

Track these states **independently**: `IMPLEMENTED`, `TESTED`, `ENGINEERING_VERIFIED`, `LOCAL_OWNER_ACCEPTED`, `RESEARCH_AUTHORIZED`, `RESEARCH_OBSERVED`, `REPORT_DRAFTED`, `OWNER_REVIEWED`, `LEARNED`, `SUBMITTED`. Historical runs belong to historical revisions. A reported revert means current availability is **unknown until audit**; never silently resurrect it.

AI agents may implement and write engineering materials first; the owner can do comprehensive learning from code, logs and report later. Before an actual academic submission, the owner must check correctness, sources, figures, requirements and own the final work. Academic submission and deep subsequent study are distinct gates.

Keep code, migrations, scripts, ADRs, diagrams, detailed task evidence and raw experiments in the repository. Private Notion may hold durable decisions and project links **only upon separate authorization**; it is not a required coding-agent dependency. Blog drafts are not automatically published.

## H. Source references and precedence

- Approved activity business baseline: `docs/specs/Campusly_Activity_Messaging_Business_Spec_DRAFT_v0.4.md`; ADR-0024 and ADR-0025. Private-inquiry amendment **PENDING** until reconciled in the real repository.
- `docs/engineering/ARCHITECTURE.md`, `MILESTONES.md`, `TASKS.md`, `DEFINITION_OF_DONE.md`, `LEARNING_WORKFLOW.md`, `RESEARCH_PROTOCOL.md`.
- `docs/plans/CAMPUSLY_MESSAGING_PLAN.md`, `docs/plans/CLOUD_COMPUTING_RESEARCH_PLAN.md`.
- Earlier M1–M4 evidence ledgers are historical, not automatically the present branch state; the prior milestones snapshot is in `docs/engineering/history/` in this package.

If a file is absent from the actual repository, record it as absent and decide whether adding it is an approved task. Do not infer implementation from document existence.
