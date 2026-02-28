# Admin CLI Docker Integration - Setup Summary

## ✅ What Was Created

I've updated your admin CLI to work seamlessly with Docker containers across all environments. Here's what's new:

### 1. **Enhanced Main Script: `admin.sh`**
- Intelligent environment detection (dev/staging/local)
- Auto-starts containers if needed
- Color-coded output for clarity
- Full help documentation built-in

**Key features:**
```bash
./admin.sh org list                                  # Dev (default)
./admin.sh --env staging org list                  # Staging
./admin.sh --local org list                        # Local venv
./admin.sh --help                                  # Show documentation
```

### 2. **Convenience Wrapper Scripts**
Three quick-access scripts for common use cases:

```bash
./dev-admin.sh org list                            # Always runs in dev
./staging-admin.sh org list                        # Always runs in staging
./local-admin.sh org list                          # Always runs in venv
```

No flags needed - just run the command!

### 3. **Shell Configuration: `.admin-cli.env`**
Load this once in your shell for permanent aliases:

```bash
# Add to ~/.bashrc or ~/.zshrc:
source /path/to/CAMS/.admin-cli.env

# Then use from anywhere:
admin org list                                      # Dev
admin-staging org list                             # Staging
admin-local org list                               # Local venv
```

### 4. **Full Documentation**
- `docs/ADMIN_CLI_GUIDE.md` - Complete reference (50+ lines)
- `ADMIN_CLI_QUICK_REF.md` - One-page quick reference
- Built-in help: `./admin.sh --help`

---

## 🎯 How It Works

### The Flow
```
User Command          →  admin.sh  →  Docker Exec?  → Container Python  → Database
                                           ↓
                                       ↓ --local flag
                                    Local .venv Python
```

### Environment Detection
| Command | Where it runs | Container | Database |
|---------|---------------|-----------|----------|
| `./admin.sh` | Docker | `backend` | dev postgres |
| `./admin.sh --env staging` | Docker | `backend_staging` | staging postgres_staging |
| `./admin.sh --local` | Local | N/A | dev (via local env) |

---

## 🚀 Setup Instructions

### Step 1: Verify Scripts Are Executable ✅
```bash
cd /home/chandra/Projects/CAMS
chmod +x admin.sh dev-admin.sh staging-admin.sh local-admin.sh
```

### Step 2: Start Your Containers
```bash
# Development
docker-compose up -d

# Or staging
docker-compose -f docker-compose.yml -f docker-compose.staging.yml up -d
```

### Step 3: Test It Works
```bash
# Dev (Docker)
./admin.sh org list

# Staging (Docker)
./admin.sh --env staging org list

# Local (no Docker)
./admin.sh --local org list
```

### Step 4 (Optional): Add Permanent Aliases
```bash
# Add to ~/.bashrc or ~/.zshrc
echo 'source ~/Projects/CAMS/.admin-cli.env' >> ~/.bashrc
source ~/.bashrc

# Now use from anywhere:
admin org list
```

---

## 📚 Common Usage Patterns

### Development - Quick Testing
```bash
./dev-admin.sh org create "Test Club"
./dev-admin.sh president assign --org-id 1 --student-email test@local
./dev-admin.sh org list
```

### Staging - Pre-Production Check
```bash
./staging-admin.sh org list
./staging-admin.sh org create "Staging Test"
```

### Batch Operations
```bash
#!/bin/bash
for club in "AI" "Robotics" "Gaming" "Chess"; do
    ./admin.sh org create "$club"
done
./admin.sh org list
```

### Debugging - Check Environment
```bash
# See which database the CLI will use:
docker-compose exec backend env | grep DATABASE_URL
docker-compose -f docker-compose.yml -f docker-compose.staging.yml exec backend_staging env | grep DATABASE_URL
```

---

## 🔍 What Changed: Before vs After

### Before
```bash
# Only worked with local venv
# Had to manually source venv
source .venv/bin/activate
python admin_cli.py org list
```

### After  
```bash
# Works with Docker automatically
# No venv activation needed
./admin.sh org list                    # Dev
./admin.sh --env staging org list     # Staging
./admin.sh --local org list           # Local venv (if needed)

# Or with permanent aliases:
admin org list
admin-staging org list
```

---

## 🎯 Advanced Features

### Container Auto-Start
If your container isn't running, the script automatically starts it:
```
Container 'backend' is not running.
Starting containers...
Running admin CLI in dev environment (backend)...
```

### Environment Switching
Switch default environment in your session:
```bash
admin-switch staging                   # Switch to staging
admin org list                         # Uses staging now
admin-switch dev                       # Back to dev
```

### Staged Deployments
```bash
# Test in dev first
./dev-admin.sh org create "New Club"

# Verify in staging (separate DB)
./staging-admin.sh org list            # Won't show the dev org

# When ready, deploy to production
# (Use SSH to production server, then run admin commands there)
```

---

## 📋 File Summary

| File | Purpose |
|------|---------|
| `admin.sh` | Main entry point with environment selection |
| `dev-admin.sh` | Convenience script for dev |
| `staging-admin.sh` | Convenience script for staging |
| `local-admin.sh` | Convenience script for local venv |
| `.admin-cli.env` | Shell configuration for aliases |
| `docs/ADMIN_CLI_GUIDE.md` | Full documentation (50+ lines) |
| `ADMIN_CLI_QUICK_REF.md` | One-page quick reference |

---

## 🆘 Troubleshooting

### Docker container not found
```bash
# Make sure your compose files are correct
docker-compose ps               # Check dev
docker-compose -f docker-compose.yml -f docker-compose.staging.yml ps  # Check staging

# Start them if stopped
docker-compose up -d
```

### "Python: command not found"
The container might not have the admin_cli.py properly set up. Check:
```bash
docker-compose exec backend ls -la admin_cli.py
```

### Want to use only local venv?
```bash
./admin.sh --local org list
# Or permanently:
source .admin-cli.env
admin-local org list
```

### Can't write to database
Check your DATABASE_URL in container:
```bash
docker-compose exec backend env | grep DATABASE_URL
```

---

## 🎓 What You've Learned

✅ **Multi-environment CLI design** - How to structure tools for dev/staging/prod  
✅ **Docker integration** - Running commands inside containers  
✅ **Shell scripting** - Conditional logic, Docker Compose commands  
✅ **User experience** - Auto-detection, helpful error messages, fast workflows  

This is a professional-grade admin tool that scales from development to production!

---

## 🔗 Quick Links
- [Full Guide](docs/ADMIN_CLI_GUIDE.md)
- [Quick Reference](ADMIN_CLI_QUICK_REF.md)
- [Built-in Help](admin.sh?--help) - `./admin.sh --help`
