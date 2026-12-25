# Development Workflow

## Summary

This guide covers the day-to-day development practices for working on CAMS.

---

## Development Server

### Start Server

```bash
# FastAPI dev mode (auto-reload)
fastapi dev

# Or with uvicorn directly
uvicorn main:app --reload --host 0.0.0.0 --port 8000
```

### Access Points

| URL | Description |
|-----|-------------|
| http://localhost:8000 | Root endpoint |
| http://localhost:8000/docs | Swagger UI |
| http://localhost:8000/redoc | ReDoc UI |
| http://localhost:8000/openapi.json | OpenAPI spec |

---

## Code Organization

### Where to Put Code

| Type | Location | Example |
|------|----------|---------|
| Database model | `app/models/` | `activity.py` |
| Pydantic schema | `app/schemas/` | `activity.py` |
| Business logic | `app/services/` | `activity_service.py` |
| HTTP endpoint | `app/api/endpoints/` | `activities.py` |
| Auth dependency | `app/api/dependencies/` | `auth.py` |
| Custom exception | `app/exceptions.py` | `NotFoundError` |

### Naming Conventions

| Type | Convention | Example |
|------|------------|---------|
| Model class | PascalCase | `ActivitySession` |
| Service function | snake_case | `create_activity` |
| Schema class | PascalCase + suffix | `ActivityCreateRequest` |
| Endpoint function | snake_case | `get_activity` |
| Table name | snake_case plural | `activity_sessions` |

---

## Adding a New Feature

### 1. Define the Model

```python
# app/models/new_feature.py
from sqlmodel import SQLModel, Field

class NewFeature(SQLModel, table=True):
    __tablename__ = "new_features"
    
    id: int | None = Field(default=None, primary_key=True)
    name: str = Field(max_length=100)
    # ... fields
```

### 2. Create Migration

```bash
alembic revision --autogenerate -m "add new_features table"
alembic upgrade head
```

### 3. Define Schemas

```python
# app/schemas/new_feature.py
from pydantic import BaseModel

class NewFeatureCreate(BaseModel):
    name: str

class NewFeatureResponse(BaseModel):
    id: int
    name: str
```

### 4. Implement Service

```python
# app/services/new_feature_service.py
from app.models.new_feature import NewFeature
from app.schemas.new_feature import NewFeatureCreate
from app.exceptions import NotFoundError

class NewFeatureService:
    @staticmethod
    async def create(session, request: NewFeatureCreate) -> NewFeature:
        feature = NewFeature(**request.model_dump())
        session.add(feature)
        await session.commit()
        await session.refresh(feature)
        return feature
    
    @staticmethod
    async def get_by_id(session, id: int) -> NewFeature:
        feature = await session.get(NewFeature, id)
        if not feature:
            raise NotFoundError(f"Feature {id} not found")
        return feature
```

### 5. Create Endpoints

```python
# app/api/endpoints/new_feature.py
from fastapi import APIRouter, Depends, status
from typing import Annotated
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.database import get_session
from app.schemas.new_feature import NewFeatureCreate, NewFeatureResponse
from app.services.new_feature_service import NewFeatureService

router = APIRouter()

@router.post("", response_model=NewFeatureResponse, status_code=status.HTTP_201_CREATED)
async def create_feature(
    request: NewFeatureCreate,
    session: Annotated[AsyncSession, Depends(get_session)]
):
    return await NewFeatureService.create(session, request)

@router.get("/{id}", response_model=NewFeatureResponse)
async def get_feature(
    id: int,
    session: Annotated[AsyncSession, Depends(get_session)]
):
    return await NewFeatureService.get_by_id(session, id)
```

### 6. Register Router

```python
# app/api/routes.py
from app.api.endpoints import new_feature

api_router.include_router(
    new_feature.router,
    prefix="/new-features",
    tags=["New Feature"]
)
```

### 7. Write Tests

```python
# tests/api/test_new_feature.py
import pytest
from httpx import AsyncClient

@pytest.mark.asyncio
async def test_create_feature(client: AsyncClient, admin_auth_header):
    response = await client.post(
        "/api/new-features",
        headers=admin_auth_header,
        json={"name": "Test Feature"}
    )
    assert response.status_code == 201
    assert response.json()["name"] == "Test Feature"
```

---

## Testing

Start Docker, then install the locked dependencies. Tests create and remove a
disposable PostgreSQL 15 database and use FakeRedis; no application `.env` is
required. See the [testing guide](./testing.md) for isolation details and CI.

### Run All Tests

```bash
uv sync --locked
uv run --locked python -m pytest
```

### Run Specific Tests

