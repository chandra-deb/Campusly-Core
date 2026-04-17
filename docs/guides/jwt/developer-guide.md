# Developer Guide: Authentication & RBAC

This guide explains how to secure CAMS backend endpoints using FastAPI's `Depends()` injection system. 

All security logic resides in `app/api/dependencies/auth.py`. **Never implement raw `HTTPException(401)` checks inside your route functions.**

## Enforcing Role-Based Access Control (RBAC)

### 1. Require a Base User (Any Auth Level)
To simply verify the user is logged in:
```python
from app.api.dependencies.auth import get_current_user
from app.models.user import User

@router.get("/protected")
async def something_private(
    user: Annotated[User, Depends(get_current_user)]
):
    return {"hello": user.name}
```

### 2. Require an Admin
Use `require_admin` for all internal university operations.
```python
from app.api.dependencies.auth import require_admin

@router.post("/organizations")
async def create_org(
    admin: Annotated[User, Depends(require_admin)]
):
    # Endpoint automatically rejects non-admins with HTTP 403
```

### 3. Require Admin & Organization Ownership
If an Admin is trying to edit an Organization, **they must own it**. Use `get_org_for_admin`. Note that it implicitly calls `require_admin`.
```python
from app.api.dependencies.auth import get_org_for_admin
from app.models.organization import Organization

@router.patch("/organizations/{org_id}")
async def edit_org(
    org_id: int,
    org: Annotated[Organization, Depends(get_org_for_admin)]
):
    # org is safely resolved, verified, and injected
```

### 4. Require a Standard Student
Ensures the user is type `STUDENT`.
```python
from app.api.dependencies.auth import require_student

@router.get("/my-activities")
async def fetch_activities(
    student_user: Annotated[User, Depends(require_student)]
):
    pass
```

### 5. Need the Student's Database Record?
If you need to interact with the `Student` model (e.g., accessing `student.id` for a registration foreign key), chain `get_student_profile`.
```python
from app.api.dependencies.auth import get_student_profile
from app.models.student import Student

@router.post("/register-event")
async def register(
    student: Annotated[Student, Depends(get_student_profile)]
):
    # student.id is available to write to DB
```

### 6. Require an Organization President
If a student is creating a Draft Activity, they **must** hold the `PRESIDENT` role somewhere.
```python
from app.api.dependencies.auth import require_president

@router.post("/activities/draft")
async def draft_event(
    president_data: Annotated[tuple[Student, OrganizationRole], Depends(require_president)]
):
    student, role = president_data
    # Safe to proceed: the student runs at least one organization
```

## Performance & Optimization Hacks

### High-Throughput Auth Extraction
For endpoints receiving massive scale traffic (e.g., 500 students scanning a QR code simultaneously), you should **not query the database to verify their student ID**. 

Instead, extract it directly from the validated JWT using `get_current_student_id_from_token`:
```python
from app.api.dependencies.auth import get_current_student_id_from_token

@router.post("/attendance/scan")
async def register_attendance(
    student_id: Annotated[int, Depends(get_current_student_id_from_token)]
):
    # No DB hit was required to verify identity!
    # Proceed strictly to Redis/DB logic for attendance marking
```

---

## ⚠️ Common Pitfalls to Avoid
1. **Don't use `get_current_user` in the service layer.** Extract the user via router dependencies and pass the `user.id` or `user` object downward to the service layer as an argument.
2. **Never return raw exception schemas manually.** Let the dependencies raise `AuthenticationError` or `HTTPException`, which our global error handler catches and transforms correctly.