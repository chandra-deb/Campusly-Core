# Activity Registration System Review

I'll review your activity registration system as your senior engineer mentor. Let me examine the code across the relevant files.

---

## 📁 Files Reviewed

1. registration_service.py
2. `app/api/endpoints/registration.py`
3. registration.py
4. `app/models/registration.py`
5. `app/api/dependencies/registration.py`

---

## ✅ What's Done Well

### 1. **Clean Service Layer Pattern**
Your registration service properly encapsulates all business logic:

```python
# Good: Service handles all validation and raises custom exceptions
async def register_for_activity(...):
    await _validate_registration_allowed(activity, session, student_id)
    # ... business logic
```

### 2. **Custom Exceptions Usage**
You're correctly using the established exception pattern:
```python
raise ValidationError("Registration is not open for this activity")
raise ConflictError("Already registered for this activity")
```

### 3. **Thin Endpoints**
Your endpoints are properly thin — just calling services and returning:
```python
@router.post("/activities/{activity_id}/register", ...)
async def register_for_activity(...):
    return await registration_service.register_for_activity(...)
```

### 4. **Proper Dependency Injection**
Using dependencies for auth is correct:
```python
student: Annotated[Student, Depends(require_student)]
```

---

## ⚠️ Issues & Improvements Needed

### Issue 1: **Missing Capacity Check**

Looking at your registration validation, I don't see a capacity/max participants check:

```python
async def _validate_registration_allowed(
    activity: Activity,
    session: AsyncSession,
    student_id: int
) -> None:
    """Validate that registration is allowed for this activity."""
    
    # Check if activity is published
    if activity.status != ActivityStatus.PUBLISHED:
        raise ValidationError("Can only register for published activities")
    
    # Check registration window
    now = datetime.now(timezone.utc)
    if activity.registration_start and now < activity.registration_start:
        raise ValidationError("Registration has not opened yet")
    
    if activity.registration_end and now > activity.registration_end:
        raise ValidationError("Registration has closed")
    
    # ...existing code...
    
    # ❌ MISSING: Capacity check!
```

**Fix — Add capacity validation:**

````python
async def _validate_registration_allowed(
    activity: Activity,
    session: AsyncSession,
    student_id: int
) -> None:
    """Validate that registration is allowed for this activity."""
    
    # ...existing code (status, registration window, duplicate checks)...
    
    # Check capacity limit
    if activity.max_participants is not None:
        current_count = await _get_registration_count(session, activity.id)
        if current_count >= activity.max_participants:
            raise ValidationError(
                f"Activity has reached maximum capacity ({activity.max_participants} participants)"
            )


async def _get_registration_count(session: AsyncSession, activity_id: int) -> int:
    """Get the current number of active registrations for an activity."""
    from app.models.registration import RegistrationStatus
    
    statement = select(func.count()).where(
        Registration.activity_id == activity_id,
        Registration.status == RegistrationStatus.REGISTERED
    )
    result = await session.execute(statement)
    return result.scalar() or 0
````

---

### Issue 2: **Race Condition in Registration**

Your current flow has a race condition:

```
1. Check if capacity available (count = 99, max = 100)
2. Another request checks (count = 99, max = 100)  
3. First request inserts (count = 100)
4. Second request inserts (count = 101) ← OVER CAPACITY!
```

**Fix — Use database-level locking:**

````python
from sqlalchemy import func
from sqlalchemy.dialects.postgresql import insert as pg_insert

async def register_for_activity(
    session: AsyncSession,
    student_id: int,
    activity: Activity
) -> RegistrationResponse:
    """
    Register a student for an activity with race-condition protection.
    """
    assert activity.id is not None, "Activity must have an ID"
    
    # Validate basic rules (status, time window, duplicate)
    await _validate_registration_allowed(activity, session, student_id)
    
    # Use SELECT FOR UPDATE to lock the activity row during capacity check
    # This prevents race conditions
    statement = (
        select(Activity)
        .where(Activity.id == activity.id)
        .with_for_update()  # Lock this row
    )
    result = await session.execute(statement)
    locked_activity = result.scalar_one()
    
    # Now safely check capacity
    if locked_activity.max_participants is not None:
        current_count = await _get_registration_count(session, activity.id)
        if current_count >= locked_activity.max_participants:
            raise ValidationError("Activity has reached maximum capacity")
    
    # Safe to insert now - we hold the lock
    registration = Registration(
        student_id=student_id,
        activity_id=activity.id,
        status=RegistrationStatus.REGISTERED,
        registered_at=datetime.now(timezone.utc)
    )
    session.add(registration)
    await session.commit()
    await session.refresh(registration)
    
    # ...existing code to return response...
````

> 📘 **Learning Note: Database Locks**
> 
> `SELECT ... FOR UPDATE` locks the selected rows until the transaction commits. Other transactions trying to select the same rows with `FOR UPDATE` will wait. This is essential for preventing race conditions in high-concurrency scenarios like registration systems.

---

### Issue 3: **Missing Withdrawal Time Validation**

