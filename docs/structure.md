# Project Structure Documentation

## 📁 Folder Organization

This document explains the purpose of each folder and file in the CAMS project.

## Root Level

### `app/`
Main application package containing all backend code.

### `docs/`
Project documentation including database design, API specs, and development notes.

### `migrations/`
Database migration files managed by Alembic.

### `tests/`
Unit and integration tests.

### Configuration Files
- `.env` - Environment variables (DO NOT commit to git)
- `.env.example` - Template for environment variables
- `pyproject.toml` - Project metadata and dependencies
- `main.py` - Development server entry point

---

## `app/` Package Structure

### `app/core/`
**Purpose**: Core application configuration and utilities

- `config.py` - Application settings loaded from environment variables
- `database.py` - Database engine, session management, initialization
- `security.py` - JWT token handling and password hashing

**When to use**: These are application-wide utilities. Import from here when you need config, database sessions, or security functions.

---

### `app/models/`
**Purpose**: SQLModel database models (tables)

**What goes here**: 
- Database table definitions
- Relationships between tables
- Database-level validations

**Example**:
```python
# app/models/user.py
from sqlmodel import SQLModel, Field

class User(SQLModel, table=True):
    id: str = Field(primary_key=True)
    email: str = Field(unique=True, index=True)
    password_hash: str
```

**Key concept**: Models represent the DATABASE structure. They map directly to tables.

---

### `app/schemas/`
**Purpose**: Pydantic schemas for request/response validation

**What goes here**:
- API request bodies
- API response structures
- Data validation rules

**Example**:
```python
# app/schemas/user.py
from pydantic import BaseModel, EmailStr

class UserCreate(BaseModel):
    email: EmailStr
    password: str
    name: str

class UserResponse(BaseModel):
    id: str
    email: str
    name: str
    # Note: NO password_hash in response
```

**Key concept**: Schemas are for API INPUT/OUTPUT, not database storage.

**Why separate from models?**
- Don't expose internal database structure to API
- Different validation rules for create vs update
- Security: never send password_hash to client

---

### `app/api/`
**Purpose**: API routing and endpoint definitions

#### `app/api/endpoints/`
Individual API endpoint modules.

**Structure**:
```
endpoints/
├── auth.py          # /api/auth/* - login, register, refresh
├── users.py         # /api/users/* - user management
├── organizations.py # /api/organizations/* - org CRUD
├── activities.py    # /api/activities/* - activity management
└── attendance.py    # /api/attendance/* - attendance tracking
```

**Example**:
```python
# app/api/endpoints/auth.py
from fastapi import APIRouter, Depends

router = APIRouter()

@router.post("/login")
async def login(credentials: LoginSchema):
    # Login logic here
    pass
```

#### `app/api/dependencies/`
Reusable dependency injection functions.

**What goes here**:
- Authentication checks
- Permission verification
- Common validations

**Example**:
```python
# app/api/dependencies/auth.py
async def get_current_user(token: str = Depends(oauth2_scheme)):
    payload = verify_token(token)
    return payload

async def require_admin(user = Depends(get_current_user)):
    if user["user_type"] != "ADMIN":
        raise HTTPException(403)
    return user
```

**Usage in endpoints**:
```python
@router.get("/admin/dashboard")
async def admin_dashboard(user = Depends(require_admin)):
    # Only admins can access this
    pass
```

#### `app/api/routes.py`
Aggregates all endpoint routers into one main router.

---

### `app/services/`
**Purpose**: Business logic layer

**What goes here**:
- Complex business operations
- Multi-step processes
- Database transaction logic

**Example**:
```python
# app/services/activity.py
async def create_activity_with_sessions(
    activity_data: dict,
    sessions_data: list,
    session: AsyncSession
):
    # 1. Create activity
    # 2. Create sessions
    # 3. Create stamp rules
    # 4. Commit transaction
    pass
```

**Why separate from endpoints?**
- Reusability: Same logic used in API and CLI
- Testability: Easier to unit test
- Clarity: Endpoints handle HTTP, services handle business logic

**Rule of thumb**: If logic is more than 10 lines, move it to a service.

---

### `app/utils/`
**Purpose**: Helper functions and utilities

**What goes here**:
- QR code generation
- Email sending
- File handling
- Date/time helpers
- Formatting functions

**Example**:
```python
# app/utils/qr.py
def generate_qr_code(data: str) -> bytes:
    # Generate QR code image
    pass
```

---

### `app/web/`
**Purpose**: HTML templates and web routes (Jinja2)

**Structure**:
```
web/
├── templates/
│   ├── base.html
│   ├── login.html
│   ├── dashboard.html
│   └── activity_list.html
└── routes.py  # Web page routes (returns HTML)
```

---

## Separation of Concerns

### Request Flow Example

```
1. HTTP Request comes in
   ↓
2. app/api/endpoints/activities.py
   - Validates request (Pydantic schema)
   - Checks authentication (dependency)
   ↓
3. app/services/activity_service.py
   - Business logic
   - Database operations
   ↓
4. app/models/activity.py
   - Database model operations
   ↓
5. Response goes out
   - Formatted by Pydantic schema
```

### Example: Creating an Activity

**Endpoint** (`app/api/endpoints/activities.py`):
```python
@router.post("/")
async def create_activity(
    activity: ActivityCreate,  # Schema validates input
    user = Depends(require_president),  # Check permissions
    session: AsyncSession = Depends(get_session)
):
    # Call service layer
    new_activity = await activity_service.create(activity, user, session)
    return ActivityResponse.from_orm(new_activity)
```

**Service** (`app/services/activity_service.py`):
```python
async def create(
    data: ActivityCreate,
    user: dict,
    session: AsyncSession
) -> Activity:
    # Business logic
    activity = Activity(
        org_id=data.org_id,
        title=data.title,
        status="DRAFT"
    )
    session.add(activity)
    await session.commit()
    return activity
```

**Model** (`app/models/activity.py`):
```python
class Activity(SQLModel, table=True):
    id: str = Field(primary_key=True)
    org_id: str = Field(foreign_key="organizations.id")
    title: str
    status: str
```

**Schema** (`app/schemas/activity.py`):
```python
class ActivityCreate(BaseModel):
    org_id: str
    title: str
    description: str

class ActivityResponse(BaseModel):
    id: str
    title: str
    status: str
    # No internal fields exposed
```

---

## Best Practices

### 1. Naming Conventions
- Models: Singular, PascalCase (`User`, `Activity`)
- Files: Snake_case (`user_service.py`, `auth_utils.py`)
- Functions: Snake_case (`create_activity`, `verify_password`)

### 2. Import Organization
```python
# Standard library
from datetime import datetime
from typing import Optional

# Third-party
from fastapi import APIRouter, Depends
from sqlmodel import Field, SQLModel

# Local
from app.core.config import settings
from app.models.user import User
```

### 3. File Size
- Keep files under 300 lines
- If bigger, split into multiple files
- One class/router per file is fine

### 4. Documentation
- Every function should have a docstring
- Complex logic needs inline comments
- Update this doc when structure changes

---

## Next Steps for Development

As you build, you'll create:

1. **Models** - Define database tables
2. **Schemas** - Define API contracts
3. **Services** - Implement business logic
4. **Endpoints** - Create API routes
5. **Dependencies** - Add auth/permission checks
6. **Tests** - Verify everything works

Follow this order for each feature! 🚀
