# CAMS Admin CLI Guide

## 📋 Quick Reference

The Admin CLI is an internal tool for performing administrative operations without going through the API layer.

## 🚀 Installation

```bash
# Install dependencies
pip install typer rich

# Or install all requirements
pip install -r requirements.txt
```

## 📖 Usage

### General Help

```bash
# Show all available commands
python admin_cli.py --help

# Show organization commands
python admin_cli.py org --help

# Show president commands
python admin_cli.py president --help
```

---

## 🏢 Organization Commands

### Create Organization

```bash
python admin_cli.py org create "Tech Club"
python admin_cli.py org create "Drama Society" --description "University drama and theater club"
```

### List Organizations

```bash
# List active organizations
python admin_cli.py org list

# List all (including inactive)
python admin_cli.py org list --all
```

### Show Organization Details

```bash
python admin_cli.py org show 1
```

### Update Organization

```bash
python admin_cli.py org update 1 --name "New Name"
python admin_cli.py org update 1 --description "New description"
python admin_cli.py org update 1 --name "Tech Society" --description "Updated desc"
```

### Activate/Deactivate Organization

```bash
python admin_cli.py org deactivate 1
python admin_cli.py org activate 1
```

---

## 👤 President Commands

### Assign President

```bash
python admin_cli.py president assign --org-id 1 --student-email jane@university.edu
```

### Remove President

```bash
python admin_cli.py president remove --org-id 1
```

### List All Presidents

```bash
python admin_cli.py president list
```

### Show President Info

```bash
python admin_cli.py president show 1
```

---

## 🔧 How It Works

### Architecture

```
CLI Tool
   ↓
app/cli/utils.py (DB session + system admin)
   ↓
app/services/* (Business logic)
   ↓
app/models/* (Database models)
   ↓
Database (Supabase)
```

### System Admin User

On first run, the CLI automatically creates a system admin user:
- **Email**: `system@cli.internal`
- **Name**: `CLI System Admin`
- **Purpose**: Used for audit trails (created_by, assigned_by fields)

This ensures all operations have proper audit tracking.

---

## 💡 Examples

### Complete Workflow

```bash
# 1. Create organizations
python admin_cli.py org create "Tech Club"
python admin_cli.py org create "Drama Society"
python admin_cli.py org create "Sports Committee"

# 2. List organizations
python admin_cli.py org list

# 3. Show details
python admin_cli.py org show 1

# 4. Assign president (assuming student exists)
python admin_cli.py president assign --org-id 1 --student-email jane@university.edu

# 5. List all presidents
python admin_cli.py president list

# 6. Show specific president
python admin_cli.py president show 1
```

---

## ⚠️ Important Notes

1. **Direct Database Access**: This tool bypasses the API layer. Use with caution.

2. **No Authentication**: Anyone who can run this script has admin access. Protect access to this file.

3. **Students Must Exist**: Before assigning a president, ensure the student user exists in the database.

4. **Async Operations**: All database operations are async for consistency with the main application.

5. **Error Handling**: The CLI provides clear error messages for common issues.

---

## 🎨 Output Features

- ✅ Color-coded messages (green for success, red for errors, yellow for warnings)
- 📊 Beautiful tables for list commands
- 🔍 Detailed output for show commands
- 💬 Helpful error messages

---

## 🐛 Troubleshooting

### Module Not Found

```bash
# Make sure you're in the project root
cd /home/chandra/Documents/CAMS

# Install dependencies
pip install -r requirements.txt
```

### Database Connection Issues

Make sure your `.env` file is properly configured with `DATABASE_URL`.

### Import Errors

If you get import errors, ensure the `PYTHONPATH` includes the project root:

```bash
export PYTHONPATH="${PYTHONPATH}:/home/chandra/Documents/CAMS"
python admin_cli.py --help
```

---

## 📝 Future Enhancements

Potential additions:
- User management commands (create students, admins)
- Activity management
- Batch import from CSV
- Statistics/reports
- Interactive menu mode
- Export commands

---

## 🔐 Security

**Important**: This tool should ONLY be used in trusted environments:
- ✅ Development machines
- ✅ Secure admin servers
- ❌ Never expose to public access
- ❌ Never run from untrusted scripts

The tool has direct database access and bypasses all API security checks.
