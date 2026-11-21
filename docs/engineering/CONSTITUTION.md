# Campusly Messaging & AI Engineering Lab — Engineering Constitution v0.2

**Drafted:** 2026-11-20  
**Amended:** 2026-11-20 — parallel living course reports and instructor AI permission  
**Project type:** product engineering + reproducible research  
**Current phase:** Planning; no implementation claimed  
**Near-term external deadline:** Cloud Computing final report, **2026-12-08** (PDF + printed copy, minimum twenty five body pages(more would be better) excluding cover/abstract/references per previously supplied requirements).  
**Machine Learning report deadline:** Not yet established. Instructor approved *LLM-agent engineering as a topic*; confirm other submission requirements and deadlines.

## A. Project intent and explicit boundaries

**Mission.** Build an activity-aware messaging capability for Campusly which lets the president (and later, approved organizers) run official communications, answer student questions and eventually delegate repetitive operations to a governed AI assistant. Produce measurable, reproducible engineering evidence as we build.

**Why one project / three questions:**

- **Product question:** Can an activity organization use Campusly instead of a WeChat activity group for announcements, questions and routine coordination?
- **Cloud Computing research question:** Under defined workloads and failure scenarios, how do the single-process messaging baseline and a separately deployable real-time gateway compare in latency, resource cost, delivery recovery and operational complexity?
- **Machine Learning research question:** On a labeled dataset of Campusly activity questions, how do FAQ/rule-based answers, LLM-only responses and an authorized LLM with activity-data retrieval/tools compare in accuracy, appropriate abstention, escalation and latency/cost?

A successful engineering project does not automatically constitute a publishable paper. Research value requires a precise hypothesis, baselines, honest measurements, limitations and reproducibility.

**Fixed decisions (agreed):**
- President-first product for this release (additional organizers are a **[Future]** extension); activities originate in existing Campusly backend.
- One principal discussion room per activity; multiple rooms supported, but concurrent activities per organization are uncommon. Optimize UI for one prominent current activity.
- Custom, purpose-limited messaging logic, not a managed third-party chat SDK.
- FastAPI owns authentication, authorization, activity and message business rules; PostgreSQL owns persistent messages; Redis helps with real-time fanout; a Go WebSocket gateway can be introduced as an independent deployment after the messaging domain is stable.
- Future AI is a separate consumer and *authorized participant*, never a direct privileged database writer.
- Existing notifications continue; provider integration is an adapter boundary, **not** a current feature-development track.

**Scope of messaging MVP:** group auto-created when the president creates an activity, link-based joining by any authenticated student, text sending, paginated message history, ordered room sequence, announcements and pinning, basic reconnect and missed-history sync, minimal mobile PWA discussion view, president-only controls, manual hard delete of a group, observability, security tests.

**Explicitly excluded from initial MVP:** voice/video, complex media, social feed, arbitrary nested group hierarchies, read receipts per message for every person, sophisticated reactions, new notification integrations, full autonomous agents, multi-region deployment, Kubernetes, premature microservices; also participation-status badges, registration/attempt-based auto-join, member removal/blocking/moderation, message editing/deletion, per-session rooms, and read-only/archive room states (all per the approved business spec).

**Approved business baseline (2026-11-21):** `docs/specs/Campusly_Activity_Messaging_Business_Spec_DRAFT_v0.4.md` — where this constitution or `ARCHITECTURE.md` conflicts with that spec on product behavior, the spec wins.

## B. System architecture and boundaries

```mermaid
flowchart TD
    U[Campusly PWA / future Android] -->|REST: send, history, admin| API[FastAPI — Messaging Domain]
    U <-->|WebSocket: events| GW[Go Real-time Gateway — M2, mandatory]
    API -->|transaction| DB[(PostgreSQL: messages + outbox)]
    DB -->|undelivered events| DIS[Outbox dispatcher]
    DIS -->|live fanout| R[(Redis Pub/Sub)]
    R --> GW
    DIS -->|durable task dispatch| Q[Worker queue / durable stream]
    Q --> AI[Future AI Worker]
    AI -->|authorized read APIs / post bot replies| API
    API --> N[Notification port / adapter]
```

