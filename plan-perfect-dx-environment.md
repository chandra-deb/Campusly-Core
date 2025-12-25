# Plan: The Perfect Developer Experience (DX) Environment

## Objective
To create a frictionless, robust, and production-aligned development environment for CAMS. The goal is to ensure that "it works on my machine" means "it works in production" by adhering to 12-Factor App principles and eliminating configuration drift.

---

## Phase 1: The Layered Docker Architecture
**Goal:** Separate "Universal Truths" (Service definitions) from "Contextual Configurations" (Local vs. Prod).

### 1. The Base: `docker-compose.yml`
This file will define the infrastructure that is common to **ALL** environments.
*   **Services:** `web`, `db`, `redis`.
*   **Images:** Specific versions (e.g., `postgres:15-alpine`, `redis:alpine`).
*   **Networks:** A dedicated `cams_network`.
*   **Named Volumes:** For persistent data (`postgres_data`, `redis_data`).
*   **Healthchecks:** (See Phase 3).
*   **Why:** This ensures the architectural topology is identical everywhere.

### 2. The Local Context: `docker-compose.override.yml`
This file will be automatically picked up by `docker-compose` locally.
*   **Build Context:** `build: .` (Build from source).
*   **Bind Mounts:** `volumes: .:/app` (Hot-reloading).
*   **Ports:** `8000:8000`, `5432:5432` (Expose to host for debugging/tools).
*   **Environment:** `ENVIRONMENT=local`.
*   **Why:** Developers need fast feedback loops (hot reload) and direct access, which are security risks in production.

### 3. (Future) The Production Context: `docker-compose.prod.yml`
*   **Restart Policy:** `restart: always`.
*   **No Bind Mounts:** Code is baked into the image.
*   **Why:** Stability and immutability.

---

## Phase 2: Configuration & "Source of Truth"
**Goal:** Eliminate "Configuration Drift" (e.g., changing DB password but forgetting to update the connection string).

### 1. Atomic Environment Variables (`.env`)
We will stop defining composite URLs in the `.env` file.
*   **Old Way:** `DATABASE_URL=postgres://user:pass@db...` (Prone to error).
*   **New Way:**
    ```ini
    POSTGRES_USER=cams_user
    POSTGRES_PASSWORD=secret
    POSTGRES_DB=cams_db
    POSTGRES_HOST=db
    ```
*   **Interpolation:** `docker-compose.yml` will construct the URL dynamically:
    `DATABASE_URL=postgresql+asyncpg://${POSTGRES_USER}:${POSTGRES_PASSWORD}@${POSTGRES_HOST}/${POSTGRES_DB}`.
*   **Why:** You change a credential in ONE place, and it propagates everywhere.

### 2. Intelligent Application Config (`app/core/config.py`)
Refactor `Settings` to be environment-aware using Pydantic.
*   **New Field:** `ENVIRONMENT: Literal["local", "staging", "production"]`.
*   **Validation Logic:**
    *   If `ENVIRONMENT == "production"`:
        *   Assert `DEBUG` is `False`.
        *   Assert `SECRET_KEY` is NOT the default value.
        *   Assert `ALLOWED_ORIGINS` is restricted.
*   **Why:** Fail fast at startup if the configuration is insecure, rather than finding out after a hack.

---

## Phase 3: Reliability & Startup Safety
**Goal:** Eliminate `ConnectionRefusedError` when the app starts faster than the database.

### 1. Database Healthcheck
*   **Command:** `pg_isready -U ${POSTGRES_USER} -d ${POSTGRES_DB}`
*   **Configuration:** Interval: 5s, Retries: 5.

### 2. Service Dependency
*   **Web Service:**
    ```yaml
    depends_on:
      db:
        condition: service_healthy
      redis:
        condition: service_started
    ```
*   **Why:** The web container will simply wait until Postgres is actually ready to accept TCP connections, solving the "race condition" crash loop.

---

## Phase 4: Standardization & Cleanup
**Goal:** Remove ambiguity and technical debt.

### 1. Naming Conventions
*   **Database Name:** Unify on `cams_db` (singular, project acronym).
*   **Hostnames:** Explicitly use `db` and `redis` as service names.

### 2. `.env.example` Update
*   Reflect the new "Atomic Variable" structure.
*   Add clear comments on which variables are mandatory for production.

---

## Execution Checklist
1.  [ ] **Backup**: Ensure current `env` is saved.
2.  [ ] **Refactor `docker-compose.yml`**: Strip it to base definitions + healthchecks.
3.  [ ] **Create `docker-compose.override.yml`**: Add dev-specifics.
4.  [ ] **Update `.env.example`**: Atomic variables.
5.  [ ] **Refactor `app/core/config.py`**: Add `ENVIRONMENT` and validators.
6.  [ ] **Verify**:
    *   Run `docker-compose config` (Check interpolation).
    *   Run `docker-compose up --build` (Check healthchecks & startup).
    *   Check `http://localhost:8000/docs`.
