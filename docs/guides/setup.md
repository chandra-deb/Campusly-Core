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
| PostgreSQL | 15+ recommended | Primary application database |
| Redis | 7+ recommended | Registration pipeline and auth code storage |

### Optional

| Tool | Purpose |
|------|---------|
| VS Code | Recommended IDE |
| SendCloud or Resend account | Transactional email delivery |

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

# 5. Create environment file
cp .env.example .env

# 6. Run database migrations
alembic upgrade head

# 7. Start development server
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
- Redis client
- Resend SDK
- pytest (testing)

### 7. Environment Configuration

Create a `.env` file from the example template:

```bash
cp .env.example .env
```

Minimum development settings to review:

```bash
# .env
ENVIRONMENT=local
DEBUG=True

# Database / Redis
POSTGRES_HOST=localhost
POSTGRES_PORT=5432
POSTGRES_DB=camps_db
POSTGRES_USER=chandra
POSTGRES_PASSWORD=unknown
REDIS_HOST=localhost
REDIS_PORT=6379

# Auth
SECRET_KEY=change_me

# Email provider
EMAIL_PROVIDER=sendcloud
SENDCLOUD_API_USER=
SENDCLOUD_API_KEY=
SENDCLOUD_FROM_EMAIL=noreply@yourdomain.com
SENDCLOUD_FROM_NAME=Campusly

# Or use Resend instead
RESEND_API_KEY=
RESEND_FROM_EMAIL=onboarding@resend.dev
RESEND_DAILY_LIMIT=99

# Optional SMTP overflow (used automatically when EMAIL_PROVIDER=resend and
# SMTP credentials are configured, or set EMAIL_PROVIDER=smtp directly)
SMTP_HOST=smtp.exmail.qq.com
SMTP_PORT=465
SMTP_USER=
SMTP_PASSWORD=
SMTP_FROM_EMAIL=
SMTP_FROM_NAME=Campusly

# Optional branded email header logo (defaults to
# FRONTEND_BASE_URL/static/icon-192.png)
EMAIL_LOGO_URL=
```

Notes:
- If email credentials are empty, the app logs email content instead of sending it.
- `EMAIL_PROVIDER` supports `sendcloud`, `resend` and `smtp`.
- With `EMAIL_PROVIDER=resend` and SMTP credentials configured, Resend is used
  until `RESEND_DAILY_LIMIT` sends today (UTC), then SMTP takes over for the
  rest of the day. A Resend rate-limit response also switches to SMTP
  immediately. The Resend count is shared across workers in Redis; SMTP sends
  are not capped.
- Verification codes expire after 24 hours.
- Password reset codes expire after 1 hour.

### 8. Run Database Migrations

```bash
alembic upgrade head
```

This applies schema changes, including the `users.email_verified` column used by the verification flow.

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

Public registration creates students only. Administrator creation through
`/api/auth/register/admin` requires an existing active administrator's bearer
token; there is no public bootstrap exception. Provision the first trusted admin
out of band through an operator-controlled database workflow.

```bash
curl -X POST http://localhost:8000/api/auth/register \
  -H "Content-Type: application/json" \
  -d '{"email": "test-student@nuist.edu.cn", "password": "Test1234", "name": "Test Student", "student_id": "TEST-001", "department": "CST", "year": 1}'
```

With the default temporary-login settings, the response is:
```json
{"message": "Registration successful! Your account is currently unverified, but login is allowed temporarily."}
```

Use your configured `UNIVERSITY_EMAIL_DOMAIN` if different. If email verification
is required for login, verify the student email before the next step.

### 3. Test Authentication

```bash
# Login and capture tokens
curl -X POST http://localhost:8000/api/auth/login \
  -H "Content-Type: application/json" \
  -d '{"email": "test-student@nuist.edu.cn", "password": "Test1234"}'
```

Expected response:
```json
{"access_token": "...", "refresh_token": "...", "token_type": "bearer"}
```

Then call the profile endpoint with the access token:

```bash
curl -H "Authorization: Bearer <access_token>" \
  http://localhost:8000/api/auth/me
```

### 4. Test Email Delivery

Use the helper script to validate the configured email provider:

```bash
python scripts/test_sendcloud.py --to your_email@example.com
```

The script routes through the shared email service, so it works with SendCloud, Resend (plus its configured SMTP overflow) or SMTP based on `EMAIL_PROVIDER`.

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

Check that PostgreSQL is running and that your database credentials in `.env` are correct.

### "Redis connection error"

Make sure Redis is running and reachable using `REDIS_HOST` and `REDIS_PORT`.

Email verification, password reset, and parts of registration depend on Redis.

### "Emails are not arriving"

- Verify `EMAIL_PROVIDER` is set correctly.
- Confirm the matching provider credentials are present in `.env`.
- If using Resend with SMTP overflow, confirm `SMTP_USER`, `SMTP_PASSWORD` and the sender address are set; check logs for the Resend daily limit or SMTP error.
- If credentials are intentionally empty in local development, check the server logs for the generated verification or reset email content.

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
- PostgreSQL (`ms-ossdata.vscode-postgresql`)
- Redis for VS Code (`cweijan.vscode-redis-client`)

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
# Using psql
psql -h localhost -U chandra -d camps_db

# Common commands
\dt                -- list tables
\d users           -- show table schema
SELECT * FROM users LIMIT 10;
\q                 -- quit
```

### Reset Database

```bash
# Recreate schema from migrations
dropdb camps_db
createdb camps_db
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
| `POSTGRES_HOST` | `localhost` | PostgreSQL host |
| `POSTGRES_PORT` | `5432` | PostgreSQL port |
| `POSTGRES_DB` | `camps_db` | PostgreSQL database name |
| `POSTGRES_USER` | `chandra` | PostgreSQL username |
| `REDIS_HOST` | `localhost` | Redis host |
| `REDIS_PORT` | `6379` | Redis port |
| `DEBUG` | `true` | Enable debug mode |
| `SECRET_KEY` | project default | JWT signing key |
| `EMAIL_PROVIDER` | `sendcloud` | Active transactional email provider (`sendcloud`, `resend`, `smtp`) |
| `RESEND_DAILY_LIMIT` | `99` | Resend sends per UTC day before SMTP overflow (when SMTP is configured) |
| `SMTP_HOST` | `smtp.exmail.qq.com` | SMTP server for direct SMTP or Resend overflow |
| `SMTP_PORT` | `465` | SMTP_SSL port |
| `SMTP_USER` / `SMTP_PASSWORD` | empty | SMTP mailbox login (client-specific password) |
| `SMTP_FROM_EMAIL` | `SMTP_USER` | Sender address/alias; `SMTP_FROM_NAME` sets the display name |
| `EMAIL_LOGO_URL` | `FRONTEND_BASE_URL/static/icon-192.png` | Logo image used in branded transactional emails |
| `EMAIL_VERIFICATION_EXPIRE_HOURS` | `24` | Verification code TTL |
| `PASSWORD_RESET_EXPIRE_HOURS` | `1` | Password reset code TTL |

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
