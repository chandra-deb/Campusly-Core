---
layout: post
title: "Building a Multi-Environment Admin CLI That Works With Docker"
date: 2026-02-28
categories: [backend, devops]
tags: [docker-compose, admin-cli, multi-environment, fastapi, bash]
summary: "How to design an admin CLI that seamlessly works across dev/staging/prod with Docker—and understand why multi-file compose files matter."
draft: false
---

# Building a Multi-Environment Admin CLI That Works With Docker

## Context: The Problem

I was building a FastAPI backend for CAMS (Campus Activity Management System) with a Python-based admin CLI. It worked great locally with the venv, but I had a question: **how do I run this CLI against different Docker containers for dev, staging, and production?**

The naive approach would be:
```bash
# This only works in local venv
python admin_cli.py org list

# But what about Docker containers?
# How do I exec into the right container?
# And how do I handle multiple Docker Compose files?
```

I needed something better—a shell script that could:
1. Route to the correct Docker container (dev vs staging)
2. Work with my complex Docker Compose setup (multiple .yml files)
3. Auto-detect whether I have `docker-compose` or `docker compose`
4. Start containers if they're not running
5. Be easy enough for teammates to use

## First Principles: What's Actually Happening?

Before jumping to solutions, let me clarify **what an admin CLI actually is**:

> **Admin CLI** = A command-line tool that performs administrative tasks by directly accessing the database and services, **bypassing the web API layer**.

When you run it:
```bash
python admin_cli.py org list
```

It's not making HTTP requests. It's using the same database connection, services, and models as your API—just directly from Python code (via Typer, a CLI framework).

**The challenge with Docker:**
- Your FastAPI backend runs **inside a container**
- The container has a specific `DATABASE_URL` env variable pointing to the database
- When you want to run admin commands, you have two choices:
  1. **Run code inside the container** (matches production environment) ✅ Best
  2. **Run code locally** (might have different dependencies/database access) ❌ Risky

Option 1 is better because:
- Same Python version, same dependencies, same environment
- Guaranteed to work the same way as production
- Can access databases that are only visible to the container

## The Journey: From Problem to Solution

### Phase 1: Naive First Try

I started with a basic script:
```bash
#!/bin/bash
# admin.sh - v1
docker-compose exec backend python admin_cli.py "$@"
```

**Problems:**
- Hard-coded `docker-compose` (what if user has `docker compose`?)
- Hard-coded the `backend` service name (what about staging?)
- No multi-file Compose support
- Didn't start containers if they were stopped

### Phase 2: Adding Environment Switching

Next, I added support for multiple environments:

```bash
case "$env" in
    dev)
        service_name="backend"
        ;;
    staging)
        service_name="backend_staging"
        compose_files="-f docker-compose.yml -f docker-compose.staging.yml"
        ;;
esac

docker-compose $compose_files exec backend_staging python admin_cli.py "$@"
```

**Better.** But I discovered my actual Docker setup was more complex...

### Phase 3: The Real Setup (Multi-File Compose)

When I ran containers, the actual command was:
```bash
docker compose \
  --env-file .env.staging \
  -f docker-compose.infra.yml \
  -f docker-compose.yml \
  -f docker-compose.staging.yml \
  --profile staging \
  up --build
```

**This revealed something crucial:** Multi-file Docker Compose setups!

## The Multi-File Compose Pattern: Why It Matters

This was a key learning moment. Here's how you **should** structure Docker Compose for scalability:

### The Pattern
```
docker-compose.infra.yml        # Base infrastructure (postgres, redis, networks)
docker-compose.yml              # Production/dev services
docker-compose.staging.yml      # Staging-only overrides
docker-compose.prod.yml         # Prod-only overrides
```

### Why This Works

**Before (monolithic):**
```yaml
# docker-compose.yml - Everything mixed together
services:
  backend:
    image: cams:latest
  backend_staging:
    image: cams:staging
  postgres:
    image: postgres:15
  postgres_staging:
    image: postgres:15
  # ... 20 more conflicting services
```

**Problems:**
- Hard to see what's dev vs staging
- Easy to accidentally deploy a staging service to prod
- All env vars in one place (chaos)
- Hard to maintain

**After (separated):**
```yaml
# docker-compose.infra.yml
services:
  caddy:           # Router for all environments
    image: caddy
  postgres:        # Dev database
  redis:           # Dev cache
  networks:        # Shared network

# docker-compose.yml
services:
  backend:         # Dev backend
  worker:          # Dev worker
  
# docker-compose.staging.yml (profile: staging)
services:
  backend_staging:
  postgres_staging:
  redis_staging:
```

**Benefits:**
- Clear separation: see what's dev vs staging at a glance
- Isolated databases: dev and staging never interfere
- Gradual deployment: build infra first, then services
- Easy to add new environments: just create a new `docker-compose.{env}.yml`

## The Docker Compose Problem: Two Ships Passing

Here's where I hit my first real error:

```bash
./admin.sh --env staging org list
./admin.sh: line 120: docker-compose: command not found
```

**The issue:** Modern Docker installations use `docker compose` (two words with a space), but the older tool was `docker-compose` (hyphenated).

I needed to **detect which one is available**:

