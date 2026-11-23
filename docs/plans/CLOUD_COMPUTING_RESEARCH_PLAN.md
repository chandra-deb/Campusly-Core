# Campusly Cloud Computing — Engineering and Research Plan

**Document type:** Living report and experimental infrastructure plan  
**Status:** Consolidated planning baseline; code and benchmark status must be re-audited after recent reverts.  
**Product link:** `CAMPUSLY_MESSAGING_PLAN.md`
**Atomic research tasks:** `docs/engineering/TASKS.md`, C00–C31; all require L50 acceptance and explicit research authorization.  
**Purpose:** **After** the Campusly messaging feature is fully implemented and manually approved in the owner’s local development environment, conduct reproducible cloud infrastructure experiments and prepare the evidence-backed Cloud Computing report. Until that approval, agents work on product code, correctness tests and engineering logs—not on benchmarking, Kubernetes setup, Docker cloud spending or report assembly. Work follows verified dependencies, not internal calendar windows.

## 0. Mandatory phase boundary — local product first

1. Complete FastAPI messaging, Go gateway integration, authorization, public/private replies, PWA, notices and all relevant end-to-end features in the **existing local Campusly development environment**, without extra external infrastructure.
2. Run automated functional/privacy/integration tests throughout development, preserve small commits, architectural decisions and debugging/failure logs. **Do not** start the formal B0/B1 comparison, scale-out benchmarks, cloud-credit usage, Kubernetes deployment experiments, or report-generation campaign during this phase.
3. The owner manually tests the entire local experience and either requests fixes or **explicitly authorizes** the cloud research phase. No remote testers, public pilot, staging or production deployment are assumed.
4. **Only after authorization:** audit current code and historical evidence, decide whether FastAPI, PostgreSQL, Redis, outbox dispatch, routing or the Go gateway need scale-out changes, run controlled experiments, and assemble the Cloud report. No system component is exempt from review merely because the Go gateway is independently deployable.
5. Actual submission still requires verifying academic instructions and student review. The next separate AI/ML project phase is not triggered by infrastructure completion automatically.

**Test-execution policy inherited from the messaging plan:** During both implementation and later infrastructure changes, run only tests covering the change and directly related regression surfaces. Use focused component, security and cross-service tests as appropriate; never run the full repository suite by default. A full-suite run requires explicit owner approval. Record what was actually tested and what remains untested. Research benchmarks are separate, explicitly authorized experiments, not a reason to run unrelated application tests.

## 1. One product, one coherent cloud study

**Proposed working title:** *Design, Horizontal Scaling, and Experimental Evaluation of Campusly Real-Time Messaging Using FastAPI, PostgreSQL, Redis, Go, and Container Orchestration*.

**Existing research question (retain):** With comparable workloads and held-constant dependencies, how does moving WebSocket handling from FastAPI (B0) into a dedicated Go gateway (B1) change tail latency, resource use and recovery characteristics?

**New research questions:**

- **RQ2 — Scale-out:** How do one, two, and four Go gateway replicas affect sustainable concurrent subscriptions, per-client delivery, latency, delivery correctness and resource efficiency?
- **RQ3 — Orchestration:** At comparable resource budgets, does Kubernetes-based deployment change recovery, rollout behavior, management overhead or measured performance compared with a simpler container deployment?
- **RQ4 — Elasticity (conditional):** Under bursty demand, what trade-offs arise between fixed replica counts and autoscaling? If this is not feasible or robust, report it as `NOT MEASURED` rather than a success.

Do not assume more replicas or Kubernetes will improve throughput or reduce cost. PostgreSQL, FastAPI writes, Redis, transactional outbox/dispatcher, load balancing and the load generator may become limiting components. The independent Go gateway makes scale-out easier to isolate, **not automatically correct or sufficient**. If research requires architecture changes to other services, make and verify them after the local product acceptance gate. A negative outcome is legitimate research evidence.

## 2. Evidence history and baseline integrity

