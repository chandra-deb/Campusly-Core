# API Design Principles

## Summary

CAMS follows REST conventions with FastAPI best practices. This document outlines the URL patterns, request/response conventions, and error handling strategies used throughout the API.

---

## Base URL

```
/api
```

All API routes are prefixed with `/api`.

---

## URL Design Patterns

### Resource Routes

| Pattern | HTTP Method | Description |
|---------|-------------|-------------|
| `/resources` | GET | List resources |
| `/resources` | POST | Create resource |
| `/resources/{id}` | GET | Get single resource |
| `/resources/{id}` | PATCH | Update resource |
| `/resources/{id}` | DELETE | Delete resource |

### Nested Resources

| Pattern | Description |
|---------|-------------|
| `/organizations/{org_id}/activities` | Create activity under org |
| `/activities/{id}/sessions` | Add session to activity |
| `/activities/{id}/stamp-rules` | Add stamp rule to activity |
| `/sessions/{id}/windows` | Create attendance window |

### Actions (State Changes)

| Pattern | Description |
|---------|-------------|
| `/activities/{id}/publish` | Publish activity (PATCH) |
| `/activities/{id}/register` | Register for activity (POST) |
| `/activities/{id}/withdraw` | Withdraw registration (POST) |
| `/windows/{id}/close` | Close attendance window (POST) |

### Current User Resources

| Pattern | Description |
|---------|-------------|
| `/me/registrations` | Current student's registrations |
| `/auth/me` | Current user profile |

---

## Route Path Conventions

### ✅ Use Empty String for Collection Routes

```python
# ✅ Correct - collection routes use ""
@router.get("")
async def list_activities():
    ...

@router.post("")
async def create_activity():
    ...

# ✅ Correct - item routes use "/{id}"
@router.get("/{activity_id}")
async def get_activity():
    ...
```

### ❌ Don't Mix `""` and `"/"`

```python
# ❌ Wrong - inconsistent paths
@router.get("/")      # Matches /activities/
async def list_activities():
    ...

@router.post("")      # Matches /activities
async def create_activity():
    ...
```

**Why?** `""` and `"/"` are different routes in FastAPI. Mixing them causes 405 Method Not Allowed errors.

### Router Prefix + Route Path

```python
# Router with prefix
router = APIRouter(prefix="/activities")

# Final paths:
@router.get("")           # /api/activities
@router.post("")          # /api/activities
@router.get("/{id}")      # /api/activities/{id}
@router.post("/{id}/sessions")  # /api/activities/{id}/sessions
```

---

## Request/Response Conventions

### Request Bodies

- Use Pydantic models for validation
- Naming: `*Request` or `*Create`

```python
class ActivityCreateRequest(BaseModel):
    org_id: int
    title: str = Field(min_length=1, max_length=255)
    description: Optional[str] = None
```

### Response Bodies

- Use Pydantic models for serialization
- Naming: `*Response`

```python
class ActivityResponse(BaseModel):
    id: int
    title: str
    status: ActivityStatus
    created_at: datetime
```

### Pagination

Use query parameters:

```python
@router.get("")
async def list_activities(
    skip: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=100)
):
    ...
```

### Filtering

Use query parameters with descriptive names:

```python
@router.get("")
async def list_activities(
    status: ActivityStatus = Query(ActivityStatus.PUBLISHED),
    org_id: Optional[int] = Query(None)
):
    ...
```

---

## Authentication

### JWT Bearer Token

CAMS uses JSON Web Tokens (JWT) for authentication via the HTTP Bearer scheme:

```
Authorization: Bearer <your.jwt.token>
```

Tokens are obtained by authenticating against the `/api/auth/login` endpoint.

### Dependencies

```python
from app.api.dependencies.auth import (
    get_current_user,      # Any authenticated user
    require_admin,         # Must be ADMIN
    require_student,       # Must be STUDENT
    get_student_profile,   # Get Student record
)
from app.api.dependencies.activities import (
    get_org_for_president, # Verifies user is a president of the org
    verify_activity_ownership, # Verifies ownership of activity before modifying
)
```

### Usage

```python
@router.get("/me")
async def get_profile(
    user: Annotated[User, Depends(get_current_user)]
):
    return user

@router.post("/organizations")
async def create_org(
    admin: Annotated[User, Depends(require_admin)]
):
    # Only admins reach here
    ...
```

---

## Authorization Patterns

### Resource Ownership

Use dependencies to verify ownership:

```python
# Verify admin owns the organization
@router.get("/organizations/{org_id}/president")
async def get_president(
    org: Annotated[Organization, Depends(get_org_for_admin)]
):
    # Dependency already verified:
    # 1. User is admin
    # 2. Org exists
    # 3. Admin created this org
    ...
```

### Activity Permission Verifier

```python
@router.post("/{activity_id}/sessions")
async def add_session(
    activity_id: int,
    verifier: Annotated[ActivityPermissionVerifier, Depends(get_activity_verifier)]
):
    activity = await verifier.verify_modification_permission(activity_id)
    # Verified: user is president of owning org OR admin
    ...
```

---

## Error Handling

### Custom Exceptions

Services raise domain exceptions:

```python
# app/exceptions.py
class NotFoundError(CAMSException): ...
class ValidationError(CAMSException): ...
class ConflictError(CAMSException): ...
class AuthorizationError(CAMSException): ...
```

### Exception to HTTP Mapping

