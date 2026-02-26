---
layout: post
title: "Production-Safe Database Migrations: Setting Up Alembic with FastAPI + Docker"
date: 2026-02-26
categories: [backend, database]
tags: [alembic, fastapi, sqlmodel, docker, migrations, postgresql]
summary: "Why using create_all() and migrations together breaks production—and how to build the right system from scratch."
draft: true
---

# Production-Safe Database Migrations: Alembic + FastAPI + Docker

## Context

I was building a real-world backend system (CAMS—Campus Activity Management System) and realized my database initialization was dangerously broken. I was using SQLModel's `create_all()` directly in my FastAPI startup, which worked beautifully in development but would crash in production during deployment.

The problem: **my app had no way to version database schema changes safely.**

This post documents how I built a proper migration system from the ground up, why the naive approach fails, and exactly what junior developers need to understand.

---

## The Problem (First Principles)

### Why `create_all()` Alone Is Dangerous

FastAPI's typical pattern is:

```python
# app/core/database.py
async def init_db() -> None:
    """Initialize database tables."""
    async with engine.begin() as conn:
        from app import models
        await conn.run_sync(SQLModel.metadata.create_all)
```

This works great locally. On first run:
- ✅ Scans all models
- ✅ Creates missing tables
- ✅ App is ready

**But in production, after changes:**

```
Day 1: Deploy v1.0 with User table
→ create_all() creates it

Day 5: Deploy v1.1 — I add a new required column "department" to User
→ create_all() skips it (table exists!)
→ App crashes: "column 'department' not found"
```

**Root cause:** `create_all()` assumes "if table exists, do nothing." It doesn't handle **schema evolution**.

The enterprise solution: **migrations**.

### What Migrations Do

A migration is a **versioned, reversible schema change**.

```python
# alembic/versions/001_add_user_department.py
def upgrade():
    op.add_column('users', sa.Column('department', sa.String()))
    
def downgrade():
    op.drop_column('users', 'department')
```

**Key properties:**
- ✅ Versioned: "I'm at migration 001, 002, 003..."
- ✅ Reversible: "Undo the last 2 migrations if deploy failed"
- ✅ Schema-first: "Source of truth is version control, not code"
- ✅ Safe for data: "Can transform data during migration" (e.g., backfill defaults)

---

## The Conflict: `create_all()` + Migrations

This is the critical insight I missed at first.

### The Danger of Using Both

```
Your Code (SQLModel):
  └─ Table: users (id, email, name)

Your Database:
  └─ (empty at first)
  
Your Migrations:
  └─ 001_initial: CREATE TABLE users (id, email, name)
  └─ 002_add_dept: ALTER TABLE users ADD COLUMN department
```

**If you call BOTH:**

```python
# app/core/database.py
await conn.run_sync(SQLModel.metadata.create_all)  # Creates: id, email, name

# app/main.py startup
alembic upgrade head  # Runs 001 (skipped, tables exist), 002 (adds department)
```

**What looks fine locally breaks in production:**

- Fresh prod DB deploy: `create_all()` → table created with current schema
- But then: `alembic upgrade head` → migration 001 tries CREATE TABLE (fails, already exists!)
- **State mismatch**: Alembic thinks it applied 001, but honestly a different code path created the table

**This leads to:**
- Migrations that silently fail
- Developers unaware of which path initialized schema
- Impossible to rollback
- Next migration may assume 001 ran (in its `down_revision`) but it didn't

### The Trade-Off Decision

You **must** choose **one**:

| Approach | Dev Speed | Production Safety | Rollback | Learning Curve |
|----------|-----------|-------------------|----------|-----------------|
| `create_all()` only | Fast | ❌ None | ❌ No | Easy |
| Migrations only | Slower | ✅ Safe | ✅ Yes | Hard |
| Both | Medium | ❌ Broken | ❌ Confused | Confusing |

**I chose: Migrations only.**

Why? Because:
1. Production deployments are critical
2. Once in production, rollback is real
3. Version control should be source of truth
4. Junior devs benefit from explicit, predictable behavior

