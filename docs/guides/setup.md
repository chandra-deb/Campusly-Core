# Project Setup Guide

## Summary

This guide covers setting up the CAMS development environment from scratch.

---

## Prerequisites

| Requirement | Version | Purpose |
|-------------|---------|---------|
| Python | 3.12+ | Runtime |
| uv | Latest | Package manager |
| Git | Any | Version control |
| SQLite | Built-in | Development database |

### Optional

| Tool | Purpose |
|------|---------|
| PostgreSQL | Production database |
| VS Code | Recommended IDE |

---

## Quick Start

```bash
# 1. Clone the repository
git clone https://github.com/chandra-deb/CAMS.git
cd CAMS

# 2. Create virtual environment
uv venv

# 3. Activate virtual environment
source .venv/bin/activate  # Linux/macOS
# or
.venv\Scripts\activate     # Windows

# 4. Install dependencies
uv pip install -e .

# 5. Run database migrations
alembic upgrade head

# 6. Start development server
fastapi dev

# Server starts at http://127.0.0.1:8000
# API docs at http://127.0.0.1:8000/docs
```

---

## Step-by-Step Setup

### 1. Install Python 3.12+

**Linux (Ubuntu/Debian)**:
```bash
sudo apt update
sudo apt install python3.12 python3.12-venv
```

**macOS**:
```bash
brew install python@3.12
```

**Windows**:
Download from [python.org](https://www.python.org/downloads/)

### 2. Install uv

```bash
# Linux/macOS
curl -LsSf https://astral.sh/uv/install.sh | sh

# Or with pip
pip install uv
```

### 3. Clone Repository

```bash
git clone https://github.com/chandra-deb/CAMS.git
cd CAMS
```

### 4. Create Virtual Environment

```bash
uv venv
```

### 5. Activate Virtual Environment

**Linux/macOS**:
```bash
source .venv/bin/activate
```

**Windows (PowerShell)**:
```powershell
.venv\Scripts\Activate.ps1
```

**Windows (cmd)**:
```cmd
.venv\Scripts\activate.bat
```

### 6. Install Dependencies

```bash
uv pip install -e .
```

This installs all dependencies from `pyproject.toml`:
- FastAPI & Uvicorn
- SQLModel (async ORM)
- Alembic (migrations)
- APScheduler (background jobs)
- pytest (testing)

### 7. Environment Configuration

Create a `.env` file (optional for development):

```bash
# .env
DATABASE_URL=sqlite+aiosqlite:///./cams.db
DEBUG=true
```

**Note**: Default configuration works out of the box for development.

### 8. Run Database Migrations

```bash
alembic upgrade head
```

This creates the SQLite database (`cams.db`) with all tables.

### 9. Start Development Server

```bash
fastapi dev
```

Or with more options:
```bash
uvicorn main:app --reload --host 0.0.0.0 --port 8000
```

---

## Verify Installation

### 1. Check API Docs

Open http://127.0.0.1:8000/docs in your browser.

You should see the Swagger UI with all endpoints.

### 2. Register a Test User

```bash
curl -X POST http://localhost:8000/api/auth/register/admin \
  -H "Content-Type: application/json" \
  -d '{"email": "admin@test.com", "password": "Test123", "name": "Test Admin"}'
```

Expected response:
```json
{"message": "Admin registration successful! Please login."}
```

### 3. Test Authentication

```bash
# Base64 encode credentials: admin@test.com:Test123
curl -H "Authorization: Basic YWRtaW5AdGVzdC5jb206VGVzdDEyMw==" \
  http://localhost:8000/api/auth/me
```

Expected response:
```json
{"id": "...", "email": "admin@test.com", "name": "Test Admin", "user_type": "ADMIN", ...}
```

---

## Project Structure

```
CAMS/
├── main.py              # Application entry point
├── pyproject.toml       # Dependencies and project config
├── alembic.ini          # Migration config
├── alembic/             # Database migrations
│   └── versions/        # Migration files
├── app/                 # Application code
│   ├── api/             # HTTP layer
│   ├── core/            # Configuration
│   ├── models/          # Database models
│   ├── schemas/         # Pydantic schemas
│   ├── services/        # Business logic
│   └── exceptions.py    # Custom exceptions
├── docs/                # Documentation
├── tests/               # Test suite
└── .venv/               # Virtual environment (generated)
```

---

## Running Tests

```bash
# Run all tests
pytest

# Run with verbose output
pytest -v

# Run specific test file
pytest tests/api/test_auth.py

# Run with coverage
pytest --cov=app
```

---

## Common Issues

### "Module not found"

Make sure virtual environment is activated:
```bash
source .venv/bin/activate
```

### "Database locked"

SQLite can only handle one write at a time. Stop any other processes using the database.

### "Port already in use"

Another process is using port 8000. Either stop it or use a different port:
```bash
fastapi dev --port 8001
```

### "Permission denied"

On Linux, you may need to make scripts executable:
```bash
chmod +x .venv/bin/activate
```

---

## IDE Setup (VS Code)

### Recommended Extensions

- Python (`ms-python.python`)
- Pylance (`ms-python.vscode-pylance`)
- SQLite Viewer (`qwtel.sqlite-viewer`)

### Workspace Settings

Create `.vscode/settings.json`:
```json
{
  "python.defaultInterpreterPath": ".venv/bin/python",
  "python.analysis.typeCheckingMode": "basic",
  "editor.formatOnSave": true,
  "[python]": {
    "editor.defaultFormatter": "ms-python.black-formatter"
  }
}
```

---

## Database Management

### View Database

```bash
# Using sqlite3
sqlite3 cams.db

# Common commands
.tables          # List tables
.schema users    # Show table schema
SELECT * FROM users;
.quit
```

### Reset Database

```bash
# Delete database file
rm cams.db

# Re-run migrations
alembic upgrade head
```

### Create New Migration

```bash
# After changing models
alembic revision --autogenerate -m "description of changes"
alembic upgrade head
```

---

## Environment Variables

| Variable | Default | Description |
|----------|---------|-------------|
| `DATABASE_URL` | `sqlite+aiosqlite:///./cams.db` | Database connection |
| `DEBUG` | `true` | Enable debug mode |
| `SECRET_KEY` | (generated) | JWT signing key |

---

## Next Steps

1. Read [Development Workflow](./development.md)
2. Explore the [API Documentation](../api/README.md)
3. Understand the [Architecture](../architecture/overview.md)

---

## Related Documentation

- [Development Workflow](./development.md)
- [System Overview](../architecture/overview.md)
- [API Reference](../api/README.md)