**Important architectural nuance:** In initial tests, a FastAPI WebSocket implementation *may be used as the baseline*; the Go gateway is a subsequent implementation rather than a prerequisite. Redis Pub/Sub is at-most-once live fanout only. Offline delivery is recovered through PostgreSQL history. Durable AI jobs use a persisted outbox plus an acknowledged queue/worker mechanism and idempotent consumers. Avoid presenting Pub/Sub alone as reliable AI job delivery.

**Service ownership rules:**
1. FastAPI controls link-based membership and president-scoped management permissions, and validates all writes.
2. The Go gateway manages connections, room subscriptions, heartbeat/ping, slow clients and broadcast; it never edits business tables.
3. The gateway must validate short-lived, scoped authorization on subscribe and close subscriptions on group hard-delete, which is the only access-terminating event in this release; room IDs are not access credentials.
4. PostgreSQL commits a message and outbox event in one transaction; dispatchers retry. Consumers deduplicate by `event_id`.
5. Clients use `client_message_id`/idempotency keys; the API returns canonical server IDs and sequence numbers. Rooms have monotonically increasing server-side sequence numbers; reconnect uses `after_sequence` or another stable cursor.
6. No LLM invocation may sit in message persistence or live-broadcast critical paths.
7. External notifications are triggered by domain events through a provider interface; current implementation stays intact.

### Send-message flow

```mermaid
sequenceDiagram
    autonumber
    participant C as Campusly client
    participant F as FastAPI
    participant P as PostgreSQL
    participant D as Outbox dispatcher
    participant R as Redis
    participant G as Go gateway
    participant A as Future AI worker
    C->>F: POST /rooms/{id}/messages (client_message_id)
    F->>F: Authenticate + authorize membership + validate
    F->>P: BEGIN; insert message + outbox event; COMMIT
    P-->>F: message_id + room_sequence
    F-->>C: 201 created (canonical IDs)
    D->>P: Poll pending outbox events
    P-->>D: message-created event
    D->>R: Publish room event
    R-->>G: Deliver event to subscribed gateway
    G-->>C: WS message.created (if connected)
    D->>A: Future durable AI work item (if eligible)
    Note over C,P: On reconnect, GET messages after last durable sequence
```

### Room lifecycle

```mermaid
stateDiagram-v2
    [*] --> Exists: President creates activity
    Exists --> Deleted: President hard-deletes group
```

Only two room states: **Exists** and **Deleted**. Hard delete permanently removes the group, membership records and messages; no restore path and no automatic recreation. Activity status (draft/published/active/completed/cancelled/archived), registration windows and waitlist changes do not move room state and never create, close or remove a group. There are no read-only or archived room states in this release.

## C. Data contracts and security invariants

**Proposed conceptual tables** (schema details belong in repository migrations): `chat_rooms` (`activity_id`, status, metadata), `chat_members` (user, joined_at), `chat_messages` (room, sender identity, type, text, sequence, created_at, client_message_id), `chat_read_state` (per-user last seen sequence), `outbox_events` (event ID, type/version, aggregate, delivery status/retry). Use actual Campusly user/organization/activity IDs via existing models. No member role or revoked-at column is needed in this release because there is no member removal or in-group organizer role.

**Hard requirements:**
- A user can access only rooms they joined via the group link, and only while that room exists; management abilities are president-only in this release.
- The server enforces maximum message size, rate limits, pagination caps, and audit logs of privileged actions (notice publishing/pinning and group deletion). There are no moderation controls in this release.
- Distinguish regular messages, bot messages and official announcements with validated identities and types.
- Do not expose student data or real conversations to external LLM vendors without a reviewed privacy/consent policy. Begin evaluations with synthetic or approved anonymized cases.
- The documented history policy is: messages are retained until the president hard-deletes the room, which permanently removes them. There is no other retention, archive or soft-delete state and no silent infinite-retention assumption.
- WebSocket availability is **not** a guarantee of notification delivery or offline delivery.
- Test broken permissions, disconnections, duplicate sends, slow clients and failed services before pilot use.