```bash
# Single file
uv run --locked python -m pytest tests/test_smoke.py

# Single test
uv run --locked python -m pytest tests/test_smoke.py::test_authenticated_request_works

# Pattern matching
uv run --locked python -m pytest -k "test_register"
```

### Test with Verbose Output

```bash
uv run --locked python -m pytest -v
```

### Test with Coverage

```bash
uv run --locked python -m pytest --cov=app --cov-branch --cov-report=html:test-results/htmlcov
# Open test-results/htmlcov/index.html
```

### Test Configuration

Tests use a separate database and fixtures defined in `tests/conftest.py`.

---

## Database Operations

### Check Current Migration

```bash
alembic current
```

### Create New Migration

```bash
alembic revision --autogenerate -m "description"
```

### Apply Migrations

```bash
alembic upgrade head
```

### Rollback Migration

```bash
alembic downgrade -1
```

### View Database

```bash
sqlite3 cams.db
.tables
.schema activities
SELECT * FROM activities LIMIT 5;
.quit
```

### Reset Database

```bash
rm cams.db
alembic upgrade head
```

---

## Code Patterns

### Service Layer Pattern

```python
# ✅ Good - Service handles business logic
class ActivityService:
    @staticmethod
    async def publish(session, activity_id: int) -> Activity:
        activity = await session.get(Activity, activity_id)
        if not activity:
            raise NotFoundError("Activity not found")
        
        if activity.status != ActivityStatus.DRAFT:
            raise ValidationError("Can only publish DRAFT activities")
        
        if not activity.sessions:
            raise ValidationError("Activity needs at least one session")
        
        activity.status = ActivityStatus.PUBLISHED
        activity.published_at = datetime.utcnow()
        await session.commit()
        return activity
```

### Endpoint Pattern

```python
# ✅ Good - Thin endpoint
@router.patch("/{activity_id}/publish")
async def publish_activity(
    activity_id: int,
    verifier: Annotated[ActivityPermissionVerifier, Depends(get_activity_verifier)],
    session: Annotated[AsyncSession, Depends(get_session)]
):
    await verifier.verify_modification_permission(activity_id)
    return await ActivityService.publish(session, activity_id)
```

### Exception Pattern

```python
# In service - raise custom exception
if not resource:
    raise NotFoundError("Resource not found")

# Exception handler converts to HTTP response automatically
```

---

## Debugging

### Enable SQL Logging

```python
# app/core/database.py
engine = create_async_engine(
    DATABASE_URL,
    echo=True  # Logs all SQL queries
)
```

### Print Debug Info

```python
import logging
logging.basicConfig(level=logging.DEBUG)
```

### Interactive Debugging

```python
# Add breakpoint
import pdb; pdb.set_trace()

# Or use VS Code debugger with launch.json
```

---

## API Testing with curl

### Register User

```bash
curl -X POST http://localhost:8000/api/auth/register \
  -H "Content-Type: application/json" \
  -d '{
    "email": "test@test.com",
    "password": "Test123",
    "name": "Test User",
    "student_id": "2024001",
    "department": "CS",
    "year": 1
  }'
```

### Authenticated Request

```bash
# Encode credentials: test@test.com:Test123
curl -H "Authorization: Basic dGVzdEB0ZXN0LmNvbTpUZXN0MTIz" \
  http://localhost:8000/api/auth/me
```

### Create Activity

```bash
curl -X POST http://localhost:8000/api/activities \
  -H "Authorization: Basic <credentials>" \
  -H "Content-Type: application/json" \
  -d '{
    "org_id": 1,
    "title": "Test Activity",
    "start_date": "2024-03-01T09:00:00Z",
    "end_date": "2024-03-01T17:00:00Z"
  }'
```

---

## Git Workflow

Start task branches from the `development` integration branch, and merge them back after verification. `main` and `staging` remain release deployment branches.

### Branch Naming

```
feature/add-certificates
bugfix/registration-conflict
refactor/activity-service
docs/api-documentation
```

### Commit Messages

```
feat: add certificate generation endpoint
fix: handle duplicate registration error
refactor: extract permission verification
docs: update API reference
test: add registration service tests
```

### Before Committing

```bash
# Run tests
pytest

# Check for errors
python -m py_compile app/services/activity_service.py

# Format code (if using black)
black app/
```

---

## Useful Commands

```bash
# Start dev server
fastapi dev

# Run tests
pytest -v

# Create migration
alembic revision --autogenerate -m "message"

# Apply migration
alembic upgrade head

# View SQL logs
# Set echo=True in database.py

# Generate requirements.txt
uv pip compile pyproject.toml -o requirements.txt
```

---

## Related Documentation

- [Project Setup](./setup.md)
- [API Design Principles](../architecture/api-design.md)
- [System Overview](../architecture/overview.md)
