# Campus Activity Management System (CAMS)

A comprehensive FastAPI-based system for managing university student activities, attendance tracking, and participation certification.

## 📋 Project Overview

CAMS digitizes the entire university activity management process, replacing paper-based systems with a modern, efficient solution.

### Key Features
- 🎓 **Multi-role Access**: Admin, President, and Student roles
- 📅 **Activity Management**: Multi-day activities with flexible attendance rules
- ✅ **QR-based Attendance**: Anti-cheating multi-window attendance tracking
- 🏆 **Stamp System**: Configurable achievement stamps based on participation
- 📜 **Certificates**: Automated and manual certificate issuance
- 📊 **Analytics**: Comprehensive participation tracking and reporting

## 🏗️ Project Structure

```
CAMS/
├── app/
│   ├── api/
│   │   ├── dependencies/     # Dependency injection (auth, permissions)
│   │   ├── endpoints/        # API route handlers
│   │   │   ├── auth.py
│   │   │   ├── users.py
│   │   │   ├── organizations.py
│   │   │   ├── activities.py
│   │   │   └── attendance.py
│   │   └── routes.py        # Main router aggregator
│   ├── core/
│   │   ├── config.py        # Application configuration
│   │   ├── database.py      # Database connection & session
│   │   └── security.py      # JWT & password utilities
│   ├── models/              # SQLModel database models
│   │   ├── user.py
│   │   ├── student.py
│   │   ├── organization.py
│   │   ├── activity.py
│   │   ├── attendance.py
│   │   ├── stamp.py
│   │   └── certificate.py
│   ├── schemas/             # Pydantic schemas (request/response)
│   ├── services/            # Business logic layer
│   ├── utils/               # Helper functions
│   ├── web/                 # HTML templates (Jinja2)
│   └── main.py             # FastAPI application
├── docs/                    # Documentation
│   ├── ddesign_v2.md       # Database design
│   └── api_docs.md         # API documentation
├── migrations/              # Database migrations (Alembic)
├── tests/                   # Unit and integration tests
├── .env                     # Environment variables (create from .env.example)
├── .env.example            # Example environment variables
├── main.py                 # Development server entry point
└── pyproject.toml          # Project dependencies
```

## 🚀 Getting Started

### Prerequisites
- Python 3.12+
- PostgreSQL 14+
- Git

### Installation

1. **Clone the repository**
   ```bash
   git clone <your-repo-url>
   cd CAMS
   ```

2. **Create virtual environment**
   ```bash
   python -m venv .venv
   source .venv/bin/activate  # On Windows: .venv\Scripts\activate
   ```

3. **Install dependencies**
   ```bash
   pip install -e .
   ```

4. **Set up environment variables**
   ```bash
   cp .env.example .env
   # Edit .env with your database credentials and secret keys
   ```

5. **Set up database**
   ```bash
   # Create PostgreSQL database
   createdb cams_db
   
   # Run migrations (when available)
   alembic upgrade head
   ```

6. **Run the development server**
   ```bash
   python main.py
   ```

7. **Access the application**
   - API: http://localhost:8000
   - API Docs (Swagger): http://localhost:8000/docs
   - Alternative Docs (ReDoc): http://localhost:8000/redoc

## 🔐 Authentication

The system uses JWT (JSON Web Tokens) for authentication.

### Token Flow
1. User logs in with credentials
2. Server returns access token (15 min) + refresh token (7 days)
3. Client includes access token in Authorization header
4. When access token expires, use refresh token to get new access token

### Example Usage
```bash
# Login
curl -X POST http://localhost:8000/api/auth/login \
  -H "Content-Type: application/json" \
  -d '{"email": "student@university.edu", "password": "password123"}'

# Use access token
curl http://localhost:8000/api/activities \
  -H "Authorization: Bearer <access_token>"
```

## 📊 Database Design

See [docs/ddesign_v2.md](docs/ddesign_v2.md) for complete database schema and relationships.

### Key Entities
- **Users**: Authentication and base user info
- **Students**: Student-specific data
- **Organizations**: Student organizations
- **Activities**: Events and programs
- **Activity Sessions**: Multi-day activity days
- **Attendance Windows**: QR code time windows
- **Stamps**: Achievement tracking
- **Certificates**: Participation certificates

## 🎯 User Roles

### Admin (University Head)
- Manage organizations
- Assign presidents
- View analytics
- Export reports

### President (Student + Elevated Permissions)
- Create and manage activities
- Set up attendance rules
- Generate QR codes
- Issue certificates
- View attendance data

### Student
- Register for activities
- Scan QR codes for attendance
- View participation history
- Earn stamps and certificates

## 🛠️ Development

### Running Tests
```bash
uv sync --locked
uv run --locked python -m pytest
```

Start Docker first. Database tests automatically create and remove a disposable
PostgreSQL 15 container; Redis is simulated in memory. No application `.env` is
needed. See the [testing guide](docs/guides/testing.md) for coverage reports,
CI, and running against a dedicated PostgreSQL server without Docker.

### Code Style
```bash
# Format code
black app/

# Lint code
ruff check app/
```

### Database Migrations
```bash
# Create a new migration
alembic revision --autogenerate -m "Description"

# Apply migrations
alembic upgrade head

# Rollback migration
alembic downgrade -1
```

## 📝 API Documentation

Interactive API documentation is available at:
- Swagger UI: http://localhost:8000/docs
- ReDoc: http://localhost:8000/redoc

## 🗺️ Development Roadmap

### Phase 1: Setup ✅
- [x] Project structure
- [x] Configuration management
- [x] Database connection

### Phase 2: Database Design ✅
- [x] ERD design
- [x] Business rules documentation

### Phase 3: Authentication (In Progress)
- [ ] User registration
- [ ] Login/logout
- [ ] JWT implementation
- [ ] Permission system

### Phase 4: Core Features
- [ ] Organization management
- [ ] Activity CRUD
- [ ] Registration system
- [ ] Attendance tracking
- [ ] Stamp engine
- [ ] Certificate generation

### Phase 5: Admin Features
- [ ] Analytics dashboard
- [ ] Reports
- [ ] Data export

### Phase 6: Frontend
- [ ] HTML templates
- [ ] Student portal
- [ ] President panel
- [ ] Admin dashboard

## 🤝 Contributing

This is a learning project. Contributions and suggestions are welcome!

## 📄 License

[Your License Here]

## 👤 Author

Built as a real-world learning project to master backend development.

---

**Note**: This project is under active development. The database and API may change as features are implemented.
