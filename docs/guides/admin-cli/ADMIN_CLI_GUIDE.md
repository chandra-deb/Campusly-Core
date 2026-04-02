# CAMS Admin CLI - Complete Guide

## 🎯 Quick Start

The admin CLI works with both local venv and Docker containers, making it easy to manage your system across different environments.

### Development (Default - Local Docker)
```bash
./admin.sh org list
./admin.sh org create "Tech Club"
./admin.sh president assign --org-id 1 --student-email jane@uni.edu
```

### Staging Environment
```bash
./admin.sh --env staging org list
./admin.sh --env staging president assign --org-id 1 --student-email jane@uni.edu
```

### Local Venv (No Docker)
```bash
./admin.sh --local org list
```

---

## 📋 Available Commands

### Organization Management
```bash
# List all organizations
./admin.sh org list

# Create a new organization
./admin.sh org create "Organization Name"

# Get details for a specific organization
./admin.sh org get --id 1
```

### President Assignment
```bash
# Assign a president to an organization
./admin.sh president assign --org-id 1 --student-email student@university.edu

# List presidents
./admin.sh president list

# Get president details
./admin.sh president get --id 1
```

---

## 🐳 How It Works With Docker

### How the Script Decides Where to Run

The admin CLI automatically detects and uses Docker to run commands **inside** the backend container. This means:

✅ **Same database access** - Uses the container's DATABASE_URL
✅ **No dependency conflicts** - Runs in the container's Python environment
✅ **Works with remote databases** - Can connect to cloud databases from staging/prod
✅ **Consistent environment** - Guaranteed to match your production setup

### Environment Mapping

