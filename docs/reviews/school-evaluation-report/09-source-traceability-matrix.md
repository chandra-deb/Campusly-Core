# 09. Source Traceability Matrix

Page estimate: 2 pages

Section owner: TBD  
Target pages: 2  
Status: Draft  
Last updated: 2026-04-03  
Dependencies: ../../architecture/README.md, ../../api/README.md, ../../decisions/README.md, ../../features/README.md, ../../changelog/CHANGELOG.md

## Purpose

Provide a claim-to-source mapping so evaluators can verify that report statements are grounded in canonical project documentation.

## Matrix

| Claim ID | Report Section | Claim Summary | Primary Source(s) | Evidence Type | Confidence | Gap Notes |
|---|---|---|---|---|---|---|
| C-01 | 01 | CAMS is FastAPI + SQLModel async layered architecture | ../../architecture/overview.md | Architecture specification | High | None |
| C-02 | 01, 03, 06 | RBAC uses dual-model global/scoped design | ../../architecture/rbac-and-identity.md; ../../decisions/0009-dual-model-rbac-architecture.md | ADR + architecture | High | None |
| C-03 | 04, 06 | Registration is hybrid (Redis atomic + DB transactional) | ../../architecture/activity-registration.md; ../../decisions/0011-hybrid-activity-registration-architecture.md | ADR + architecture | High | None |
| C-04 | 04, 06 | Pending-state overlay is used for student activity detail | ../../decisions/0019-redis-first-read-model-and-pending-state-overlay-for-student-activity-detail.md | ADR | High | None |
| C-05 | 05 | Data model includes 18 tables across core domains | ../../architecture/database.md | Database architecture doc | High | None |
| C-06 | 06 | Attendance token path uses short DB token primary with JWT fallback | ../../architecture/attendance-token-security.md; ../../decisions/0017-attendance-token-strategy-short-db-token-primary-with-jwt-fallback.md | Architecture + ADR | High | None |
| C-07 | 06 | Volunteer verification uses shift-scoped rotating token model | ../../architecture/volunteer-totp-attendance.md; ../../decisions/0018-volunteer-totp-verification-and-shift-key-lifecycle.md | Architecture + ADR | High | None |
| C-08 | 04, 06 | Scheduler uses AsyncIOScheduler and startup rehydration pattern | ../../architecture/background-jobs.md; ../../decisions/0006-async-scheduler-for-database-ops.md | Architecture + ADR | High | None |
| C-09 | 07 | Reliability hardening backlog is defined and not fully closed | ../../decisions/0012-registration-consistency-hardening-roadmap.md | ADR (`Proposed`) | High | Closure status remains open |
| C-10 | 05 | API is documented via OpenAPI and domain API docs | ../../api/openapi.yaml; ../../api/README.md | Contract artifact + docs | High | None |
| C-11 | 07 | Stamps/certificates are still planned | ../../features/stamps-certificates.md | Feature status doc | High | Functional evidence pending |
| C-12 | 01, 07 | Changelog records major throughput and architecture changes | ../../changelog/CHANGELOG.md | Change log | Medium | Performance figures are documented claims; benchmark appendix not centralized |
| C-13 | 03 | Team workflows are track-scoped with dedicated endpoints | ../../api/team-registration.md; ../../architecture/team-registration.md; ../../decisions/0013-team-registration-architecture-and-capacity-semantics.md | API + architecture + ADR | High | None |
| C-14 | 07 | Priority finalization has MVP guardrails for multi-track combinations | ../../features/priority-registration-finalization.md; ../../decisions/0020-priority-finalization-ranking-policy-at-registration-close.md | Feature + ADR | High | Guardrail compliance must be enforced operationally |
| C-15 | 00 | Previous consolidated review file is referenced but missing | ../../reviews/README.md | Docs index check | Medium | Reference cleanup recommended |

## Usage Guidance for Reviewers

- Validate claims starting from `C-01` to `C-10` for core technical confidence.
- Treat `C-09`, `C-11`, and `C-15` as transparent readiness gaps, not contradictions.
- If deeper evidence is required, pivot from these sources to corresponding service/model files.