## D. Engineering working agreements (enforced at every milestone)

1. **One active milestone.** Start the next milestone only when the current one's exit criteria are met, or document an explicit scope change.
2. **Source of truth separation.** Repository: source code, API schemas, ADRs, Mermaid diagrams, benchmark scripts, fixtures and raw results. Private Notion: project plan, milestones, decisions, links, review notes. Blog: a public *sanitized* explanation of findings.
3. **Documented decisions.** For significant architectural changes, use a short ADR: context, alternatives, decision, tradeoffs, consequences, revisit condition.
4. **Tests are mandatory.** No feature is 'done' until automated tests pass and at least one documented manual failure/recovery scenario succeeds.
5. **Evidence over assertions.** Never invent benchmark numbers, source citations, experiments, approval, production results or 'completed' statuses. Distinguish proposed targets from measured outcomes.
6. **Small changes.** Work in small reviewable commits/PRs; use a reproducible setup, typed interfaces, migrations, lint and formatting. Protect existing production APIs.
7. **Security first.** Authenticate and authorize at every service boundary, minimize permissions and log redacted structured events. Never publish secrets, participant identities, access tokens or private transcripts.
8. **AI is optional infrastructure.** Messaging must operate without the AI worker. Consequential AI actions require permission checks, audited tools and human confirmation when appropriate.
9. **Keep infrastructure modest.** Docker Compose first; no Kubernetes or extra machines unless measurements demand them.
10. **Academic integrity and AI assistance (updated 2026-11-20).** User confirms the Cloud Computing teacher withdrew the previous no-AI rule. AI is allowed for coding, diagrams, experiment planning, blog drafts, report drafts and revision. User must personally study, cross-check, edit, and be able to defend submitted work; other assignment requirements still apply. ML instructor approved LLM-agent engineering as the ML report topic; confirm its deadline and remaining rules.
11. **Keep graduation and Fall 2027 applications protected.** Course deliverables take priority over optional optimizations, and existing research commitments must be explicitly reprioritized rather than quietly dropped.
12. **Scope changes require a tradeoff.** Every new feature request must identify a milestone it delays or a later phase that absorbs it.


### Parallel report writing and teach-back (binding amendment)

**A milestone has four parallel tracks:** (1) implement and test, (2) write/update architecture diagrams and ADR/failure log, (3) draft the relevant engineering blog, and (4) update the cumulative Cloud or ML course-report draft. All four advance as work occurs rather than being postponed.

- **Messaging milestones:** Update `docs/reports/CLOUD_REPORT_DRAFT.md` from Milestone 0 onward. Include background, architecture, research methodology, observed experiments, limitations and references incrementally. If a milestone yields no data, leave an explicit **PENDING / NOT MEASURED** marker, never pretend the experiment occurred.
- **AI milestones:** Update `docs/reports/ML_REPORT_DRAFT.md` in the same incremental way. LLM or agent demonstrations are not substitutes for measured comparisons and labeled evaluation cases.
- **Learning loop:** At every milestone, user studies the code and drafts, asks questions where implementation and explanation diverge, receives first-principles explanations, then demonstrates understanding with a short teach-back and a few diagnostic questions. “Code works” and “user understands it” are separate status fields. **Owner exception (2026-11-21):** for M1–M4 this loop is combined into one session after M4, as recorded in `MILESTONES.md`; drafts stay drafts until then.
- **Final authorship:** AI may generate drafts, experiments, diagrams and explanations, but the user checks source citations, code/runtime facts, figures, and numerical claims, edits/rephrases the report and can defend the outcomes. Draft is never silently promoted to final.
- **Traceability:** Each measured claim links to Git revision, test command, environment, raw data and figure. Blogs and report excerpts reference the same durable evidence. Nothing sensitive or student-identifying is published.
- **Where files live:** This repository is authoritative for source, technical documentation, reports and reproducible evidence. Notion can mirror high-level decisions and progress but is not required for a coding agent to work. The user, not an agent acting automatically, decides whether or when to sync to Notion.

### Definition of Done (DoD)