```bash
detect_docker_compose() {
    if command -v docker-compose &> /dev/null; then
        echo "docker-compose"  # Legacy
    elif command -v docker &> /dev/null && docker compose version &> /dev/null 2>&1; then
        echo "docker"          # Modern
    else
        return 1
    fi
}

DOCKER_CMD=$(detect_docker_compose)
if [ "$DOCKER_CMD" = "docker" ]; then
    COMPOSE_CMD="docker compose"
else
    COMPOSE_CMD="docker-compose"
fi
```

**Why this matters for juniors:** Different systems, different Docker versions. Your code needs to work everywhere.

## The Final Solution: How It Works

Here's the complete flow:

```
User: ./admin.sh --env staging org list
       ↓
Script: Detect --env flag → staging
       ↓
Script: Detect which docker compose is available (docker vs docker-compose)
       ↓
Script: Build correct command:
        docker compose \
          --file docker-compose.yml \
          --file docker-compose.staging.yml \
          exec -T backend_staging \
          python admin_cli.py org list
       ↓
Container: Reads DATABASE_URL (points to postgres_staging)
       ↓
Result: Database operation happens inside the staging container
```

### The Key Parts

**1. Docker Compose File Selection**
```bash
case "$env" in
    dev)
        compose_files=""  # Just the base files
        ;;
    staging)
        compose_files="--file docker-compose.infra.yml \
                       --file docker-compose.yml \
                       --file docker-compose.staging.yml"
        ;;
esac
```

**2. Syntax Translation**
```bash
# Older docker-compose:
docker-compose -f file.yml exec service command

# Newer docker compose:
docker compose --file file.yml exec service command
```

Both are supported by my script. Same functionality, different syntax.

**3. Container Status Check & Auto-Start**
```bash
if ! docker compose ps "$service_name" | grep -q "Up"; then
    echo "Container is down. Starting..."
    docker compose up -d --no-deps "$service_name"
    sleep 2
fi
```

This prevents "container not running" errors.

## What I Actually Built

Four scripts total:

```bash
./admin.sh                   # Main: intelligent router
./dev-admin.sh              # Quick access: always dev
./staging-admin.sh          # Quick access: always staging
./local-admin.sh            # Quick access: local venv (no Docker)
```

Usage:
```bash
# All equivalent to running in dev container:
./admin.sh org list
./dev-admin.sh org list

# Running in staging container:
./admin.sh --env staging org list
./staging-admin.sh org list

# Running locally (no Docker):
./admin.sh --local org list
./local-admin.sh org list
```

## What I Learned

### 1. Multi-File Compose Is Standard
This isn't a fancy pattern—it's how professional systems are built. Once you see it, you realize:
- **Modularity:** Each file has a clear purpose
- **Reusability:** Base infra can be reused across projects
- **Safety:** Database isolation between environments
- **Scalability:** Easy to add new environments

### 2. Environment Detection Is Essential
A tool that **works everywhere** needs to:
- Detect system capabilities (which docker command?)
- Gracefully degrade (fall back to local venv if Docker fails)
- Provide clear error messages (tell users what's missing)

### 3. Shell Scripts Can Be Architects Too
People think of shell scripts as "glue code." But this admin CLI is actually:
- An **orchestrator:** Routing to the right environment
- A **detector:** Auto-finding what's available
- A **safeguard:** Preventing "not running" errors
- A **multiplexer:** Supporting multiple Docker Compose setups

It's genuine infrastructure, not just convenience.

### 4. Developer Experience Matters
The difference between:
```bash
python admin_cli.py org list              # Confusing: where am I running?
./admin.sh org list                       # Clear: dev
./admin.sh --env staging org list         # Clear: staging
```

It's not just convenience—it's **clarity**. Good tools make the implicit explicit.

## Trade-Offs I Made

**No Python Venv Detection**: This is okay because:
- The script assumes either Docker or a pre-configured venv
- For distributed teams, Docker is more reliable

**No Automatic Database Migration**: The admin CLI doesn't run migrations. That's intentional because:
- Migrations should be versioned and explicit
- The API should handle it, not admin CLI

**No Kubernetes Support**: Future consideration, but:
- For now, this is Docker Compose focused
- Kubernetes would need `kubectl exec` instead

## Verification: Did It Work?

✅ Dev environment: `./admin.sh org list`  
✅ Staging environment: `./staging-admin.sh org list`  
✅ Local venv: `./local-admin.sh org list`  
✅ Auto-starts containers when needed  
✅ Works with both `docker compose` and `docker-compose`  
✅ Handles multi-file compose setups  

Real output:
```bash
$ ./staging-admin.sh president list
Running admin CLI in staging environment (backend_staging)...
[Presidents from staging database]
```

## Next Step

The next improvements would be:
1. **Shell aliases** for instant commands (already built, just needs sourcing)
2. **Batch operations** via scripts (create multiple orgs at once)
3. **Production access** via SSH tunneling (more secure than direct DB access)

## Key Takeaway

Building a good admin CLI isn't about clever Python. It's about **understanding your deployment architecture** and **automating the right-tool-for-the-right-environment pattern**.

When a junior dev can run:
```bash
admin org list              # dev
admin-staging org list      # staging
```

And it just works? That's not magic. That's **good design**.

---

## Related Resources
- [Full Admin CLI Guide](ADMIN_CLI_GUIDE.md)
- [Admin CLI Architecture](ADMIN_CLI_ARCHITECTURE.md)
- [Docker Compose Files](https://docs.docker.com/compose/compose-file/)
- [Shell Script Best Practices](https://mywiki.wooledge.org/BashGuide)