The supplied historical documents record the following *prior* work: durable messaging and transactional outbox in M1; both Redis-backed B0 FastAPI and B1 Go WebSocket delivery in M2; a frozen 216-trial B0/B1 matrix, five fault scenarios and reproducibility audits in M3; and a draft/print bundle prepared in M4. The ledger describes 8,424 durable writes and 1,400,000 observed expected/received fanout receipts. **These are historical reported artifacts, not proof that today's repository state still contains all of them.**

At the **start of product development**, inspect branch/revert history and current implementation interfaces only as required to restore a working local baseline. At the **start of the separately approved research phase**, audit available code, raw experiment files, figures, drafts and tests, then recompute or reproduce results as needed. Never silently restore reverted M4 report files; rebuild the report from evidence that still resolves to auditable commits, run configurations and raw data. If evidence is absent, mark the claim `PENDING`.

Retain the original B0/B1 study as a distinct, reproducible baseline rather than overwriting its methods/results with a new scaling experiment.

## 3. Architecture and experiment configurations

**Durable path:** client → FastAPI REST (business auth and writes) → PostgreSQL (message + transactional outbox) → dispatcher → Redis (ephemeral fanout) → authorized FastAPI or Go WebSocket subscriber. Offline clients recover from PostgreSQL through cursor-based history. Live Redis Pub/Sub is not durable delivery. Keep AI off this critical path.

| Label | Experimental configuration | Question answered |
| --- | --- | --- |
| B0 | FastAPI HTTP + FastAPI WebSockets, Redis fanout, PostgreSQL | Existing integrated real-time baseline |
| B1 | Same HTTP/persistence + **one** Go WebSocket gateway, Redis fanout | Existing separated gateway baseline |
| B2-2 | Same B1 write path + load balancer + **two** Go gateway replicas | Horizontal gateway scale-out |
| B2-4 | Same B1 write path + load balancer + **four** Go gateway replicas | Additional scale-out, limits and overhead |
| K1/K2/K4 | Equivalent one/two/four gateway workloads deployed with Kubernetes primitives | Orchestrator / replica management comparison |
| KHPA | Kubernetes gateway with supported autoscaler and recorded target metric | Optional elasticity study, separate from static-replica comparisons |

For B2, every replica must receive and deliver events correctly to **its own subscribed clients**. A message persisted once must not be rebroadcast twice to the same recipient solely because several replicas exist. Test rooms spanning multiple replicas, load-balancer reconnect behavior, and authorization of websocket tickets to the correct room.

A multi-container or multi-node *logical* setup on a single host is **not proof of independent physical node failure tolerance**. Label the failure boundary and test on multiple independent hosts only if suitable infrastructure is available, properly isolated and permitted.

## 4. Fair experimental design

### Workloads

Start with the earlier controlled factors for continuity: 50/200/500 concurrent WebSocket clients, 1/5/20 messages per second per active room, one or multiple activity rooms, and 128 B / 1 KiB message bodies. Scale higher only after proving the generator, database and Redis are not prematurely saturating. Add representative public traffic and a separate private-audience stress case after the privacy feature is implemented.

Use repeated trials (at least three where practical), stable warmup and measured intervals of sufficient length to characterize load rather than relying only on very short bursts. Preserve failures and discarded runs with reasons, and isolate the load generator from the server when possible. Use the same workload generator and logical identities across comparable configurations.

### Two budget-normalization comparisons

1. **Equal total budget:** Hold total CPU and memory approximately equal while splitting resources among 1/2/4 replicas. This tests efficiency and architectural overhead.
2. **Equal per-replica budget:** Keep each replica's resources equal, clearly acknowledging that the *total* resources increase with replica count. This tests the benefit of adding capacity, not free efficiency.

Control or record FastAPI worker count, PostgreSQL and Redis configuration, load balancer, network, TLS, container resource limits, subscription strategy, payloads, seed, versions, logging overhead and background workloads. For Kubernetes versus Compose, distinguish orchestration overhead from host-count and networking differences.

### Measurements

