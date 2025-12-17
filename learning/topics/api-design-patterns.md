# Topic: API Design Patterns

## Summary

Best practices and patterns for designing REST APIs, particularly for mobile/frontend consumption in FastAPI.

## Key Learnings

### The `/me` Pattern for Mobile Apps
- Mobile apps need a **single endpoint** to fetch all user context on startup/login
- Returns everything the frontend needs to route users to correct screens
- Avoids multiple round trips on app launch
- Standard pattern used by major APIs (GitHub, Stripe, Auth0)

### Response Structure
```python
class MeResponse(BaseModel):
    # Who they are
    user_id: str
    email: str
    name: str
    user_type: UserType  # ADMIN or STUDENT
    
    # Type-specific data
    student_profile: StudentProfile | None  # Only for students
    
    # Roles (list for extensibility)
    organization_roles: list[OrganizationRole]
```

### Why Lists Over Single Objects
When a user might have multiple items (roles, memberships):
- **Always return a list**, even if usually just one item
- Empty list = no items (no null checks needed)
- Frontend can iterate consistently
- Future-proof for multi-item scenarios

### Minimal Profile Pattern
For context endpoints like `/me`:
- Include only what's needed for **routing decisions**
- Exclude sensitive data (phone, address)
- If detailed profile needed, create `/me/profile`
- Privacy by default

## Code Patterns

### FastAPI Dependency for Role Verification
```python
async def require_president(
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)]
) -> tuple[Student, OrganizationRole]:
    """Verify user is a student with PRESIDENT role."""
    if current_user.user_type != UserType.STUDENT:
        raise AuthorizationError("Must be a student")
    
    # Get student record
    student = await session.get(Student, current_user.id)
    
    # Find president role
    stmt = select(OrganizationRole).where(
        OrganizationRole.student_id == student.id,
        OrganizationRole.role == OrgRole.PRESIDENT,
        OrganizationRole.is_active == True
    )
    role = (await session.exec(stmt)).first()
    
    if not role:
        raise AuthorizationError("Must be an organization president")
    
    return (student, role)
```

### Resource-Scoped Permission Check
```python
def require_president_of_org(org_id: int):
    """Factory that creates a dependency for specific org."""
    async def dependency(
        president_data: Annotated[tuple, Depends(require_president)],
        session: Annotated[AsyncSession, Depends(get_session)]
    ) -> tuple[Student, OrganizationRole, Organization]:
        student, role = president_data
        
        if role.organization_id != org_id:
            raise AuthorizationError("Not president of this organization")
        
        org = await session.get(Organization, org_id)
        return (student, role, org)
    
    return dependency
```

### Me Endpoint Pattern
```python
@router.get("/me", response_model=MeResponse)
async def get_me(
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)]
):
    """Get current user's full context for frontend routing."""
    return await user_service.get_me_data(current_user, session)
```

## Common Mistakes

### ❌ Returning Single Object When List is Better
```python
# Bad: Null checks everywhere
organization_role: OrganizationRole | None

# Good: Empty list is clean
organization_roles: list[OrganizationRole]
```

### ❌ Including Too Much in `/me`
```python
# Bad: Kitchen sink approach
class MeResponse:
    user: User
    student: Student
    registrations: list[Registration]  # Too much!
    activities: list[Activity]  # Too much!
```

Keep `/me` focused on identity and permissions.

### ❌ Role Check in Endpoint Body
```python
# Bad: Auth logic cluttering endpoint
@router.post("/activities")
async def create_activity(current_user: User, session: Session):
    if current_user.user_type != UserType.STUDENT:
        raise HTTPException(403)
    role = await get_role(...)
    if role.role != OrgRole.PRESIDENT:
        raise HTTPException(403)
    # Finally, actual logic...
```

Use dependencies instead — keeps endpoints thin.

## Critical Insights

### Insight: Two-Layer Role Architecture
**Date:** 2025-12-03

**The Problem:**
How to model permissions when a "student" can also be a "president"?

**The Realization:**
Separate **system-level identity** from **organization-level roles**:
- `UserType` = WHO they are (ADMIN, STUDENT) — fixed, system-wide
- `OrgRole` = WHAT they can do (PRESIDENT, MEMBER) — scoped to organization

A student becoming president doesn't change their UserType. Their elevated permissions come from the organization_roles table.

**Why It Matters:**
- Clear separation of concerns
- Easy to query: "Is this user an admin?" vs "Is this user president of org X?"
- Scales to future roles (VICE_PRESIDENT, ORGANIZER)