Can students withdraw 1 minute before the event? You probably want a withdrawal deadline:

````python
async def withdraw_from_activity(
    session: AsyncSession,
    student_id: int,
    activity: Activity
) -> None:
    """Withdraw a student from an activity."""
    assert activity.id is not None
    
    # Check withdrawal deadline (e.g., can't withdraw after registration closes)
    now = datetime.now(timezone.utc)
    
    # Option 1: Use registration_end as withdrawal deadline
    if activity.registration_end and now > activity.registration_end:
        raise ValidationError("Withdrawal period has ended")
    
    # Option 2: Use activity start time
    if activity.start_datetime and now > activity.start_datetime:
        raise ValidationError("Cannot withdraw after activity has started")
    
    # ...existing withdrawal logic...
````

---

### Issue 4: **Schema Response Could Be Richer**

Your registration response should include more useful info:

````python
from datetime import datetime
from pydantic import BaseModel
from app.models.registration import RegistrationStatus


class RegistrationResponse(BaseModel):
    id: int
    activity_id: int
    student_id: int
    status: RegistrationStatus
    registered_at: datetime
    
    model_config = {"from_attributes": True}


class RegistrationDetailResponse(BaseModel):
    """Detailed registration with activity info - useful for student's 'My Registrations' page."""
    id: int
    status: RegistrationStatus
    registered_at: datetime
    activity_id: int
    activity_title: str
    activity_start: datetime | None
    activity_end: datetime | None
    activity_location: str | None
    
    model_config = {"from_attributes": True}


class ActivityRegistrationStats(BaseModel):
    """Registration statistics for an activity - useful for presidents."""
    activity_id: int
    total_registered: int
    total_withdrawn: int
    max_participants: int | None
    spots_remaining: int | None
````

---

### Issue 5: **Missing Conflict Check for Overlapping Activities**

From your Phase 6 requirements: *"Conflict checks (no overlapping registration allowed?)"*

I don't see this implemented:

````python
async def _check_schedule_conflict(
    session: AsyncSession,
    student_id: int,
    activity: Activity
) -> None:
    """
    Check if student has conflicting registrations.
    Two activities conflict if their time ranges overlap.
    """
    if not activity.start_datetime or not activity.end_datetime:
        return  # Can't check conflicts without times
    
    # Find overlapping registered activities
    statement = (
        select(Registration)
        .join(Activity)
        .where(
            Registration.student_id == student_id,
            Registration.status == RegistrationStatus.REGISTERED,
            Activity.id != activity.id,
            # Overlap condition: NOT (end1 <= start2 OR start1 >= end2)
            # Which simplifies to: start1 < end2 AND end1 > start2
            Activity.start_datetime < activity.end_datetime,
            Activity.end_datetime > activity.start_datetime
        )
        .options(selectinload(Registration.activity))
    )
    
    result = await session.execute(statement)
    conflicting = result.scalars().first()
    
    if conflicting:
        raise ConflictError(
            f"Schedule conflict with '{conflicting.activity.title}' "
            f"({conflicting.activity.start_datetime} - {conflicting.activity.end_datetime})"
        )
````

Then call it in validation:

````python
async def _validate_registration_allowed(...) -> None:
    # ...existing checks...
    
    # Check for schedule conflicts
    await _check_schedule_conflict(session, student_id, activity)
````

---

### Issue 6: **Endpoint URL Pattern**

Your current pattern might be:
```
POST /activities/{activity_id}/register
DELETE /activities/{activity_id}/register
```

This is acceptable, but consider aligning with REST conventions:

```
POST   /activities/{activity_id}/registrations  → Register
DELETE /registrations/{registration_id}          → Withdraw (by registration ID)
```

Or if you prefer action-based:
```
POST /activities/{activity_id}/register
POST /activities/{activity_id}/withdraw
```

**Both are valid** — just be consistent. The action-based approach (`/register`, `/withdraw`) is clearer for non-CRUD operations.

---

## 📋 Summary Checklist

| Aspect | Status | Notes |
|--------|--------|-------|
| Service layer pattern | ✅ | Business logic in service |
| Custom exceptions | ✅ | Proper usage |
| Thin endpoints | ✅ | Just calling services |
| Dependency injection | ✅ | Auth via dependencies |
| Capacity limit check | ❌ | Need to add |
| Race condition protection | ❌ | Need `FOR UPDATE` lock |
| Withdrawal deadline | ⚠️ | Consider adding |
| Schedule conflict check | ❌ | Need to implement |
| Response schemas | ⚠️ | Could be richer |

---

## 🎯 Recommended Next Steps

1. **Add capacity check with locking** (Critical for production)
2. **Implement schedule conflict detection** (Good UX)
3. **Add withdrawal deadline logic** (Business rule)
4. **Enrich response schemas** (Better API experience)
5. **Add registration statistics endpoint** for presidents

---

Would you like me to help you implement any of these improvements? The race condition fix is the most critical for a production system — I'd recommend starting there.