- HTTP message-write throughput and p50/p95/p99 acknowledgement latency; transactional persistence success, error and retry rate.
- WebSocket fanout p50/p95/p99 delivery latency; subscribed clients, valid unique receipts, missing/duplicate/wrong-room receipts.
- Sustained connection capacity and message throughput before an explicit latency/error SLO is breached; reconnect and missed-history recovery correctness.
- Per-process and system CPU, RSS/memory, network throughput and per-client resource cost, with explicit inclusion/exclusion boundaries.
- Deployment/scale-up/rolling-update time, failed/terminated replica recovery, readiness behavior, and optional autoscaler reaction under demand spikes.
- **Privacy correctness** under fanout and scale-out: public listeners and unrelated students get zero private content/metadata; role revocation changes future access.
- Configuration complexity and measured cloud compute consumption. Do not equate consumed credit balance with general cloud infrastructure cost.

### Controlled faults

Stop or crash one gateway process/pod, interrupt Redis, disconnect clients, duplicate POST requests, stall a subscriber, and terminate a load-balancer instance when isolated tests allow. Check message preservation and recovery paths; record evidence of partial delivery or outage, not just eventual success. Pod restarts are not the same as physical node outage.

Every measured claim must be traceable to immutable raw rows, commit hash, input manifest, experiment script, environment and regenerated figure. Correctness/security failures block local acceptance or invalidate research claims irrespective of favorable throughput measurements.

## 5. Kubernetes experiment, not a premature production migration

Build on working container images and Compose deployments. Only then deploy a small experimental Kubernetes environment (e.g., k3d/kind/K3s where supported and suitable) with a WebSocket-aware entry path, gateway Deployment, Service, resource requests/limits, readiness/liveness probes and repeatable manifests. Prefer keeping durable databases isolated during first orchestrator experiments rather than introducing an unrelated database migration variable.

Consider fixed-replica workloads before HPA. If autoscaling is added, document Metrics Server / custom-metrics dependencies and measure whether CPU is a meaningful proxy for socket-heavy demand. An HPA that operates correctly is not, by itself, evidence of improved application performance.

**Stop/go criterion:** Kubernetes has no automatic right to production. Evaluate complexity, operating cost, rollback, failure recovery, maintenance capacity and realistic Campusly traffic before recommending a production migration.

## 6. Docker credit usage, security and reproducibility

The owner reports approximately **$250 in Docker credit**. **Do not redeem, provision resources against, or spend it during local messaging development.** Treat it as a potential research resource **only after owner authorization and inspecting the account's actual product entitlement, billing meter, expiry and support for required tools**. Docker Agentic Platform credits may apply to Docker-managed cloud sandboxes, not automatically to a VPS, managed Kubernetes nodes or external model APIs.

- First test the actual Docker sandbox environment for permitted Docker Engine/Compose execution, ports, kernel/nested-virtualization restrictions and resource ceilings. Do not assume a full Kubernetes cluster is supported.
- Prefer synthetic test users, disposable databases, no production Campusly credentials and strict account/budget monitoring. Capture usage per experiment; shut down unused compute. No unapproved external deployment or charge.
- If the credit environment cannot run suitable nested Kubernetes tests, use an alternative approved environment and clearly state the limitations. Avoid mixing environments into a supposedly controlled head-to-head comparison.

Useful current documentation: https://docs.docker.com/ai/sandboxes/cloud/ and https://docs.docker.com/subscription-billing/plans/docker-agentic-platform/ ; Kubernetes autoscaling: https://kubernetes.io/docs/concepts/workloads/autoscaling/horizontal-pod-autoscale/ .

## 7. Living Cloud report structure

When the owner authorizes the research/report phase, use `docs/reports/CLOUD_REPORT_DRAFT.md` as the Markdown source unless repository inspection shows a newer authoritative location. **Do not assemble or extend the Cloud report during the local feature-development phase.** Keep underlying ADRs, implementation decisions and failure logs then so that the later report has accurate input evidence. Agent-generated report material is draft material; the official course template is applied only after its rules have been verified.