---

## What I Changed (Implementation)

### Step 1: Initialize Alembic

```bash
alembic init -t async alembic
```

This creates:
```
alembic/
├── versions/          # Your migration files go here
├── env.py            # Configuration (imports your models)
├── script.py.mako    # Template for new migrations
└── alembic.ini       # Alembic settings
```

### Step 2: Configure Alembic (The Hard Part)

**Problem:** Alembic doesn't know about SQLModel by default.

**Solution:** Wire up `alembic/env.py` to:
1. Import your SQLModel definitions
2. Read DATABASE_URL from environment
3. Enable autogenerate

**Here's what I edited in `alembic/env.py`:**

```python
import sys
from pathlib import Path

# Add project to path so we can import app
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# Import settings (DATABASE_URL comes from .env)
from app.core.config import settings
from sqlmodel import SQLModel

# CRITICAL: Import all models so SQLModel knows about them
from app import models  # noqa: F401

# ... later in the file ...

config = context.config

# Override hardcoded URL with environment-based URL
config.set_main_option("sqlalchemy.url", settings.DATABASE_URL)

# Let Alembic read your SQLModel definitions
target_metadata = SQLModel.metadata
```

**Why the imports matter:**

- `from app.core.config import settings` → Load DATABASE_URL from .env (dev/staging/prod)
- `from sqlmodel import SQLModel` → Access the metadata registry
- `from app import models` → **This is critical!** Python only registers classes when imported. Without this, Alembic sees an empty database.

### Step 3: Remove `create_all()` from Startup

**Before:**
```python
# app/core/database.py
async def init_db() -> None:
    async with engine.begin() as conn:
        from app import models
        await conn.run_sync(SQLModel.metadata.create_all)  # ❌ REMOVE THIS
```

**After:**
```python
# app/core/database.py
async def init_db() -> None:
    """Initialize database (now migrations-only)."""
    async with engine.begin() as conn:
        # Only schema-level init (locks, etc.)
        # Table creation is now Alembic's job
        pass
```

**Why?** Migrations are now the single source of truth.

### Step 4: Generate Initial Migration

On a fresh database:

```bash
alembic revision --autogenerate -m "Initial migration: create all tables"
```

Alembic compares:
- Your SQLModel definitions ✅
- The empty database ❌
- Generates: "CREATE TABLE ..." for everything

### Step 5: Apply Migration Locally

```bash
alembic upgrade head
```