- [ ] Code/build or experimental artifact runs from documented steps.
- [ ] Functional and security checks pass; failing scenarios and limitations noted.
- [ ] At least one **Mermaid** architecture/sequence/state diagram is current, when architecture changed.
- [ ] Commit hash, environment, dependencies and configs captured.
- [ ] Raw measurements and scripts saved, if an experiment was performed.
- [ ] Decision/failure log contains what was tried, what failed, why and what changed.
- [ ] Technical blog/research note drafted with evidence link (or an explicit documented exception).
- [ ] Relevant course report draft section updated **at this milestone**; planned claims distinguished from measured outcomes.
- [ ] Student read the changed source, reviewed draft claims, and completed a short teach-back or answered learning questions (or explicitly marked pending review).
- [ ] Milestone acceptance criteria checked honestly; remaining known issues recorded.

## E. Phased roadmap (targets, not promises)

### Phase 0 — Charter, reproducible sandbox and constraints (Nov 20–22)
**Deliverables:** choose repository/module boundary; confirm class report rules, academic restrictions and ML deadline; Mermaid v0 diagrams; test activity and two dummy accounts; Docker Compose reproducible dev setup; define experiment baseline and metrics. **Gate:** documented setup runs and architecture decisions are reviewable.

### Phase 1 — FastAPI persistent messaging domain (Nov 23–26)
**Deliverables:** activity room lifecycle, membership authorization, text message insert, idempotency and paginated history; DB migrations; automated tests for unauthorized access and duplicates. **Gate:** two authorized test accounts exchange messages via HTTP; messages persist through restarts and denied users cannot read/write.

### Phase 2 — Live delivery prototype and Go gateway (Nov 27–30)
**Deliverables:** working WebSocket prototype, Go gateway with health checks, scoped subscriptions, Redis live fanout, reconnect/history recovery, event delivery measurement instrumentation. **Gate:** baseline and gateway configuration can be started through scripts; multi-client broadcast and disconnect/reconnect demonstrated. **If delayed:** narrow to baseline and treat Go as an experimental extension, not a requirement to complete the Cloud report.

### Phase 3 — Cloud experiment and evidence package (Dec 1–3)
**Deliverables:** workload generator; benchmark protocol; test 1 and 2 deployment configurations if feasible; failure injection; raw CSV/JSON outputs, graphs and reproducibility manifest; summary of limitations. **Gate:** repeated trials with valid comparisons; no fabricated performance metrics.

### Phase 4 — Cloud course submission (Dec 4–8)
**Deliverables:** finalize the continuously updated AI-assisted report draft with student-led study, editing and evidence verification; follow official template (minimum twenty five body pages, more would be better); citations; figures from real experiments; PDF; printed copy; submit by **Dec 8**. Reserve Dec 7 for printing/verification. **Gate:** student can defend claims and experiment details; the report meets course rules and PDF/print are ready.

### Phase 5 — Production-ready activity discussion (after Cloud report)
**Deliverables:** responsive PWA room UI, announcements, monitoring, production-safe rollout, organization pilot, real feedback. Room archive, moderation and additional organizers are **not** in the approved baseline and would need a separate scope decision. **Gate:** the president can operate one actual activity safely without requiring unofficial chat for routine updates (provided notification delivery is separately validated).

### Phase 6 — ML / LLM agent engineering (after messaging interfaces stabilize)
**Deliverables:** approved activity-FAQ evaluation set; controlled baseline implementations; explicit `@CampuslyAI` or ask-assistant workflow; authorized read tools; citations/evidence in responses; escalation; logs, usage and cost metrics; ML report written under class rules. **Gate:** held-out evaluation and ablation results support specific conclusions, including failure cases. **Deadline:** to be determined from course syllabus.

### Phase 7 — Product expansion and research extension
**Optional:** organizer copilot, controlled workflows, AI proactive monitoring, production telemetry, resource scaling studies and supervisor-oriented research write-up. These do not block the Cloud deadline.

## F. Cloud Computing study design

**Working title:** *Design and Experimental Evaluation of an Activity-Aware Real-Time Messaging Architecture Using FastAPI, Redis, and a Go Gateway*.