### Insight: Frontend-Driven API Design
**Date:** 2025-12-03

**The Problem:**
What should the `/me` endpoint return?

**The Realization:**
Design the response based on what the **frontend needs to make routing decisions**:
1. User type → Admin vs Student dashboard
2. Organization roles → President panel vs regular student view
3. Basic profile → Display name, email

Don't return everything — return what enables the next step.

### Insight: Route Path Consistency (`""` vs `"/"`)
**Date:** 2025-12-04

**The Problem:**
Changed POST route from `"/"` to `""` but forgot to change GET. Result:
- POST `/api/activities` worked ✅
- GET `/api/activities` returned 405 Method Not Allowed ❌

**The Realization:**
In FastAPI, `""` and `"/"` create **different routes**:
- `router.get("")` with prefix `/api/activities` → matches `/api/activities`
- `router.get("/")` with prefix `/api/activities` → matches `/api/activities/`

These are literally different URLs in HTTP. When I had GET on `"/"` and POST on `""`:
1. Client sends `GET /api/activities`
2. FastAPI looks for route matching `/api/activities`
3. Finds POST `""` route (path matches!)
4. But method is GET → **405 Method Not Allowed**

**Why It Matters:**
- All HTTP methods on the same resource MUST use the same path string
- Inconsistency causes confusing errors that look like permission issues
- Modern convention: use `""` for collection routes (no trailing slash)

**The Pattern:**
```python
# Collection routes - use ""
@router.get("")         # List all
@router.post("")        # Create

# Item routes - use "/{id}"
@router.get("/{id}")    # Get one
@router.patch("/{id}")  # Update
@router.delete("/{id}") # Delete

# Sub-resource routes
@router.post("/{id}/sessions")   # Add session
@router.post("/{id}/publish")    # Action
```

## Common Mistakes

### ❌ Inconsistent Route Paths Across Methods
```python
# BAD: Different paths for same resource
@router.get("/", ...)   # matches /activities/
@router.post("", ...)   # matches /activities

# GOOD: Same path for all methods
@router.get("", ...)    # matches /activities
@router.post("", ...)   # matches /activities
```

### ❌ Returning Boolean Flags Instead of Status Enum
```python
# BAD: Multiple booleans that can be inconsistent
class RegistrationStatusResponse:
    is_registered: bool
    can_register: bool
    can_withdraw: bool
    is_waitlisted: bool
    is_capacity_full: bool
    # What if is_registered AND can_register are both True??

# GOOD: Single status enum = single source of truth
class RegistrationStatusResponse:
    status: StudentRegistrationStatusForActivity  # One of 9 values
    waitlist_position: int | None
```

### Insight: Status Enum > Boolean Flags
**Date:** 2025-12-10

**The Problem:**
How to tell a frontend what actions a student can take on an activity?

**The Realization:**
Instead of returning many boolean flags (is_registered, can_register, can_withdraw...), return a **single status enum**. Benefits:
1. **Single source of truth** — impossible to have inconsistent states
2. **Frontend switch/case** — simple to implement UI logic
3. **Extensible** — adding new statuses doesn't break existing code
4. **Self-documenting** — status names describe the state

**The Pattern:**
```python
class StudentRegistrationStatusForActivity(str, Enum):
    NOT_REGISTERED = "NOT_REGISTERED"      # Can register
    REGISTERED = "REGISTERED"              # Can withdraw
    WAITLISTED = "WAITLISTED"              # Can leave waitlist
    CAPACITY_FULL = "CAPACITY_FULL"        # Can join waitlist
    WAITLIST_FULL = "WAITLIST_FULL"        # No action available
    REGISTRATION_CLOSED = "REGISTRATION_CLOSED"
    ACTIVITY_ENDED = "ACTIVITY_ENDED"
    NOT_AVAILABLE = "NOT_AVAILABLE"
    PREVIOUSLY_WITHDRAWN = "PREVIOUSLY_WITHDRAWN"
```

### Insight: Decision Tree Pattern for Status Calculation
**Date:** 2025-12-10

**The Problem:**
With 9 possible statuses, how to determine which one applies?

**The Realization:**
Use a **decision tree** pattern where:
1. Check conditions in priority order
2. Return immediately when a condition matches
3. Each check is mutually exclusive

