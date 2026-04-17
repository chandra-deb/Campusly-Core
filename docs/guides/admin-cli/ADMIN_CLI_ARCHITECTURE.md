# Admin CLI Architecture & Design

## 🏗️ System Architecture

```
┌──────────────────────────────────────────────────────────────────┐
│                     User's Terminal                              │
│                                                                  │
│  ┌────────────────────────────────────────────────────────────┐ │
│  │  Option A: Direct Commands                                │ │
│  │  $ ./admin.sh org list                                    │ │
│  │  $ ./admin.sh --env staging org list                     │ │
│  │  $ ./admin.sh --local org list                           │ │
│  └────────────────────────────────────────────────────────────┘ │
│                                                                  │
│  ┌────────────────────────────────────────────────────────────┐ │
│  │  Option B: Quick Scripts                                  │ │
│  │  $ ./dev-admin.sh org list                                │ │
│  │  $ ./staging-admin.sh org list                            │ │
│  │  $ ./local-admin.sh org list                              │ │
│  └────────────────────────────────────────────────────────────┘ │
│                                                                  │
│  ┌────────────────────────────────────────────────────────────┐ │
│  │  Option C: Shell Aliases (source .admin-cli.env)         │ │
│  │  $ admin org list                                         │ │
│  │  $ admin-staging org list                                 │ │
│  │  $ admin-local org list                                   │ │
│  └────────────────────────────────────────────────────────────┘ │
└─────────────────┬──────────────────────────────────────────────┘
                  │
                  ▼
┌──────────────────────────────────────────────────────────────────┐
│                      admin.sh (Main Router)                      │
│                                                                  │
│  Parses: --env staging | --local | (default: dev)              │
│  Routes to appropriate executor                                 │
└─────────────────┬──────────────────────────────┬────────────────┘
                  │                              │
        ┌─────────▼──────────┐        ┌──────────▼────────┐
        │                    │        │                   │
        ▼                    ▼        ▼                   ▼
   [Docker Path]         [Docker Path]              [Local Path]
        │                    │                           │
        │                    │                           │
    docker-compose      docker-compose -f               │
    exec backend        docker-compose.yml              │
    python ...          -f docker-compose.staging.yml   │
                        exec backend_staging            │
                        python ...                      │
                                                        │
                        ┌────────────────────────┬──────▼────────┐
                        │                        │               │
                        ▼                        ▼               ▼
                   ┌────────────────────────────────────────────┐
                   │  admin_cli.py (Typer CLI Application)     │
                   │  - org commands                           │
                   │  - president commands                     │
                   │  - Reads DATABASE_URL env var            │
                   └──────────────┬─────────────────────────────┘
                                  │
                                  ▼
                   ┌────────────────────────────────────────────┐
                   │  Database Layer (SQLAlchemy/SQLModel)     │
                   │  - Async operations                       │
                   │  - Connection pooling                     │
                   └──────────────┬─────────────────────────────┘
                                  │
                    ┌─────────────┬──────────────┐
                    │             │              │
                    ▼             ▼              ▼
              ┌────────┐    ┌──────────┐   ┌──────────┐
              │  dev   │    │ staging  │   │ remote   │
              │postgres│    │ postgres │   │ database │
              └────────┘    └──────────┘   └──────────┘
```

---

## 🔄 Decision Flow

```
User runs command
       │
       ▼
  admin.sh executed
       │
       ├─── --help flag? ──→ Show help & exit
       │
       ├─── --local flag? ──→ Use local .venv
       │                        │
       │                        ▼
       │                  .venv/bin/python admin_cli.py
       │
       ├─── --env staging? ──→ Use docker-compose with staging profile
       │                           │
       │                           ▼
       │                    docker-compose exec backend_staging
       │                    python admin_cli.py
       │
       └─── (default) ──→ Use docker-compose.yml (dev)
                               │
                               ▼
                        docker-compose exec backend
                        python admin_cli.py
```

---

## 📊 Environment Comparison

```
╔═══════════════╦═════════════╦═════════════════╦════════════════╗
║ Aspect        ║   Dev       ║   Staging       ║     Local      ║
╠═══════════════╬═════════════╬═════════════════╬════════════════╣
║ Container     ║ backend     ║ backend_staging ║   N/A (venv)   ║
║ Database      ║ postgres    ║ postgres_staging║ local postgres ║
║ Command       ║ ./admin.sh  ║ ./admin.sh --   ║ ./admin.sh --  ║
║               ║             ║ env staging     ║ local          ║
║ Isolation     ║ ✅ Yes      ║ ✅ Yes          ║ ❌ No          ║
║ Same as Prod  ║ ✅ Close    ║ ✅ Close        ║ ❌ No          ║
║ Speed         ║ ✅ Fast     ║ ✅ Fast         ║ ⚡ Fastest     ║
║ Docker Req.   ║ Required    ║ Required        ║ Not needed     ║
╚═══════════════╩═════════════╩═════════════════╩════════════════╝
```

---

## 🎯 Use Cases & When to Choose

### Development Environment (`.dev-admin` / `admin`)
**When:** Building features, testing locally
```bash
./dev-admin.sh org create "Test Club"
./dev-admin.sh president list
```
- ✅ Same Docker setup as prod-like environment
- ✅ Isolated database doesn't affect staging
- ✅ Can reset quickly for new tests
- ✅ Matches production container environment

