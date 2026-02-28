# CAMS Admin CLI - Quick Reference Card

## 🚀 Getting Started (30 seconds)

### Option A: Direct Commands
```bash
./admin.sh org list                                    # Dev
./admin.sh --env staging org list                     # Staging
./admin.sh --local org list                           # Local venv
```

### Option B: Convenience Scripts (Faster)
```bash
./dev-admin.sh org list                               # Same as above
./staging-admin.sh org list                           # Same as above
./local-admin.sh org list                             # Same as above
```

### Option C: Shell Aliases (Fastest - Setup Once)
```bash
# Setup (do once):
source .admin-cli.env >> ~/.bashrc  # or ~/.zshrc
source ~/.bashrc

# Then use:
admin org list                       # Dev
admin-staging org list               # Staging
admin-local org list                 # Local venv
```

---

## 📋 Common Commands

### Organizations
```bash
admin org list                       # List all orgs
admin org create "Club Name"         # Create new org
admin org get --id 1                 # Get details
```

### Presidents
```bash
admin president list                 # List all presidents
admin president assign --org-id 1 --student-email jane@uni.edu
admin president get --id 1           # Get details
```

### Switching Environments
```bash
admin-switch staging                 # Make staging default
admin org list                       # Now uses staging
admin-switch dev                     # Back to dev
```

---

## 🎯 Workflow Examples

### Creating an Organization in Staging
```bash
./staging-admin.sh org create "AI Research Club"
./staging-admin.sh president assign --org-id 1 --student-email john@uni.edu
./staging-admin.sh org list
```

### Comparing Dev vs Staging
```bash
./dev-admin.sh org list              # Check dev
./staging-admin.sh org list          # Check staging (different DB)
```

### Batch Operations
```bash
for club in "AI Club" "Robotics" "Gaming"; do
    admin org create "$club"
done

admin president list
```

---

## 🐳 Docker Requirements

- ✅ Docker installed
- ✅ Docker Compose installed
- ✅ Containers built: `docker-compose build`
- ✅ Containers running: `docker-compose up -d`

Check status:
```bash
docker-compose ps          # Dev containers
docker-compose -f docker-compose.yml -f docker-compose.staging.yml ps  # Staging
```

---

## 🔧 Troubleshooting

| Problem | Solution |
|---------|----------|
| Permission denied | `chmod +x admin.sh` |
| Container not running | Script auto-starts it |
| "No such file or directory" | Check path: `./admin.sh` |
| Venv not found (--local) | Create: `python -m venv .venv` |
| Command not found | Source the env: `source .admin-cli.env` |

---

## 📚 Documentation
See [docs/ADMIN_CLI_GUIDE.md](docs/ADMIN_CLI_GUIDE.md) for complete documentation.