1. **Abstract** — based on actually observed results, updated last.
2. **Motivation / product requirements** — Campusly organization/activity discussions, private inquiries, need for resilient fanout and scale.
3. **Background and alternatives** — WebSockets, REST write path, outbox, Redis Pub/Sub limitations, gateway separation, horizontal scaling, orchestration.
4. **Business and nonfunctional requirements** — permissions and privacy, delivery model, availability and performance goals, operational constraints.
5. **System architecture and implementation** — FastAPI, PostgreSQL, Redis, Go gateway, load balancer, container images, Kubernetes test deployment and AI-ready boundary (only an integration boundary).
6. **Research questions and methods** — original B0/B1 work, new B2 and K experiments, controls, budget normalization, metrics, hypotheses and experiment manifest.
7. **Results** — factual tables/figures and raw-data links, each clearly tagged `OBSERVED` or `PENDING`.
8. **Analysis** — trade-offs and bottlenecks; distinguish gateway effects, scale-out effects and orchestration effects.
9. **Faults, privacy and limitations** — restart, Redis outage, reconnect, stale permissions, short trials, shared-host and cloud-sandbox constraints.
10. **Operational implications and conclusions** — locally verified product behavior, recommendations *conditional on measured evidence* and future work.
11. **References and reproducibility appendix** — citations checked against actual sources; commit IDs, scripts, settings, failure logs, figures and raw data paths.

No artificial 25-/50-/100-page requirement is imposed on this living document. Resolve conflicting historical page-count claims against the **actual official assignment and template** before creating a submission copy. Do not write a result simply because a section requires content; mark unfinished experiments `NOT MEASURED`.

## 8. Execution gates and corresponding outputs

Follow `docs/engineering/TASKS.md` for the small dependency-ordered research tasks. The owner approval after local product testing is mandatory; no automatic start of C00.

| Gate | Deliverable | Minimum evidence |
| --- | --- | --- |
| Local product development (messaging plan) | Fully integrated public/private activity discussion and PWA in existing local environment | Functional, privacy, authorization, reconnect and negative tests; logs and source revisions |
| **Owner manual approval — mandatory stop/go** | Owner validates the feature locally and explicitly authorizes research | Explicit approval; defects fixed or transparently scoped |
| Research baseline audit | Review current code and historical B0/B1 evidence after approval | Repository/revert audit; reusable raw results and manifest confirmed or marked pending |
| System-wide scale-out review | Inspect Go gateway **and** FastAPI, PostgreSQL, Redis, dispatcher, routing and shared configuration | Bottleneck and isolation analysis; architecture changes justified/tested before measurement |
| Gateway scale-out | B2-2 and B2-4 deployments and measurements | Multi-replica correctness, fair budgets, load/fault raw outputs |
| Orchestration | Kubernetes fixed-replica experiment | Reproducible manifests, pod failure/recovery, resource measurements, limitations |
| Elasticity (conditional) | HPA/static comparison if meaningful and feasible | Observed autoscaling metrics and costs, or `NOT MEASURED` |
| Report preparation | Coherent Cloud manuscript, figures and reproducibility packet | Evidence-linked sections, verified claims, source/template compliance and pending owner review |

**During local product development:** agents create code, automated tests, diagrams/ADRs and debugging/decision records. **After the owner explicitly approves research:** agents freeze experiment configurations, run measurements, create figures, draft and validate Cloud report sections and supporting blogs. No stage authorizes deployment to external testers or production, spending the Docker credit, or submission without separate approval. Comprehensive owner study/teach-back remains pending until the prepared engineering/report package is reviewed.

## 9. Explicitly out of scope

- Implementing AI workers, model/tool choice, chat response policy, training/evaluation data, ML experiments or ML-course final report. Preserve only stable, least-privilege bot identity, authenticated API posting and event integration seams.
- Replacing Campusly's current production infrastructure with Kubernetes just to showcase a technology.
- General organization-group product, unrestricted DMs, unrelated product features, multi-region claims or undemonstrated highly available storage.
- Page-count inflation, invented benchmarks, silent restoration of reverted M4 artifacts or unlabeled cross-environment comparisons.

## 10. Final acceptance question

The plan has **two distinct acceptance events**. First, the owner manually accepts a complete, secure messaging feature in their existing local development environment; no external testing or deployment occurs. Second, after a separately authorized research phase, the owner receives an auditable B0/B1 and multi-replica study, a candid orchestration experiment, and a Cloud report traceable to real measurements. The ML research phase begins only when the owner deliberately reopens AI-feature brainstorming; it is not tied to any external pilot.