| Exception | HTTP Status | When |
|-----------|-------------|------|
| `NotFoundError` | 404 | Resource doesn't exist |
| `ValidationError` | 400 | Invalid input/state |
| `ConflictError` | 409 | Duplicate/conflict |
| `AuthorizationError` | 403 | No permission |

### Usage in Services

```python
# ✅ Correct - raise custom exception
async def get_activity(session, activity_id):
    activity = await session.get(Activity, activity_id)
    if not activity:
        raise NotFoundError(f"Activity {activity_id} not found")
    return activity

# ❌ Wrong - HTTPException in service
async def get_activity(session, activity_id):
    activity = await session.get(Activity, activity_id)
    if not activity:
        raise HTTPException(404, "Not found")  # Don't do this
    return activity
```

### Error Response Format

```json
{
  "detail": "Activity with id 123 not found"
}
```

---

## Status Codes

### Success Codes

| Code | When |
|------|------|
| 200 OK | GET, PATCH success |
| 201 Created | POST success (resource created) |
| 204 No Content | DELETE success |

### Client Error Codes

| Code | When |
|------|------|
| 400 Bad Request | Validation error |
| 401 Unauthorized | Missing/invalid credentials |
| 403 Forbidden | No permission |
| 404 Not Found | Resource not found |
| 405 Method Not Allowed | Wrong HTTP method for path |
| 409 Conflict | Duplicate or state conflict |
| 422 Unprocessable Entity | Pydantic validation failed |

---

## Endpoint Documentation

### Docstrings

Every endpoint should have a docstring:

```python
@router.post("/{activity_id}/register")
async def register_for_activity(
    activity_id: int,
    student: Annotated[Student, Depends(get_student_profile)]
):
    """
    Register the current student for an activity.
    
    **Permission**: Student only
    
    **Business Rules**:
    - Activity must be PUBLISHED
    - Registration window must be open
    - Student cannot re-register after withdrawal
    """
    ...
```

### OpenAPI Summary

Use `summary` parameter:

```python
@router.post(
    "/{activity_id}/register",
    summary="Register for an activity",
    response_model=RegistrationResultResponse
)
```

### Response Documentation

```python
@router.post(
    "/scan",
    responses={
        400: {"description": "Window closed or QR expired"},
        403: {"description": "Not registered for activity"},
        404: {"description": "Invalid QR code"},
        409: {"description": "Already scanned this window"}
    }
)
```

---

## Best Practices

### 1. Keep Endpoints Thin

Endpoints should only:
- Extract request data
- Call dependencies for auth/validation
- Call service method
- Return response

```python
@router.post("")
async def create_activity(
    request: ActivityCreateRequest,
    verifier: Annotated[ActivityPermissionVerifier, Depends(get_activity_verifier)],
    session: Annotated[AsyncSession, Depends(get_session)]
):
    await verifier.verify_create_permission(request.org_id)
    return await ActivityService.create_activity(session, request)
```

### 2. Use Type Hints

Always use `Annotated` for dependencies:

```python
# ✅ Correct
async def endpoint(
    user: Annotated[User, Depends(get_current_user)]
):
    ...

# ❌ Avoid (older syntax)
async def endpoint(
    user: User = Depends(get_current_user)
):
    ...
```

### 3. Validate Early

Use Pydantic constraints in schemas:

```python
class RegisterRequest(BaseModel):
    email: EmailStr  # Validates email format
    name: str = Field(min_length=3, max_length=32)
    year: int = Field(ge=1, le=6)
```

### 4. Return Pydantic Models

Services should return Pydantic schemas, not dicts:

```python
# ✅ Correct
async def get_activity(session, id) -> ActivityResponse:
    ...
    return ActivityResponse(...)

# ❌ Avoid
async def get_activity(session, id) -> dict:
    return {"id": ..., "title": ...}
```

---

## CAMS Endpoint Summary

| Router Prefix | Description |
|---------------|-------------|
| `/api/auth` | Authentication (register, login, me) |
| `/api/admin` | Admin operations (orgs, presidents) |
| `/api/activities` | Activity CRUD, registration |
| `/api/attendance` | QR windows, scanning |
| `/api/me` | Current student's data |

---

## Related Documentation

- [System Overview](./overview.md)
- [Database Design](./database.md)
- [API Quick Reference](../api/API_QUICK_REFERENCE.md)

---

## Authorization & Dependency Injection (RBAC)

The system uses highly granular Role-Based Access Control (RBAC). It avoids massive monolithic permission tables by combining global user types with domain-scoped relations. 

We rely heavily on FastAPI's `Depends` system (`app/api/dependencies/auth.py`) to gatekeep endpoints:

| Dependency | Purpose | Scope |
|------------|---------|-------|
| `get_current_user` | Bare authentication | A valid JWT |
| `require_admin` | Global Admin access | `UserType.ADMIN` |
| `get_student_profile` | Global Student access | `UserType.STUDENT` mapped to a Student profile |
| `require_president` | At least 1 active presidency | Any `OrganizationRole.role == PRESIDENT` |
| `require_president_of_org(org_id)` | Scoped President Access | Active `PRESIDENT` role for the specific `org_id` |

### The Scope Rule (Zero Trust)
A `STUDENT` cannot access another student's data. They are corralled into the `/me` namespace endpoints.
A `PRESIDENT` is merely a student requesting elevation *for a specific resource*. They use identical endpoints to a student, but pass an `org_id` into endpoints protected by the `require_president_of_org` dependency.
