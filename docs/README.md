# CAMS Documentation

Central documentation hub for the Campus Activity Management System (CAMS).

## Start Here

### Product and Architecture
- [System Architecture Overview](./architecture/overview.md)
- [Database Design](./architecture/database.md)
- [Volunteer TOTP Attendance Architecture](./architecture/volunteer-totp-attendance.md)
- [Team Registration Architecture](./architecture/team-registration.md)
- [Architecture Decision Records](./decisions/README.md)
- [CAMS Technical Consolidation Report (2026-04-03)](./reviews/CAMS_TECHNICAL_REPORT_2026-04-03.md)
- [CAMS Storybook (UX-first)](./book/src/SUMMARY.md)
- [Technical Representative Reading Guide](./guides/technical-representative-reading-guide.md)

### API Consumers (Web and Mobile)
- [API Documentation Index](./api/README.md)
- [OpenAPI Specification](./api/openapi.yaml)
- [Frontend Integration Guides](./guides/frontend/README.md)

### Backend Contributors
- [API Design Principles](./architecture/api-design.md)
- [Stamp Rules Architecture](./architecture/stamp-rules.md)
- [Story Wall Schema Migration](./architecture/story-wall-schema-migration.md)
- [Post Comments API Contract](./api/post-comments.md)
- [Post Comments Feature Doc](./features/post-comments.md)
- [Post Comments Design Doc](./designs/post-comments-v1.md)
- [Feature Documentation](./features/README.md)
- [Developer Guides](./guides/README.md)

## Documentation Map

| Folder | Purpose | Start Here |
|--------|---------|------------|
| [api](./api/) | API contracts, endpoint references, and integration notes | [api/README.md](./api/README.md) |
| [architecture](./architecture/) | System architecture, data modeling, and technical design patterns | [architecture/README.md](./architecture/README.md) |
| [book](./book/) | User-journey-first mdBook narrative with deep links to canonical docs | [book/src/SUMMARY.md](./book/src/SUMMARY.md) |
| [changelog](./changelog/) | Version history and release notes | [changelog/README.md](./changelog/README.md) |
| [decisions](./decisions/) | ADRs that record key architecture decisions and trade-offs | [decisions/README.md](./decisions/README.md) |
| [designs](./designs/) | Deep-dive design documents and RFC-style specs | [designs/README.md](./designs/README.md) |
| [features](./features/) | Feature-level behavior, business rules, and implementation notes | [features/README.md](./features/README.md) |
| [guides](./guides/) | Setup, development, deployment, testing, frontend, and JWT guides | [guides/README.md](./guides/README.md) |
| [optimization](./optimization/) | Performance and scalability ideas, experiments, and plans | [optimization/README.md](./optimization/README.md) |
| [reviews](./reviews/) | Technical reviews and audit-style reports | [reviews/README.md](./reviews/README.md) |
| [roadmap](./roadmap/) | MVP scope, future roadmap, and planning artifacts | [roadmap/README.md](./roadmap/README.md) |

## Documentation Conventions

- Source of truth for current API behavior: OpenAPI and domain API docs in [api](./api/).
- Design rationale: ADRs in [decisions](./decisions/) and design specs in [designs](./designs/).
- Historical proposals and migration notes are kept, but they should not override canonical docs.
