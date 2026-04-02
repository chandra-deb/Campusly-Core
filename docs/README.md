# CAMS Documentation

**Campus Activity Management System** - Technical Documentation

Welcome to the CAMS documentation! To help you find exactly what you need as quickly as possible, please select the path that best matches your role below.

---

## 🧭 Start Here (Role-Based Navigation)

### 📊 For Technical Representatives & Product Managers
*Get a high-level understanding of the system, business logic, and database flow.*
- **[System Architecture Overview](./architecture/overview.md)** - How the backend operates at a high level.
- **[Database Design & ERD](./architecture/database.md)** - Core entities and relationships.
- **[Feature Deep Dives](./features/)** - Detailed explanations of business logic (e.g., [Attendance & Anti-Cheat](./features/attendance.md), [Authentication](./features/authentication.md)).

### 📱 For Frontend Developers
*Everything related to integrating client applications (mobile, web, etc.) with the CAMS backend.*
- **[API Reference](./api/README.md)** - Endpoints, expected payloads, and Swagger/OpenAPI details.
- **[Frontend Integration Guides](./guides/frontend/)** - Generic state management, datetime handling rules, and API integration guides.
- **[Authentication API](./api/auth.md)** - How to log in and handle JWTs.

### ⚙️ For Backend (FastAPI) Developers
*Guidelines, deployment, and structural rules for maintaining the Python backend.*
- **[API Design Principles](./architecture/api-design.md)** - Rules for creating endpoints and returning responses.
- **[Architecture Decision Records (ADR)](./decisions/)** - Why we chose certain patterns (e.g., async SQLModel, Background Jobs).
- **[Admin CLI & Tools](./guides/admin-cli/)** - Using the terminal tools for database reset and admin creation.
- **[Deployment Guides](./guides/deployment/)** - Instructions for DEV, Staging, and Production environments.

---

## 📁 Full Documentation Structure

If you're looking for something specific, browse the directory map:

| Folder | What's Inside |
|--------|-------------|
| [`architecture/`](./architecture/) | High-level system design, database schemas, and API conventions. |
| [`api/`](./api/) | Technical endpoint documentation grouped by domain. |
| [`features/`](./features/) | Explanations of business logic and user flows (e.g., QR attendance, waitlists). |
| [`designs/`](./designs/) | Technical Specifications & RFCs (deep-dives into complex, cross-stack features). |
| [`guides/`](./guides/) | How-to guides grouped by category (`frontend/`, `admin-cli/`, `deployment/`, `testing/`, `jwt/`). |
| [`decisions/`](./decisions/) | Architecture Decision Records (ADRs) explaining *why* technical choices were made. |
| [`roadmap/`](./roadmap/) | Feature backlogs, scope fixes, and future plans. |
| [`changelog/`](./changelog/) | Version history and release notes. |

---

## 🛠️ Core Tech Stack

| Component | Technology |
|-----------|------------|
| **Backend** | FastAPI (Python 3.11+) |
| **Database** | PostgreSQL + SQLModel (async) |
| **Auth** | JWT + Redis (for verification codes) |
| **Migrations** | Alembic |
| **Background Jobs**| Async APScheduler |

*Note: Some documents in the indexes may be marked as `[PLANNED]` if they are scheduled to be written in an upcoming phase.*