### Staging Environment (`./staging-admin.sh`)
**When:** Pre-deployment testing, staging database
```bash
./staging-admin.sh org list              # Check staging state
./staging-admin.sh org create "New Club" # Test in staging DB
```
- ✅ Separate database from dev
- ✅ Tests deployment process
- ✅ Can be compared with dev
- ✅ Staging-like production conditions

### Local Environment (`./local-admin.sh`)
**When:** Docker issues, rapid iteration, debugging
```bash
./local-admin.sh org list
```
- ✅ Fastest (no container overhead)
- ✅ Works when Docker has issues
- ✅ Direct Python debugging
- ❌ Not same as production environment
- ❌ Dependency conflicts possible

---

## 🔐 Data Isolation

Each environment has complete isolation:

```
┌─────────────── Development ───────────────┐
│  Container: backend                      │
│  Database: postgres:5432/cams_dev        │
│  │                                       │
│  ├─ Organizations   (dev data)           │
│  ├─ Users           (dev data)           │
│  ├─ Activities      (dev data)           │
└────────────────────────────────────────┘

┌─────────────── Staging ───────────────┐
│  Container: backend_staging            │
│  Database: postgres_staging/camps_staging │
│  │                                    │
│  ├─ Organizations   (staging data)    │
│  ├─ Users           (staging data)    │
│  ├─ Activities      (staging data)    │
└──────────────────────────────────────┘

┌─────────────── Production ───────────────┐
│  (Remote server or deployed env)       │
│  Database: (private/secure)            │
│  │                                     │
│  ├─ Organizations   (real data)        │
│  ├─ Users           (real data)        │
│  ├─ Activities      (real data)        │
└─────────────────────────────────────────┘
```

**Key**: Changes in dev don't affect staging, and vice versa.

---

## 🚀 Common Workflows

### Workflow 1: Feature Development
```bash
# Start dev containers
docker-compose up -d

# Create test data in dev
./admin.sh org create "AI Club"
./admin.sh president assign --org-id 1 --student-email test@local

# Verify with CLI
./admin.sh org list

# When ready, export to staging
docker-compose -f docker-compose.yml -f docker-compose.staging.yml up -d
./admin.sh --env staging org create "AI Club"
```

### Workflow 2: Testing Across Environments
```bash
# Check dev
./admin.sh org list              # Output: [AI Club, ...]

# Check staging (separate DB)
./admin.sh --env staging org list # Output: [] (empty, different database!)

# Create in staging
./admin.sh --env staging org create "Staging Test"

# Verify isolation
./admin.sh org list              # Still doesn't have "Staging Test"
./admin.sh --env staging org list # Has "Staging Test"
```

### Workflow 3: Batch Operations
```bash
#!/bin/bash
ENVIRONMENT=${1:-dev}

echo "Creating organizations in $ENVIRONMENT..."

if [ "$ENVIRONMENT" = "staging" ]; then
    ADMIN="./admin.sh --env staging"
else
    ADMIN="./admin.sh"
fi

$ADMIN org create "AI Club"
$ADMIN org create "Robotics Club"
$ADMIN org create "Gaming Club"
$ADMIN org list
```

---

## 🔧 Implementation Details

### How Docker Exec Works
```bash
# Original: local execution
python admin_cli.py org list

# Docker version: execute inside container
docker-compose exec [OPTIONS] SERVICE COMMAND

# Actual command:
docker-compose exec -T backend python admin_cli.py org list

-T flag: Disable pseudo-TTY allocation (for scripts)
```

### Environment Variables
Each container has `DATABASE_URL` set automatically:

```bash
# Dev (from docker-compose.yml)
DATABASE_URL=postgresql+asyncpg://user:pass@db:5432/cams_dev

# Staging (from docker-compose.staging.yml)
DATABASE_URL=postgresql+asyncpg://user:pass@postgres_staging:5432/camps_staging
```

The admin CLI reads this automatically - no manual configuration needed!

---

## 📈 Scaling Considerations

### Adding New Environments

Want to add a `test` environment?

```bash
# 1. Create docker-compose.test.yml
# 2. Update admin.sh with:
case "$env" in
    test)
        service_name="backend_test"
        compose_files="-f docker-compose.yml -f docker-compose.test.yml"
        ;;
esac

# 3. Use it:
./admin.sh --env test org list
```

### Adding New Commands

Want to add more admin commands?

```bash
# 1. Create new command file: app/cli/commands/activities.py
# 2. Register in admin_cli.py:
app.add_typer(activities.app, name="activities")

# Then use:
./admin.sh activities create --name "Hackathon"
./admin.sh activities list
```

---

## ✅ Verification Checklist

- [ ] Scripts are executable: `ls -la | grep admin.sh`
- [ ] Docker containers built: `docker-compose build`
- [ ] Dev containers running: `docker-compose up -d`
- [ ] Test dev: `./admin.sh --help`
- [ ] Test staging: `./admin.sh --env staging --help`
- [ ] Add aliases (optional): `source .admin-cli.env`

---

## 📚 Related Documentation
- [Quick Reference](../../../ADMIN_CLI_QUICK_REF.md)
- [Setup Guide](../../../ADMIN_CLI_SETUP.md)
- [Full Documentation](./ADMIN_CLI_GUIDE.md)
