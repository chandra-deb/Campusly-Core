# CAMS Documentation

**Campus Activity Management System** - Technical Documentation

## Overview

CAMS is a system to digitize university student activities, replacing paper-based processes with digital workflows for activity management, attendance tracking, and participation analytics.

---

## Documentation Structure

| Folder | Description |
|--------|-------------|
| [`architecture/`](./architecture/) | System design, database schema, API conventions |
| [`api/`](./api/) | Endpoint documentation (one file per domain) |
| [`features/`](./features/) | Feature explanations with user flows & business logic |
| [`decisions/`](./decisions/) | Architecture Decision Records (ADRs) |
| [`guides/`](./guides/) | How-to guides for developers |
| [`changelog/`](./changelog/) | Version history and release notes |

---

## Quick Links

### Architecture
- [System Overview](./architecture/overview.md)
- [Database Design](./architecture/database.md)
- [API Design Principles](./architecture/api-design.md)
- [Registration consistency, fairness and research review (16 November 2026)](./reviews/registration-consistency-and-research.md) — current source evidence, reproduced edge cases, proposed fixes and scaling experiments

### Features
- [Authentication](./features/authentication.md)
- [Authentication Email Flows](./features/authentication-email-flows.md)
- [Organizations](./features/organizations.md)
- [Activities](./features/activities.md)
- [Registration & Waitlist](./features/registration.md)
- [Attendance & QR System](./features/attendance.md)
- [Background Jobs](./features/background-jobs.md)
- [Campus Writing](./features/campus-writing.md)

### API
- [Authentication API](./api/auth.md)

### Guides
- [Project Setup](./guides/setup.md)
- [Development Workflow](./guides/development.md)

---

## Tech Stack

| Component | Technology |
|-----------|------------|
| Backend | FastAPI (Python 3.11+) |
| Database | PostgreSQL |
| ORM | SQLModel (async) |
| Migrations | Alembic |
| Auth | JWT + Redis-backed verification/reset codes |
| Background Jobs | APScheduler |
| Timezone | UTC |

---

## User Roles

| Role | Description |
|------|-------------|
| **Student** | Register for activities, attend, earn stamps |
| **President** | Manage organization activities, publish, configure attendance |
| **Admin** | Manage organizations, assign presidents, access analytics |
