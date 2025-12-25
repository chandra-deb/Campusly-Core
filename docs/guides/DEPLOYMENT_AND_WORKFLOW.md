# CAMS Deployment & Workflow Guide

**Target Audience:** Developers, DevOps Engineers
**Scope:** Local Development, Staging, Production, and Docker Strategy.

---

## 1. The Core Philosophy: "Build Once, Config Everywhere"

We use **Docker** to ensure consistency. The golden rule is that the *environment* changes, but the *code image* should remain as consistent as possible.

- **Local:** Optimized for speed (hot-reloading, debuggers).
- **Production:** Optimized for stability (immutability, restart policies, log rotation).

---

## 2. File Structure Explained

We use the **Docker Compose Override Pattern**. This allows us to share a base configuration while customizing it for specific environments.

| File | Purpose | usage |
|------|---------|-------|
| `docker-compose.yml` | **The Base.** Contains services, networks, and volumes common to ALL environments. | Always used. |
| `docker-compose.override.yml` | **Local Dev.** Mounts code as volumes (hot-reload), exposes ports, sets `DEV` mode. | Used automatically by `docker-compose up` if present. |
| `docker-compose.prod.yml` | **Production.** Enforces restart policies, log rotation, removes hot-reload, uses production servers (Gunicorn). | Explicitly invoked via `-f` flags. |
| `.env` | **Secrets.** Stores database credentials and keys. **NEVER COMMIT THIS FILE.** | Read by Docker Compose. |
| `.env.example` | **Template.** Example secrets. Commit this. | Used to create `.env`. |

---

## 3. Workflow: For Developers

### Setting Up Local Environment
1.  **Clone the repo.**
2.  **Create Secrets:** `cp .env.example .env` and edit values.
3.  **Start the App:**
    ```bash
    docker-compose up --build
    ```
    *   **Web API:** http://localhost:8000
    *   **Docs:** http://localhost:8000/docs
    *   **Worker:** Runs in background (logs visible in terminal).

### Making Changes
*   **Code:** Edit files in `app/`. The container mounts your folder, so changes appear instantly (Hot Reloading).
*   **Dependencies:** If you add a package to `pyproject.toml`, you **must** rebuild:
    ```bash
    docker-compose up --build
    ```
*   **Database:**
    *   **New Migration:** `docker-compose exec backend alembic revision --autogenerate -m "message"`
    *   **Apply Migration:** `docker-compose exec backend alembic upgrade head`

---

## 4. Workflow: For DevOps (Deployment)

### A. The "Safe" vs. The "House"
*   **Containers (The House):** Disposable. We destroy and recreate them on every deploy.
*   **Volumes (The Safe):** Persistent. Database data lives in the `postgres_data` volume on the host machine. **It survives container destruction.**

### B. Deploying to Staging/Production

**Step 1: Update Code**
Pull the latest code or artifacts to the server.
```bash
git pull origin main
```

**Step 2: Configuration Check**
Ensure `.env` on the server has the correct production values (strong passwords, `DEBUG=False`).

**Step 3: Deploy**
We use the `-f` flag to combine the Base config with the Prod config.
```bash
docker-compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build
```
*   `-f ...`: Specifies the config files.
*   `-d`: Detached mode (runs in background).
*   `--build`: Forces a rebuild of the image with the new code.

**Step 4: Apply Migrations**
**CRITICAL:** Code changes often require database schema changes.
```bash
docker-compose -f docker-compose.yml -f docker-compose.prod.yml exec backend alembic upgrade head
```

### C. Maintenance & Troubleshooting

**View Logs (Real-time):**
```bash
docker-compose -f docker-compose.yml -f docker-compose.prod.yml logs -f --tail=100
```
*(Note: We use `ENV PYTHONUNBUFFERED=1` in Dockerfile so logs appear instantly).*

**Restart a Service:**
```bash
docker-compose -f docker-compose.yml -f docker-compose.prod.yml restart worker
```

**Database Backups:**
Since data is in a volume, you can backup the database from the host:
```bash
docker exec -t cams-db-1 pg_dumpall -c -U chandra > dump_$(date +%Y-%m-%d).sql
```

---

## 5. FAQ

**Q: If I run `docker-compose down`, do I lose my data?**
A: **No.** `down` removes containers and networks. Volumes are preserved.
*   **Danger:** `docker-compose down -v` (with `-v`) **WILL DELETE DATA**. Do not use this in production.

**Q: Why is the worker a separate service?**
A: Scalability. You can scale workers independently of the backend server.
```bash
# Example: Run 3 workers
docker-compose -f ... up -d --scale worker=3
```

**Q: Why `uv` and not `pip`?**
A: `uv` is significantly faster. In the Dockerfile, we use `uv pip install --system` to install packages globally in the container, avoiding the complexity of a virtual environment (since the container *is* the environment).