**Order matters:**
```
1. Activity not published? → NOT_AVAILABLE (blocking)
2. Activity ended? → ACTIVITY_ENDED (blocking)
3. Registration closed? → REGISTRATION_CLOSED (blocking)
4. Previously withdrew? → PREVIOUSLY_WITHDRAWN (blocking)
5. Currently registered? → REGISTERED (actionable)
6. Currently waitlisted? → WAITLISTED (actionable)
7. Seats available? → NOT_REGISTERED (actionable)
8. Waitlist has space? → CAPACITY_FULL (actionable)
9. Default → WAITLIST_FULL (blocking)
```

Check **blocking conditions first**, then **actionable states**.

---

### Endpoint Separation by Permission Level

**When to create separate endpoints for the same underlying data:**

| Scenario | Example | Why Separate? |
|----------|---------|---------------|
| Different permissions | `/registrations` vs `/participants` | President needs full data, students need minimal |
| Different data shapes | `/activities` vs `/activities/{id}/for-student` | One is general, one includes user-specific status |
| Different audiences | Admin dashboard vs public API | Different trust levels |

**Pattern:**
```
/activities/{id}/registrations    # President: Full data, management
/activities/{id}/participants     # Any user: Minimal, read-only
```

**Schema comparison example:**
```python
# President view - full details
class ActivityRegistrationInfo(BaseModel):
    id: int
    student_id: int
    student_name: str
    student_email: str        # Sensitive
    student_phone: str        # Sensitive
    status: RegistrationStatus
    registered_at: datetime   # Detailed
    withdrawn_at: datetime | None
    cancelled_at: datetime | None
    cancellation_reason: str | None

# Public view - minimal, privacy-conscious
class PublicParticipantInfo(BaseModel):
    student_name: str
    student_department: str | None
    # NO: id, email, phone, timestamps
```

**Benefits:**
1. **Single Responsibility** — Each endpoint does one thing well
2. **Security** — No accidental data leaks
3. **Clarity** — Clear which endpoint serves which use case
4. **Maintainability** — Changes don't affect other consumers

---

### FIFO Ordering: Stored Position vs Calculated Position

**Problem:** How to maintain queue order for waitlists?

**Option 1: Stored `position` column** ❌
```sql
-- On insert
INSERT INTO waitlist (position) VALUES (
    (SELECT COALESCE(MAX(position), 0) + 1 FROM waitlist WHERE activity_id = ?)
);

-- On delete: Must update ALL positions after deleted entry
UPDATE waitlist SET position = position - 1 
WHERE activity_id = ? AND position > ?;
```
- Complex updates
- Race conditions possible
- Extra maintenance

**Option 2: Calculate from `joined_at` timestamp** ✅
```python
# Query ordered by timestamp
entries = await session.exec(
    select(RegistrationWaitlist)
    .where(RegistrationWaitlist.activity_id == activity_id)
    .where(RegistrationWaitlist.status == WaitlistStatus.WAITING)
    .order_by(RegistrationWaitlist.joined_at.asc())
)

# Calculate position dynamically
for position, entry in enumerate(entries, start=1):
    result.append(WaitlistEntry(position=position, ...))
```
- No updates needed on delete
- Timestamp is immutable
- Natural FIFO ordering
- No race conditions

**When to use stored position:**
- Position can change independently of time (manual reordering)
- Performance critical with 10k+ entries (avoid enumerate)

---

## Critical Insights

### Insight: Documentation Examples Must Follow Business Rules
**Date:** 2025-12-11

**The Problem:**
API documentation showed `waitlist_count: 2` with `available_spots: 48` — logically impossible data.

**The Realization:**
Example data in docs must be **consistent with system invariants**:
- If `available_spots > 0` → `waitlist_count` MUST be 0
- Waitlist only fills when activity is at capacity
- Examples are documentation AND implicit tests

**Why It Matters:**
- Inconsistent examples confuse frontend developers
- May lead to incorrect assumptions about data relationships
- Code reviews should check docs too

**Example:**
```json
// ❌ WRONG - Logically impossible
{
  "available_spots": 48,
  "waitlist_count": 2,
  "is_full": false
}

// ✅ CORRECT - Activity has space, no waitlist
{
  "available_spots": 48,
  "waitlist_count": 0,
  "is_full": false
}

// ✅ CORRECT - Activity full, waitlist exists
{
  "available_spots": 0,
  "waitlist_count": 2,
  "is_full": true
}
```

## Resources

- [REST API Design Best Practices](https://restfulapi.net/)
- [FastAPI Dependencies Documentation](https://fastapi.tiangolo.com/tutorial/dependencies/)
- [GitHub REST API (good /user endpoint example)](https://docs.github.com/en/rest/users)

## Date Last Updated

2025-12-11
