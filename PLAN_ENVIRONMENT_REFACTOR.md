# Plan: Environment and Configuration Refactor

This document outlines the steps to standardize the environment configuration, fix Docker networking issues (specifically Redis), and improve security by removing hardcoded secrets.

## Phase 1: Standardization (The "Source of Truth")
Establish the `.env` file as the central definition for all configurable values.

### 1. Update `.env.example`
Ensure every variable used by the application is documented.
- **Redis Configuration:** Add `REDIS_URL`, `REDIS_REGISTRATION_STREAM`, `REDIS_PENDING_KEY_PREFIX`, and `REDIS_PENDING_KEY_TTL`.
- **Database Credentials:** Add `POSTGRES_USER`, `POSTGRES_PASSWORD`, and `POSTGRES_DB` to decouple them from the connection string.
- **App Environment:** Add an `ENVIRONMENT` flag (e.g., `development`, `production`).

### 2. Standardize Naming
Eliminate discrepancies between different database names used across files.
- **Consistent Name:** Use `cams_db` across all configuration files and Docker settings.

---

## Phase 2: Configuration Logic (`app/core/config.py`)
Refactor the Pydantic settings model to be more robust.

### 1. Align Defaults
- Update the default `DATABASE_URL` to a generic standard (e.g., using `postgres:postgres` as defaults for local development).
- Remove specific user names (like `chandra`) from the default strings.

### 2. Security Enhancements
- Remove hardcoded default for `SECRET_KEY` to ensure the application forces an override in production.
- Implement validation to ensure `ALLOWED_ORIGINS` is correctly parsed from a comma-separated string in all environments.

---

## Phase 3: Docker Orchestration (`docker-compose.yml`)
Fix networking and credential injection.

### 1. Fix Redis Networking
- **Hostname Resolution:** Change the `REDIS_URL` for the `backend` service to `redis://redis:6379`. Inside Docker, `localhost` refers to the container itself, while `redis` refers to the service name.
- **Service Dependencies:** Add `redis` to the `depends_on` list for the `backend` service.

### 2. Variable Substitution
- Replace hardcoded database credentials in `docker-compose.yml` with `${VARIABLE}` syntax.
- This allows Docker to inherit values from the `.env` file automatically.

---

## Phase 4: Execution & Verification

### 1. Implementation Steps
1.  **Update `.env.example`**: Document all required keys.
2.  **Refactor `app/core/config.py`**: Clean up defaults and types.
3.  **Refactor `docker-compose.yml`**: Implement variable substitution and fix Redis networking.

### 2. Verification
- **Docker Config:** Run `docker-compose config` to verify that environment variables are being injected correctly.
- **Startup Test:** Run `docker-compose up` and verify that the `backend` service can successfully connect to both `db` and `redis`.
- **Local Test:** Verify the app still runs natively (outside Docker) using a local `.env` file.