| Flag | Environment | Container | Compose Files |
|------|-------------|-----------|---------------|
| (none) | `dev` | `backend` | `docker-compose.yml` |
| `--env staging` | `staging` | `backend_staging` | `docker-compose.yml` + `docker-compose.staging.yml` |
| `--env prod` | `production` | ❌ Not supported | See [Production Setup](#production-setup) |
| `--local` | local | local `.venv` | (no Docker) |

---

## 🚀 Environment-Specific Workflows

### Development Workflow
```bash
# Start your dev containers first
docker-compose up -d

# Then run admin commands
./admin.sh org list
./admin.sh org create "AI Club"
./admin.sh president assign --org-id 1 --student-email dev@university.local
```

### Staging Workflow
```bash
# Start staging containers
docker-compose -f docker-compose.yml -f docker-compose.staging.yml up -d

# Run admin commands against staging
./admin.sh --env staging org list
./admin.sh --env staging org create "Staging Test Org"

# See how changes affect staging database
./admin.sh --env staging president list
```

### Local Development (No Docker)
```bash
# Useful when:
# - Docker is not running
# - Faster iteration needed
# - Testing against local venv directly

./admin.sh --local org list
```

---

## 🔧 Setup & Troubleshooting

### Prerequisites
- ✅ Docker and Docker Compose installed
- ✅ Backend Docker image built (`docker-compose build`)
- ✅ Containers running (`docker-compose up -d`)
- ✅ Script is executable (`chmod +x admin.sh`)

### Common Issues

#### "Container is not running"
The script will automatically start the container if it's stopped:
```
Container 'backend' is not running.
Starting containers...
Running admin CLI in dev environment (backend)...
```

#### "Virtual environment not found"
When using `--local`, make sure your venv exists:
```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

#### "Permission denied"
Make the script executable:
```bash
chmod +x admin.sh
```

---

## 📊 Creating Shell Aliases

To avoid typing `./admin.sh` every time, create an alias:

### Bash/Zsh
```bash
# Add to ~/.bashrc or ~/.zshrc
alias admin='/path/to/CAMS/admin.sh'
alias admin-staging='/path/to/CAMS/admin.sh --env staging'
alias admin-local='/path/to/CAMS/admin.sh --local'

# Reload shell
source ~/.bashrc
```

Then use it directly:
```bash
admin org list
admin-staging org list
admin-local president list
```

### Fish Shell
```fish
# Add to ~/.config/fish/config.fish
alias admin '/path/to/CAMS/admin.sh'
alias admin-staging '/path/to/CAMS/admin.sh --env staging'
alias admin-local '/path/to/CAMS/admin.sh --local'

# Reload
source ~/.config/fish/config.fish
```

---

## 🔐 Production Setup

For production, the standard admin CLI doesn't work directly because:
- Production databases are remote/restricted
- You need special credentials
- Security requires different access patterns

### Option 1: SSH Tunneling
```bash
# SSH into your production server
ssh your-server.com

# Then run admin commands locally on that server
/path/to/CAMS/admin.sh org list
```

### Option 2: Remote DATABASE_URL
```bash
# If your production DB is accessible via DATABASE_URL
export DATABASE_URL="postgresql+asyncpg://user:pass@prod-db.example.com:5432/cams"
./admin.sh --local org list
```

### Option 3: Docker Hub Image
```bash
# Push your admin CLI in a Docker image and run it as a pod
docker run -e DATABASE_URL="..." your-registry/cams-backend:prod python admin_cli.py org list
```

---

## 📝 Development Tips

### Batch Operations
```bash
# Create multiple organizations
./admin.sh org create "Tech Club"
./admin.sh org create "Sports Club"
./admin.sh org create "Arts Club"

# Assign presidents to each
./admin.sh president assign --org-id 1 --student-email alice@uni.edu
./admin.sh president assign --org-id 2 --student-email bob@uni.edu
./admin.sh president assign --org-id 3 --student-email carol@uni.edu
```

### Testing Across Environments
```bash
# Create in dev
./admin.sh org create "Test Org"

# Verify in staging (different database)
./admin.sh --env staging org list  # Won't see the dev org

# Make database dumps
docker-compose exec db pg_dump -U cams_user cams_dev > backup_dev.sql
docker-compose -f docker-compose.yml -f docker-compose.staging.yml exec postgres_staging pg_dump -U cams_user camps_staging > backup_staging.sql
```

---

## 🎓 Understanding the Architecture

```
┌─────────────────────────────────────────────────────────┐
│                  Local Machine                          │
│                                                         │
│  ┌───────────────────────────────────────────────────┐  │
│  │  admin.sh (this script)                           │  │
│  │  - Parses environment flags                       │  │
│  │  - Decides: Docker or local venv?                │  │
│  └───────────────┬─────────────────────────────────┘  │
│                  │                                    │
│        ┌─────────┴──────────┐                         │
│        │                    │                         │
│   [Docker]            [Local venv]                    │
│        │                    │                         │
│  ┌─────▼────────┐     ┌────▼──────────┐              │
│  │ exec in       │     │ .venv/bin/    │              │
│  │ backend       │     │ python         │              │
│  │ (or backend_  │     │ admin_cli.py   │              │
│  │  staging)     │     └────┬──────────┘              │
│  └─────┬────────┘           │                         │
│        │                    │                         │
│  ┌─────▼────────────────────▼─────────────┐           │
│  │  admin_cli.py (Typer CLI App)          │           │
│  │  - org commands                        │           │
│  │  - president commands                  │           │
│  │  - Reads DATABASE_URL env var          │           │
│  └─────┬──────────────────────────────────┘           │
│        │                                             │
└────────┼─────────────────────────────────────────────┘
         │
         ▼
    ┌────────────────┐
    │  Database      │
    │  (local, staging, or remote) │
    └────────────────┘
```

## 🤔 FAQ

**Q: Why run the CLI inside Docker instead of locally?**
A: Because Docker containers have the same environment as your production backend - same dependencies, same Python version, same configuration. This prevents "it works on my machine" issues.

**Q: Can I use this for automated scripts?**
A: Yes! Use it in CI/CD pipelines:
```bash
#!/bin/bash
./admin.sh --env staging org create "Auto Org"
./admin.sh --env staging president assign --org-id $ORG_ID --student-email $EMAIL
```

**Q: What if I need to add new admin commands?**
A: Edit files in `app/cli/commands/` and they'll automatically be available via the script.

**Q: How do I check which database the CLI will use?**
A: The CLI always reads from the container's `DATABASE_URL`. Check it:
```bash
# Dev
docker-compose exec backend env | grep DATABASE_URL

# Staging
docker-compose -f docker-compose.yml -f docker-compose.staging.yml exec backend_staging env | grep DATABASE_URL
```

---

## 📚 Related Files
- [admin.sh](../../../admin.sh) - Main script
- [admin_cli.py](../../../admin_cli.py) - CLI entry point
- [app/cli/commands/](../../../app/cli/commands/) - Command implementations
