# Cloud Computing Course Report — Living Draft

**Working title:** Design and Experimental Evaluation of an Activity-Aware Messaging Architecture Using FastAPI, PostgreSQL, Redis and a Go WebSocket Gateway. **Subject to change if experiments are narrower.**

**Status:** DRAFT / NOT SUBMITTED / ALL MEASUREMENTS PENDING  
**Deadline:** 2026-12-08 (PDF and printed copy, at least five body pages excluding cover, abstract and references per prior course instructions).  
**AI use:** Instructor reportedly withdrew the previous prohibition; user must study, verify, revise and follow remaining assignment requirements.  
**Source of figures:** `docs/engineering/ARCHITECTURE.md` and reproducible `docs/experiments/` records (to be created when experiments run).  
**Template:** Transfer to the university's official report template during final preparation.

## Abstract — PENDING

Complete only after implementation and evaluation. Include research problem, implemented configuration, controlled comparisons, actual findings and limitations. **Do not supply numbers before experiments.**

## 1. Background and Motivation — Initial draft (review and personalize)

Campus activity organizers need reliable communication around registration, attendance, announcements and student questions. General-purpose group chat makes activity data and communications difficult to coordinate. An activity-aware messaging system can integrate authorization, message history and future AI support with the existing Campusly activity management platform. The cloud-computing challenge is to support concurrent clients and recover from disconnections while separating durable state from ephemeral real-time delivery.

The study examines a conventional persistent messaging baseline and, if implemented by the deadline, an independently deployable Go real-time gateway. It focuses on measured latency, resource use, failure recovery and engineering complexity rather than assuming microservice separation is intrinsically faster.

## 2. Scope and Requirements — Proposed, to verify against code

- Organizers and registered/authorized participants communicate in activity-scoped rooms.
- PostgreSQL stores durable, ordered messages; REST APIs validate and persist them.
- Live updates are delivered over authorized WebSockets; disconnected clients recover via history API.
- Redis can fan out events between processes; optional Go gateway isolates connection management.
- Authentication, role validation and room membership are enforced across boundaries.
- AI agent design is excluded from the core Cloud benchmark; later AI is an event consumer.

## 3. Architecture and Implementation — PENDING actual code verification

Reference the Mermaid diagrams in `docs/engineering/ARCHITECTURE.md`, with explicit version and Git revision. Add storage schema, delivery and reconnect sequence, precise implementation and deployment diagram once verified.

**To write at M0:** actual Campusly modules, activity and membership models, deployment baseline.  
**To write at M1:** database schema, idempotent writes, access checks, cursor-based history.  
**To write at M2:** gateway/Redis design and alternatives; only include implemented configurations.

### Notification delivery pacing (IMPLEMENTED / TESTED; NOT MEASURED)

Existing staging behavior, maintained and extended on 2026-11-27: browser push
and notification email are both drained by a single in-process worker at a
configured interval (default 1 send/second), retrying provider `rate_limit`
responses with exponential backoff. Promotion and reminder emails now use the
email queue; SMS and authentication emails remain immediate. This is an
engineering safeguard, **not** a measured provider limit — no burst experiment
or throughput number has been run, so no performance claim is made here.

Evidence: [ADR-0026](../decisions/0026-rate-limited-notification-email.md),
[engineering log](../engineering-log/2026-11-27-notification-email-rate-limit.md),
`tests/test_notifications/test_email_rate_limit.py`, and
`tests/test_notifications/test_webpushr_push.py`. Claim status: implementation
and queue unit tests verified locally; real-provider rate-limit behavior is
PENDING.

### Core Android FCM push and multi-worker delivery dedupe (IMPLEMENTED / TESTED locally; real delivery PENDING)

Added 2026-12-18 as Core product maintenance (not a messaging research
milestone). FastAPI stores authenticated Android FCM device tokens
(`push_devices`) through `/api/notifications/devices` and
`/api/notifications/devices/unregister`; an FCM HTTP v1 sender with a
service-account secret file (disabled by default) runs alongside SMS, email and
Webpushr for waitlist promotion, activity reminders and published-activity
fan-out to active users with devices. Payloads are data-only generic messages
with event type and internal numeric activity ID; authentication verification
and password-reset codes remain email-only and are excluded. A
`notification_deliveries` ledger claims each event/recipient/channel once
before provider calls, and `scheduler_job_claims` prevents five Gunicorn
workers from executing the same due reminder job. This is an engineering
correctness safeguard, not a measured delivery/latency result.

Evidence: [ADR-0028](../decisions/0028-core-fcm-push-notifications.md),
[engineering log](../engineering-log/2026-12-18-fcm-push-notifications.md),
[blog 004](../blogs/004-core-fcm-push-notifications.md), and
`tests/test_notifications/test_fcm_service.py`,
`tests/test_notifications/test_fcm_notifications.py`,
`tests/test_notifications/test_push_devices.py`,
`tests/test_notifications/test_delivery_ledger.py`,
`tests/test_scheduler/test_job_claims.py`. Client evidence: cams-h5
`feat/core-push-notifications` (520 tests, type-check, H5 build and Webpushr
regression passed). Claim status: implemented and locally tested with mocked
HTTP/synthetic key/fake devices; real Firebase credentials, Android APK/device
verification and any delivery metrics remain PENDING / NOT MEASURED.

## 4. Methodology — PROPOSED; not run

See `docs/engineering/RESEARCH_PROTOCOL.md` for baseline conditions, workloads, metrics and failure injection. Add exact code revision, machine specifications, software versions, run commands, warmup, repetitions, variable controls, timing method and measurement uncertainty before running.

## 5. Experimental Results — PENDING / NOT MEASURED

| Condition | Trial count | API p95 (ms) | Fanout p95 (ms) | Delivery success | CPU/RAM | Notes |
|---|---:|---:|---:|---:|---|---|
| B0: FastAPI baseline | — | — | — | — | — | Not run |
| B1: Go gateway + Redis | — | — | — | — | — | Not run |

Add chart source files and raw-data path before interpreting results. Never put estimated numbers in this table as if observed.

## 6. Analysis and Discussion — PENDING

Analyze changes relative to baseline, tradeoffs, failure behavior, scalability limits, permissions and deployment burden. Explicitly distinguish correlation from causality and state variability across runs.

## 7. Limitations — PENDING

Address hardware/network scope, synthetic workloads, short run lengths, measurement bias, small sample sizes, missing production tests and any unimplemented comparison.

## 8. Conclusion — PENDING

Summarize only what the implemented system and data support.

## References — TO COLLECT

Gather official documentation and academic sources used. For each technical claim, record title, author/organization, URL or DOI, access/publication date and citation location. Verify references before submission.

## Student review / comprehension gate

- [ ] I can explain why persistent messaging needs durable state, an outbox and reconnection protocol.
- [ ] I can interpret every diagram and metric included in the final report.
- [ ] I have inspected implementation, run scripts and raw data for all reported results.
- [ ] I have revised the text and checked the official template, PDF and printed copy.
- [ ] No `PENDING` unverified result is presented as a finding.