**Research hypothesis H1:** Under a controlled concurrent-client workload, separating live WebSocket fanout from message persistence changes resource utilization, tail latency and failure isolation relative to a simpler integrated baseline. **Direction of improvement is unknown until measured.**

**Baselines / conditions:**
- **B0:** FastAPI REST writes + PostgreSQL + FastAPI WebSocket baseline (a single worker or explicitly characterized setup).
- **B1:** FastAPI REST writes + PostgreSQL + Redis + Go gateway. Same payload shape, same workload generator, comparable instance sizes.
- **B2 (stretch):** B1 with two Go gateway replicas to test multi-instance fanout.

**Workload matrix (initial proposal, adjust to hardware):** 50 / 200 / 500 concurrent connections; 1 / 5 / 20 messages/sec per active room; 1 versus multiple rooms; 128-byte and 1-KiB payloads; planned test duration and warm-up standardized. Do not overload machines beyond safe limits.

**Required metrics:** message send API latency p50/p95/p99; persistence success; WebSocket fanout delivery latency p50/p95/p99; throughput; CPU/memory; disconnect/reconnect duration; successful history recovery; duplicate count; error rate; recovery after restarting Redis or gateway; deployment complexity/operational cost. Avoid mixing end-to-end latency with DB-write latency without labeling them.

**Method:** describe hardware, operating system, Docker limits, versions, network, clock/latency methodology, random seeds, simultaneous background workloads, trial duration, warmup and at least three trials when feasible. Export raw data. If clocks aren't synchronized, measure end-to-end delays using a loopback/acknowledgment test protocol, not arbitrary wall-clock subtraction across hosts. Report medians and variability; don't claim statistical significance without adequate trials.

**Report structure:** Motivation → background → design + diagrams → experimental setup → results → analysis → failure modes → limitations → conclusion → references. Report completion is independent of production deployment.

**Fallback if Go integration isn't ready by Nov 30:** evaluate persistent messaging with FastAPI alone, live fanout with Redis or without it, and failure/reconnect characteristics; accurately narrow the title and hypothesis. A truthful, small study is better than an unfinished ambitious one. **Owner amendment (2026-11-21):** this fallback is withdrawn for M2 — the Go gateway must be runnable. Any scope reduction requires a new explicit owner decision; a blocked gateway is reported as a blocker, not silently dropped.

## G. Machine Learning / LLM study design

**Working title:** *Evaluating Tool-Grounded LLM Assistance for Activity-Group Question Answering and Human Escalation*.

**Research question:** Does access to authorized live activity records and explicit escalation policies improve reliable answers over FAQ and prompt-only approaches?

**Conditions:**
- **M0:** Deterministic keyword/FAQ routing baseline.
- **M1:** LLM with supplied static activity description only.
- **M2:** LLM with read-only activity/registration tools, grounded responses and abstention/escalation policy.
- **M3 (stretch):** M2 plus conversation summaries or retrieval, if M2 is well measured.

**Dataset:** start with 60–100 **synthetic or properly approved anonymized** questions: straightforward facts, ambiguous requests, missing data, private-account questions, conflicting policies, adverse/safety cases, prompt injections, out-of-scope chat and requests to change records. Make a labeled split for development/held-out evaluation; ground truth cites approved data sources and required action. Do not leak privileged student information into prompts or blogs.

**Evaluation:** correctness, groundedness, abstention appropriateness, escalation precision/recall, sensitive-data leakage checks, hallucination rate, p50/p95 response latency and per-question model cost. Report confusion matrices and concrete error examples. Control prompt/model/config versions and use repeated trials when stochasticity matters. Never interpret a successful demo as an ML evaluation.

**Governance:** AI doesn't self-approve record modifications; write tools are separate and require authorization through the organization-manager capability (president-only in this release), confirmations, audit trails and retries/idempotency. A human should handle serious disputes and safety-critical matters.

## H. Repository structure (illustrative; the actual existing staging tree must be inspected first)

