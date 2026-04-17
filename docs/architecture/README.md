# Architecture Documentation

Technical architecture and system design references for CAMS.

## Core Architecture Docs

| File | Purpose |
|------|---------|
| [overview.md](./overview.md) | High-level system architecture and layering |
| [database.md](./database.md) | Data model, constraints, indexes, and enum references |
| [api-design.md](./api-design.md) | API conventions, patterns, and request/response design rules |
| [bootstrap-and-router-composition.md](./bootstrap-and-router-composition.md) | FastAPI lifespan bootstrap flow, middleware/handler wiring, and router composition |
| [attendance.md](./attendance.md) | Attendance architecture, validation flow, and state model |
| [attendance-token-security.md](./attendance-token-security.md) | Attendance token formats, validation pipeline, and security controls |
| [volunteer-system.md](./volunteer-system.md) | Volunteer assignment, shift lifecycle, rotating token verification, and audit model |
| [volunteer-totp-attendance.md](./volunteer-totp-attendance.md) | TOTP-style volunteer QR token protocol and attendance validation pipeline |
| [activity-registration.md](./activity-registration.md) | Hybrid registration architecture (Redis atomic + transactional DB) |
| [admin-analytics.md](./admin-analytics.md) | Admin dashboard KPI architecture and query strategy |
| [background-jobs.md](./background-jobs.md) | Background jobs, waitlist lifecycle, worker persistence, and async side effects |
| [team-registration.md](./team-registration.md) | Team registration architecture, lifecycle, and capacity/waitlist logic |
| [IMPLEMENTATION_REFERENCE_EN.md](./IMPLEMENTATION_REFERENCE_EN.md) | English implementation reference notes |
- [System Overview](./overview.md) - High-level system architecture
- [Database Design](./database.md) - ERD, table schemas, relationships
- [API Design Principles](./api-design.md) - API conventions and patterns
- [Attendance System](./attendance.md) - Attendance data model and flows
- [Stamp Rules Architecture](./stamp-rules.md) - Rule scope, evaluation semantics, deferred DB hardening
- [Story Wall Schema Migration](./story-wall-schema-migration.md) - Post/media schema evolution for multi-image moment posts
- [Media Storage](./media-storage.md) - Cloudflare R2 upload architecture and lifecycle

## Diagrams

| File | Purpose |
|------|---------|
| [diagrams/erd.md](./diagrams/erd.md) | Central ERD diagram index |