This creates the `alembic_version` table (Alembic's tracking) and all your tables.

Verify:
```bash
alembic current
# Output: 595505dfe2bf (head)
```

### Step 6: Fix Dockerfile for Production

The key insight: **migrations must run before the app starts.**

**My Dockerfile:**

```dockerfile
FROM python:3.12-slim
WORKDIR /app

# ... dependencies ...

COPY . .

# Run migrations, THEN start app
CMD ["sh", "-c", "alembic upgrade head && gunicorn app.main:app ..."]
```

**Critical detail:** Everything after `-c` must be **one string**:

```dockerfile
# ✅ CORRECT
CMD ["sh", "-c", "alembic upgrade head && gunicorn app.main:app ..."]

# ❌ WRONG
CMD ["sh", "-c", "alembic", "upgrade", "head", "&&", "gunicorn", ...]
```

Why? The `-c` flag tells shell: "execute this single string as a command."

---

## Trade-Offs I Made

### 1. **Dev vs Production Database Access**

**Context:** I use Docker for Postgres in dev, so where does host Alembic connect?

**Options:**
- A: Run Alembic **inside** the container (like production)
- B: Expose Postgres port to host (5432:5432 in docker-compose)

**I chose B** (for now) because:
- ✅ Faster iteration (run Alembic locally without rebuilding)
- ✅ Same database as app (override file exposes port)
- ⚠️ Eventually I'll switch to A for production-identical deployments

**Lessons:**
- Local dev != production always
- But if override file publishes port, host can reach container DB
- Production should run migrations in container

### 2. **Synchronous vs Async Migrations**

Alembic templates offer `-t async` (for FastAPI async SQLAlchemy).

**I chose `-t async`** because:
- My app is async-first
- Migration startup shouldn't block
- Matches production environment

### 3. **Autogenerate Limitations**

Alembic's `--autogenerate` doesn't catch:
- Table renames (it sees: drop + create)
- Constraint changes
- Custom SQL operations

**Lesson:** Autogenerate is 90% of the work. The last 10% (complex migrations) requires hand-editing.

---

## Validation (What I Tested)

### Test 1: Fresh Deploy from Scratch

```bash
# Delete volume (fresh DB)
docker volume rm cams-dev_postgres_data

# Start fresh
docker compose up --build
```

**Expected:** Migrations run before app starts.  
**Actual:** ✅ Migrations applied, app healthy.

### Test 2: Alembic Tracks Version

```bash
alembic current
# Output: 595505dfe2bf (head)
```

**Expected:** Alembic knows which version is applied.  
**Actual:** ✅ Correct.

### Test 3: Migration is Reversible

```bash
alembic downgrade -1
alembic current  # Should show empty/None
```

**Expected:** Can rollback.  
**Actual:** ✅ Works (haven't stress-tested real downgrades yet).

---

## What I Learned

### 1. **Schema Versioning is Critical**

Naive `create_all()` works until it doesn't—and it fails at the worst time (production deploy).

### 2. **Environment Configuration Matters**

DATABASE_URL from `.env` vs hardcoded:
- ✅ `.env` allows dev/staging/prod without code changes
- ✅ Same Dockerfile works everywhere

### 3. **Docker Networking Complexity**

Inside containers: `db` is a hostname (Docker DNS)  
On host: `db` doesn't resolve (must use `localhost:5432`)

This is why `docker-compose.override.yml` publishes ports for local dev.

### 4. **Imports Are Execution**

In Python, `import` doesn't just load code—it **runs** it.

For SQLModel:
- `from app import models` → All class definitions execute → Metadata populated
- Without that import → Alembic sees empty schema

---

## Next Steps

1. **Test Rollbacks:** Write a test that applies migration, downgrades, re-applies
2. **Integration with CI/CD:** Migrations should run in staging before production
3. **Data Migrations:** Future migrations will need data transformations (backfill, constraints, etc.)
4. **Production-Identical Development:** Run Alembic inside container even locally

---

## Reference: Quick Workflow

### For Me (Junior Dev Iterating)

```bash
# After changing a SQLModel
alembic revision --autogenerate -m "Add user department field"

# Test locally
alembic upgrade head
python -m pytest tests/

# Commit and deploy
git commit -am "Migration: add user department"
git push
# CI/CD runs migrations on staging first
```

### For Production Deploying

```bash
# Dockerfile does this automatically:
alembic upgrade head && gunicorn app.main:app ...
```

No manual steps. Migration is part of container startup.

---

## Honest Reflection

**What I got right:**
- Chose migrations-only (safe)
- Connected Alembic to SQLModel properly
- Integrated into Docker startup

**What I'd optimize:**
- Haven't tested real rollbacks under load
- Initial migration has some autogenerate quirks (sqlmodel types)
- Eventually need environment-specific configurations (test DB separate)

**What surprised me:**
- How much complexity comes from "where does this run?" (host vs container)
- Docker Compose override files are powerful but easy to misunderstand
- Junior devs absolutely need migration discipline from day one

---

## For You (Reading This as a Junior Dev)

If you're building your first real backend:

1. **Start with migrations from day one.** Don't wait for "production ready."
2. **Understand `create_all()` is a trap.** It feels fast but creates debt.
3. **Version control your schema.** Migrations are code, treat them like code.
4. **Test locally exactly how production will run.** Don't let local dev tricks become surprises later.

The 2-3 hours setting this up saves 20 hours debugging "why doesn't my deploy work?"