```text
<existing repository root>/
  AGENTS.md                      # primary coding-agent entry point
  CLAUDE.md                     # Claude Code entry point
  .github/copilot-instructions.md
  .cursor/rules/campusly.mdc
  docs/
    README.md
    engineering/                 # canonical constitution, milestones, diagrams, gates
    reports/                     # living Cloud and ML report drafts
    templates/                   # blog, experiment, ADR templates
    architecture/                # additional implementation diagrams (as needed)
    engineering-log/             # timestamped failures and lessons (as needed)
    experiments/                 # scripts/manifest/raw results (as needed)
    blogs/                       # milestone blog posts (as needed)
  <existing FastAPI source and tests>  # inspect actual staging tree; do not rename
  services/realtime-gateway/     # M2 Go service, mandatory per owner decision 2026-11-21
```

Do not reorganize existing Campusly repositories without inspection. Paths are illustrative except the instruction/docs files supplied by this pack. Place them in the existing staging-derived repository root; do not create a second application or move backend files without a separate decision.

## I. Engineering journal / experiment discipline

For every substantive engineering session record:

```text
Date / milestone / ticket:
Goal and hypothesis:
State before change (commit / environment):
What I changed:
Observed behavior (logs or evidence, redacted):
Failures / root cause / alternative explanations:
How I verified the fix:
Before/after measurements (if any):
Diagram updated (path):
What remains unknown:
Next smallest test:
```

**Experiment manifest minimum:** experiment ID, timestamp/time zone, git commit, OS/CPU/RAM, Docker/Go/Python/Postgres/Redis versions, topology, data volumes, synthetic clients, workload, warmup, trials, scripts, raw outputs, known confounders and interpretation.

**Blog publishing gate:** real problem + context, options considered, diagram, concrete evidence, why the chosen fix worked (or why not), limitations, reproducibility instructions. No blog that is only an AI paraphrase of docs. Draft at each milestone; publish when accurate and safe.

## J. Deliverable traceability

| Artifact | Product | Cloud report | ML report | Supervisor portfolio |
|---|---|---|---|---|
| Messaging architecture / Mermaid diagrams | Yes | Yes | Context | Yes |
| FastAPI message APIs and tests | Yes | Yes | Tool interface | Yes |
| Go WS gateway + load tests | Yes | Primary | Context | Primary |
| Reproducible benchmarking logs and figures | Engineering | Primary | Methodology example | Primary |
| AI tool contracts and safety rules | Future | Not necessary | Primary | Yes |
| Labeled QA/esc. evaluation, ablations | Future | Not necessary | Primary | Primary |
| Engineering journal and technical blog | Feedback | Supporting | Supporting | Primary |

## K. First actionable engineering session

1. Inspect existing staging branch and activity/registration permissions; do **not** change the production schema yet.
2. Record exactly how activity users and the president are authorized (and the future organizer extension). Define `chat_rooms` and messages contract in one ADR.
3. Create one synthetic activity and two authorized plus one unauthorized test account.
4. Draft one diagram of send-message and reconnect flows and commit it.
5. Implement only the simplest persistent chat HTTP round-trip after the contracts are agreed.
6. Log the first failure encountered and the steps to reproduce it.

**Current state: proposal only.** No implementation, benchmarks or course report are marked completed.


## L. Living documents and agent entry points

- Agent entry: `AGENTS.md`. Canonical rules: `docs/engineering/CONSTITUTION.md`.
- Approved business/UX baseline: `docs/specs/Campusly_Activity_Messaging_Business_Spec_DRAFT_v0.4.md` (2026-11-21).
- Current milestones: `docs/engineering/MILESTONES.md`. Technical boundaries: `docs/engineering/ARCHITECTURE.md`.
- Cloud and ML report drafts: `docs/reports/CLOUD_REPORT_DRAFT.md` and `docs/reports/ML_REPORT_DRAFT.md`.
- Milestone/learning gates: `docs/engineering/DEFINITION_OF_DONE.md`, `docs/engineering/LEARNING_WORKFLOW.md`.
- Templates: `docs/templates/`. Do not keep independently conflicting copies of the constitution in provider-specific instruction files.
