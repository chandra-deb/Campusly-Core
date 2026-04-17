# 08. Slide Bridge for Team

Page estimate: 2 pages

Section owner: TBD  
Target pages: 2  
Status: Draft  
Last updated: 2026-04-03  
Dependencies: 01-executive-summary.md, 02-problem-context-and-goals.md, 03-system-scope-roles-and-workflows.md, 04-architecture-and-core-design.md, 05-data-model-and-api-contract.md, 06-security-consistency-and-reliability.md, 07-results-risks-and-roadmap.md

## Purpose

Map report sections directly to presentation slides so teammates can prepare speaking parts in parallel without re-deriving structure.

## Slide Mapping Table

| Slide Title | Source Section File | Key Talking Points | Suggested Speaker | Visual Suggestion |
|---|---|---|---|---|
| Campus Problem and Why CAMS | 02-problem-context-and-goals.md | manual process pain, stakeholder impact, evaluation goals | Team lead | Problem-solution funnel diagram |
| CAMS in One Minute | 01-executive-summary.md | system purpose, implemented core scope, readiness statement | Team lead | 3-column summary card |
| Roles and Permission Boundaries | 03-system-scope-roles-and-workflows.md | Student/President/Admin matrix, scoped presidency | Backend member A | Role matrix table |
| End-to-End Workflow Story | 03-system-scope-roles-and-workflows.md | create activity -> register -> attend -> analytics | Backend member A | Swimlane flowchart |
| Architecture Layers and Modules | 04-architecture-and-core-design.md | API/service/data/infra layers, module organization | Backend member B | Layered architecture diagram |
| Registration Engine Design | 04-architecture-and-core-design.md | Redis atomic path + DB transactional path + worker | Backend member B | Sequence diagram |
| Data Model and Integrity Controls | 05-data-model-and-api-contract.md | key entities, constraints, indexes, enum strategy | Data model member | ERD + constraint callouts |
| API Contract Strategy | 05-data-model-and-api-contract.md | route conventions, error semantics, OpenAPI role | API member | Endpoint map table |
| Security and Anti-Cheat Controls | 06-security-consistency-and-reliability.md | RBAC controls, attendance validation, volunteer tokens | Security member | Threat-to-control matrix |
| Reliability and Consistency Model | 06-security-consistency-and-reliability.md | pending overlay, scheduler, known hardening backlog | Security member | Consistency timeline diagram |
| Results and Remaining Risks | 07-results-risks-and-roadmap.md | delivered outcomes, highest risks, evidence gaps | PM/release member | Risk heatmap |
| Roadmap to April 8 and Beyond | 07-results-risks-and-roadmap.md | submission milestones, next engineering priorities | PM/release member | Milestone roadmap bar |

## Speaker Handoff Notes

- Keep each speaker focused on one evidence domain: workflow, architecture, security, or delivery.
- Every major claim should reference one canonical doc and one section from this report package.
- Highlight open gaps explicitly to demonstrate engineering honesty and risk control maturity.

## Visual Asset Checklist

- Architecture layer diagram from 04.
- ERD simplified from 05.
- Risk matrix and reliability timeline from 06 and 07.
- Role scope matrix from 03.

## Gap Notes

- Gap: No finalized slide deck template is stored in canonical docs. Team should agree on one visual style before assembly day.
- Gap: If judges require live metrics charts, additional artifact generation is needed because current package is documentation-first.
