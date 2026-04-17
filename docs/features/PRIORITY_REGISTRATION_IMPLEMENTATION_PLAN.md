# Priority-Based Registration System — Implementation Plan

> Status: Historical implementation plan. The finalized feature documentation now lives in `docs/features/priority-registration-finalization.md`.

> **Feature Summary**: Allow presidents to prioritize certain departments (majors) when creating activities. At registration close, students from priority departments rank higher, even if they registered later.

---

## 📋 Table of Contents

1. [Design Decisions](#design-decisions)
2. [Current System Overview](#current-system-overview)
3. [Implementation Phases](#implementation-phases)
4. [File-by-File Changes](#file-by-file-changes)
5. [Data Model Changes](#data-model-changes)
6. [API Changes](#api-changes)
7. [Scheduler Job Design](#scheduler-job-design)
8. [UX Flow (Hybrid Option 5)](#ux-flow-hybrid-option-5)
9. [Testing Checklist](#testing-checklist)
10. [Migration Strategy](#migration-strategy)

---

## 🎯 Design Decisions

| Decision | Choice | Rationale |
|----------|--------|-----------|
| **When prioritization applies** | At registration close | Simplest mental model; no real-time reordering |
| **Priority model** | Binary (priority vs non-priority) | Covers 90% of use cases; easy to understand |
| **Guaranteed vs best-effort** | Best effort (soft priority) | Priority students rank higher, but no reserved slots |
| **Data storage** | JSON array on Activity (`priority_departments`) | Departments are strings; no `Major` table exists |
| **Redis Lua script changes** | None | Keep Lua simple; handle priority logic in Python at close |
| **UX approach** | Hybrid (Option 5) | Real-time position for normal activities; status-based for priority activities |
| **Student major change** | Not allowed (frozen at registration) | Simplifies logic; prevents gaming |

---

## 🔍 Current System Overview

### Architecture (Redis-First "Vending Machine")

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                          CURRENT REGISTRATION FLOW                          │
├─────────────────────────────────────────────────────────────────────────────┤
│                                                                             │
│  Student clicks "Register"                                                  │
│         │                                                                   │
│         ▼                                                                   │
│  ┌──────────────────────────────────────────────────────────────────────┐  │
│  │  POST /activities/{id}/register                                      │  │
│  │  • Zero DB queries                                                   │  │
│  │  • Calls Redis Lua script (atomic)                                   │  │
│  │  • Returns ticket_number + status (REGISTERED/WAITLIST) instantly    │  │
│  └──────────────────────────────────────────────────────────────────────┘  │
│         │                                                                   │
│         ▼                                                                   │
│  ┌──────────────────────────────────────────────────────────────────────┐  │
│  │  Redis Lua Script (app/core/lua_scripts.py)                          │  │
│  │  • INCR count atomically                                             │  │
│  │  • Assign ticket_number                                              │  │
│  │  • Determine status: count <= max_p → REGISTERED, else → WAITLIST    │  │
│  │  • HSET to participants hash                                         │  │
│  │  • XADD to stream for worker                                         │  │
│  └──────────────────────────────────────────────────────────────────────┘  │
│         │                                                                   │
│         ▼                                                                   │
│  ┌──────────────────────────────────────────────────────────────────────┐  │
│  │  Background Worker (app/workers/registration_worker.py)              │  │
│  │  • Reads from Redis Stream continuously                              │  │
│  │  • Saves to PostgreSQL (ActivityRegistration / RegistrationWaitlist) │  │
│  └──────────────────────────────────────────────────────────────────────┘  │
│                                                                             │
└─────────────────────────────────────────────────────────────────────────────┘
```

### Key Files

| File | Purpose |
|------|---------|
| `app/models/activity.py` | Activity model (where we add `priority_departments`) |
| `app/models/student.py` | Student model (has `department: str` field) |
| `app/models/activity_registration.py` | Registration records |
| `app/schemas/activity.py` | Activity request/response schemas |
| `app/schemas/registration.py` | Registration response schemas |
| `app/services/registration_service.py` | Core registration logic |
| `app/services/activity_service.py` | Activity CRUD + cache warming |
| `app/services/scheduler_service.py` | APScheduler job management |
| `app/core/scheduler.py` | Scheduler instance |
| `app/core/lua_scripts.py` | Redis Lua script (NO CHANGES) |
| `app/workers/registration_worker.py` | Background worker (minimal changes) |
| `app/api/endpoints/activities.py` | Activity endpoints |

### Existing Scheduler Pattern

The system already uses APScheduler for scheduling jobs at specific times:

```python
# app/services/scheduler_service.py
def schedule_waitlist_expiration(activity_id: int, activity_start: datetime) -> Optional[str]:
    """Schedule a job to run at (activity_start - WITHDRAWAL_LOCKDOWN_HOURS)."""
    job_id = f"waitlist_expire_{activity_id}"
    run_date = activity_start - timedelta(hours=WITHDRAWAL_LOCKDOWN_HOURS)
    
    scheduler.add_job(
        func=expire_waitlist_for_activity,
        trigger=DateTrigger(run_date=run_date, timezone=timezone.utc),
        id=job_id,
        args=[activity_id],
    )
```

We will follow the same pattern for priority finalization.

---

## 📦 Implementation Phases

### Phase 1: Data Model & Migration ✅
- [x] Add `priority_departments: list[str]` to `Activity` model
- [x] Create Alembic migration
- [x] Add `is_priority: bool` to `ActivityRegistration` for caching

### Phase 2: Schema Updates
- [x] Add `priority_departments` to `ActivityCreateRequest`
- [x] Add `priority_departments` to `ActivityResponse` and `ActivityDetailResponse`
- [x] Add `is_priority_activity: bool` (computed) to responses
- [x] Update registration response for priority activities

### Phase 3: Service Layer — Activity
- [x] Handle `priority_departments` in `create_activity()`
- [x] Validate departments (optional: validate against known list)
- [x] Lock `priority_departments` after publish (cannot change)
- [x] Include in cache warming (`warm_activity_cache`)

### Phase 4: Service Layer — Registration
- [x] Detect if activity has priority departments
- [x] For priority activities: still assign ticket, but response indicates "pending final position"
- [x] Add helper: `is_student_priority(student_department, priority_departments) -> bool`

### Phase 5: Scheduler — Finalization Job ✅
- [x] Create `schedule_priority_finalization(activity_id, registration_close)`
- [x] Create `finalize_priority_registrations(activity_id)` job function
- [x] Re-schedule on server restart (`reschedule_all_pending_expirations` pattern)

### Phase 6: API Updates
- [x] Update registration endpoint response for priority activities
- [x] Add `is_priority_activity` to activity detail responses
- [x] Update `/for-student` endpoint for priority-aware status

### Phase 7: Testing
- [ ] Unit tests for finalization logic
- [ ] Integration tests for scheduler
- [ ] Edge case tests (no priority registrants, all priority, exactly at capacity, etc.)

---

## 📁 File-by-File Changes

### 1. `app/models/activity.py`

**Add new field:**

```python
from sqlalchemy import JSON
from sqlalchemy.dialects.postgresql import ARRAY

class Activity(SQLModel, table=True):
    # ... existing fields ...
    
    # Priority Registration (JSON array of department strings)
    # Empty array = no prioritization (normal FCFS)
    priority_departments: list[str] = Field(
        default_factory=list,
        sa_column=Column(JSON, nullable=False, server_default="[]")
    )
```

**Why JSON instead of ARRAY?**
- SQLite doesn't support ARRAY (for testing)
- JSON works across all databases
- Easy to query with `priority_departments != []`

---

### 2. `app/models/activity_registration.py`

**Optional: Add cached priority flag:**

```python
class ActivityRegistration(SQLModel, table=True):
    # ... existing fields ...
    
    # Cached at registration time (snapshot of student's priority status)
    # True if student's department was in activity's priority_departments
    is_priority: bool = Field(default=False)
```

**Why cache this?**
- Avoids JOIN to Student table during finalization
- Snapshot at registration time (student can't game by changing department)
- Makes finalization query faster

---

### 3. `app/schemas/activity.py`

**Update ActivityCreateRequest:**

```python
class ActivityCreateRequest(BaseModel):
    # ... existing fields ...
    
    # Priority departments for registration ranking
    priority_departments: list[str] = Field(
        default_factory=list,
        description="List of departments to prioritize (e.g., ['AI', 'CST']). Empty = normal FCFS."
    )
```

**Update ActivityResponse:**

```python
class ActivityResponse(BaseModel):
    # ... existing fields ...
    
    priority_departments: list[str] = Field(
        default_factory=list,
        description="Prioritized departments for registration"
    )
    
    @computed_field
    @property
    def is_priority_activity(self) -> bool:
        """True if this activity has department prioritization."""
        return len(self.priority_departments) > 0
```

---

### 4. `app/schemas/registration.py`

**Update RegistrationAtomicResponse for priority activities:**

```python
class RegistrationAtomicResponse(BaseModel):
    status: str = Field(description="REGISTERED, WAITLIST, or PENDING_PRIORITY")
    ticket_number: int
    waitlist_position: Optional[int] = None
    registered_at: datetime
    activity_id: int
    student_id: int
    message: str
    
    # New fields for priority activities
    is_priority_activity: bool = Field(
        default=False,
        description="True if this activity uses department prioritization"
    )
    is_student_priority: bool = Field(
        default=False,
        description="True if student's department is prioritized"
    )
    final_position_at: Optional[datetime] = Field(
        default=None,
        description="When final positions will be determined (registration_close)"
    )
```

---

### 5. `app/services/activity_service.py`

**Update create_activity:**

```python
@staticmethod
async def create_activity(
    session: AsyncSession,
    request: ActivityCreateRequest,
    created_by_user_id: str
) -> Activity:
    activity = Activity(
        # ... existing fields ...
        priority_departments=request.priority_departments,  # NEW
    )
    session.add(activity)
    await session.commit()
    await session.refresh(activity)
    return activity
```

**Update warm_activity_cache:**

```python
# In warm_activity_cache, add to config:
await redis_client.hset(config_key, mapping={
    "max_participants": max_p,
    "waitlist_max": wl_max,
    "has_waitlist": 1 if activity.has_waitlist else 0,
    "registration_close": reg_close,
    "registration_open": reg_open,
    "priority_departments": json.dumps(activity.priority_departments),  # NEW
})
```

**Update publish_activity:**

```python
@staticmethod
async def publish_activity(...) -> Activity:
    # ... existing validation ...
    
    # Schedule waitlist expiration (existing)
    schedule_waitlist_expiration(activity.id, activity.start_date)
    
    # NEW: Schedule priority finalization if activity has priority departments
    if activity.priority_departments:
        schedule_priority_finalization(
            activity_id=activity.id,
            registration_close=activity.registration_close
        )
    
    # ... rest of publish logic ...
```

---

### 6. `app/services/registration_service.py`

**Add helper function:**

```python
def is_student_priority(student_department: str, priority_departments: list[str]) -> bool:
    """Check if student's department is in the priority list."""
    return student_department.upper() in [d.upper() for d in priority_departments]
```

**Update register_atomic:**

The Lua script stays unchanged. We modify the **response** based on whether it's a priority activity:

```python
@staticmethod
async def register_atomic(
    redis_client: redis.Redis,
    activity_id: int,
    student_id: int
) -> RegistrationAtomicResponse:
    # ... existing Lua call ...
    
    # After getting result from Lua:
    config = await redis_client.hgetall(config_key)
    priority_deps = json.loads(config.get("priority_departments", "[]"))
    is_priority_activity = len(priority_deps) > 0
    
    if is_priority_activity:
        # Need to check student's department
        # Option A: Fetch from DB (slower but always accurate)
        # Option B: Pass department from JWT claim (faster, requires JWT change)
        
        # For now, use Option A (can optimize later)
        # This is acceptable because priority activities are rare
        async with async_session_maker() as session:
            student = await session.get(Student, student_id)
            is_student_priority = is_student_priority(
                student.department, 
                priority_deps
            ) if student else False
        
        # Modify message for priority activity
        reg_close_str = config.get("registration_close", "")
        reg_close = datetime.fromisoformat(reg_close_str) if reg_close_str else None
        
        message = (
            f"Registered! Final position determined at {reg_close.strftime('%b %d, %Y %H:%M')}."
            if reg_close else
            "Registered! Final position determined when registration closes."
        )
        
        return RegistrationAtomicResponse(
            status="PENDING_PRIORITY" if status == "REGISTERED" else status,
            ticket_number=result_data["ticket_number"],
            waitlist_position=waitlist_position,
            registered_at=dt,
            activity_id=activity_id,
            student_id=student_id,
            message=message,
            is_priority_activity=True,
            is_student_priority=is_student_priority,
            final_position_at=reg_close,
        )
    
    # Normal activity - existing response
    return RegistrationAtomicResponse(...)
```

---

### 7. `app/services/scheduler_service.py`

**Add new job scheduling function:**

```python
def get_priority_finalization_job_id(activity_id: int) -> str:
    """Generate consistent job ID for priority finalization."""
    return f"priority_finalize_{activity_id}"


def schedule_priority_finalization(
    activity_id: int,
    registration_close: datetime
) -> Optional[str]:
    """
    Schedule a job to finalize priority-based registration order.
    
    Called when an activity with priority_departments is published.
    Job runs at registration_close time.
    
    Args:
        activity_id: The activity to finalize
        registration_close: When registration closes (UTC)
        
    Returns:
        Job ID if scheduled, None if trigger time is in the past
    """
    job_id = get_priority_finalization_job_id(activity_id)
    
    registration_close = ensure_timezone_aware(registration_close)
    if registration_close is None:
        print(f"⚠️ Skipping priority job {job_id}: no registration_close set")
        return None
    
    now = datetime.now(timezone.utc)
    if registration_close <= now:
        print(f"⚠️ Skipping job {job_id}: registration_close {registration_close} is in the past")
        return None
    
    # Remove existing job if any
    existing_job = scheduler.get_job(job_id)
    if existing_job:
        scheduler.remove_job(job_id)
        print(f"🔄 Removed existing job {job_id}")
    
    # Schedule the job
    scheduler.add_job(
        func=finalize_priority_registrations,
        trigger=DateTrigger(run_date=registration_close, timezone=timezone.utc),
        id=job_id,
        args=[activity_id],
        name=f"Finalize priority registrations for activity {activity_id}",
        replace_existing=True,
    )
    
    print(f"📅 Scheduled {job_id} to run at {registration_close}")
    return job_id


async def finalize_priority_registrations(activity_id: int) -> dict:
    """
    Finalize registration order based on department priority.
    
    This job runs at registration_close time.
    
    Logic:
    1. Fetch all REGISTERED students with their departments
    2. Sort by: is_priority DESC, registered_at ASC
    3. Top max_participants → stay REGISTERED
    4. Rest → move to WAITLIST (or reject if no waitlist)
    5. Update Redis and PostgreSQL
    
    Returns:
        Summary dict with counts
    """
    print(f"⏰ Job triggered: finalize_priority_registrations({activity_id})")
    
    async with async_session_maker() as session:
        # 1. Fetch activity with priority_departments
        activity = await session.get(Activity, activity_id)
        if not activity:
            print(f"⚠️ Activity {activity_id} not found")
            return {"error": "Activity not found"}
        
        priority_deps = activity.priority_departments
        max_participants = activity.max_participants
        
        if not priority_deps:
            print(f"ℹ️ Activity {activity_id} has no priority departments, skipping")
            return {"skipped": True, "reason": "No priority departments"}
        
        # 2. Fetch all REGISTERED students with department info
        stmt = (
            select(ActivityRegistration, Student.department)
            .join(Student, ActivityRegistration.student_id == Student.id)
            .where(ActivityRegistration.activity_id == activity_id)
            .where(ActivityRegistration.status == RegistrationStatus.REGISTERED)
            .order_by(ActivityRegistration.registered_at)  # Secondary sort
        )
        
        result = await session.exec(stmt)
        registrations = result.all()  # List of (ActivityRegistration, department)
        
        if not registrations:
            print(f"ℹ️ No registrations for activity {activity_id}")
            return {"total": 0}
        
        # 3. Sort by priority (True first), then by registration time
        def sort_key(item):
            reg, dept = item
            is_priority = dept.upper() in [d.upper() for d in priority_deps]
            return (not is_priority, reg.registered_at)  # False < True, so negate
        
        sorted_registrations = sorted(registrations, key=sort_key)
        
        # 4. Determine who stays REGISTERED vs moves to WAITLIST
        confirmed = []
        waitlisted = []
        
        for i, (reg, dept) in enumerate(sorted_registrations):
            if max_participants is None or i < max_participants:
                confirmed.append(reg)
            else:
                waitlisted.append(reg)
        
        # 5. Update statuses in database
        # Move excess to waitlist
        for reg in waitlisted:
            reg.status = RegistrationStatus.WAITLISTED  # Or create RegistrationWaitlist entry
            # TODO: Handle waitlist entry creation properly
        
        await session.commit()
        
        # 6. Update Redis (optional, for consistency)
        # TODO: Update Redis participants hash with final statuses
        
        summary = {
            "activity_id": activity_id,
            "total_registrations": len(registrations),
            "confirmed": len(confirmed),
            "waitlisted": len(waitlisted),
            "priority_departments": priority_deps,
        }
        
        print(f"✅ Finalized priority registrations: {summary}")
        
        # TODO: Send notifications to students about their final status
        
        return summary
```

**Update reschedule_all_pending_expirations:**

```python
async def reschedule_all_pending_expirations(session: AsyncSession) -> int:
    """Re-schedule all pending jobs on server startup."""
    
    # ... existing waitlist expiration rescheduling ...
    
    # NEW: Reschedule priority finalization jobs
    priority_stmt = (
        select(Activity)
        .where(Activity.status == ActivityStatus.PUBLISHED)
        .where(Activity.registration_close > now)
        .where(Activity.priority_departments != [])  # Has priority
    )
    
    priority_result = await session.exec(priority_stmt)
    priority_activities = priority_result.all()
    
    for activity in priority_activities:
        schedule_priority_finalization(
            activity_id=activity.id,
            registration_close=activity.registration_close
        )
        scheduled_count += 1
    
    print(f"🔄 Re-scheduled {scheduled_count} total pending jobs on startup")
    return scheduled_count
```

---

### 8. `app/api/endpoints/activities.py`

**Update /for-student response for priority activities:**

The endpoint already returns `ActivityDetailWithStatusResponse`. We need to:
1. Include `priority_departments` in the response
2. Adjust `activity_state` logic for priority activities
3. Show different message if pending finalization

---

## 🗃️ Data Model Changes

### New Column: `activities.priority_departments`

```sql
-- Migration: Add priority_departments to activities table
ALTER TABLE activities 
ADD COLUMN priority_departments JSON NOT NULL DEFAULT '[]';

-- Index for fast filtering (optional)
CREATE INDEX idx_activities_has_priority 
ON activities ((priority_departments != '[]'));
```

### Optional Column: `activity_registrations.is_priority`

```sql
-- Optional: Cache priority status at registration time
ALTER TABLE activity_registrations 
ADD COLUMN is_priority BOOLEAN NOT NULL DEFAULT FALSE;

-- Index for finalization query
CREATE INDEX idx_registrations_priority 
ON activity_registrations (activity_id, is_priority, registered_at);
```

---

## 🔄 API Changes

### Modified Endpoints

| Endpoint | Change |
|----------|--------|
| `POST /activities` | Accept `priority_departments` in request |
| `GET /activities/{id}` | Return `priority_departments` and `is_priority_activity` |
| `GET /activities/{id}/for-student` | Return priority-aware status |
| `POST /activities/{id}/register` | Return priority-aware response |

### Response Changes

**Activity Response:**
```json
{
  "id": 123,
  "title": "Tech Innovation Workshop",
  "priority_departments": ["AI", "CST", "IT"],
  "is_priority_activity": true,
  ...
}
```

**Registration Response (Priority Activity):**
```json
{
  "status": "PENDING_PRIORITY",
  "ticket_number": 42,
  "registered_at": "2026-01-31T10:00:00Z",
  "message": "Registered! Final position determined at Feb 15, 2026 18:00.",
  "is_priority_activity": true,
  "is_student_priority": false,
  "final_position_at": "2026-02-15T18:00:00Z"
}
```

---

## ⏰ Scheduler Job Design

### Job: `finalize_priority_registrations`

**Trigger:** At `registration_close` time

**What it does:**

```
1. Fetch all REGISTERED students for the activity (with their departments)
2. Sort by:
   - is_priority DESC (priority departments first)
   - registered_at ASC (earlier registration wins within same priority)
3. Determine final positions:
   - Top max_participants → CONFIRMED
   - Rest → WAITLIST (or REJECTED if no waitlist)
4. Update database statuses
5. Update Redis (for consistency)
6. Send notifications to students
```

**Example:**

Activity: max_participants = 3, priority_departments = ["AI", "CST"]

| Student | Department | Registered At | Original Position | Final Position |
|---------|------------|---------------|-------------------|----------------|
| Alice | Business | 10:00 | 1 | 4 (Waitlist) |
| Bob | AI | 10:05 | 2 | 1 ✅ |
| Carol | CST | 10:10 | 3 | 2 ✅ |
| Dave | Business | 10:15 | 4 | 5 (Waitlist) |
| Eve | AI | 10:20 | 5 | 3 ✅ |

---

## 🎨 UX Flow (Hybrid Option 5)

### Normal Activity (No Priority)

```
Student registers → Gets position #5 → Position is FINAL → ✅
```

**Response:**
```json
{
  "status": "REGISTERED",
  "ticket_number": 5,
  "message": "Successfully registered! You are #5."
}
```

### Priority Activity

```
Student registers → Gets ticket #5 → Status: PENDING_PRIORITY → 
→ At registration close → Final sort → Status: CONFIRMED #3 (or WAITLIST #2)
```

**Response (at registration):**
```json
{
  "status": "PENDING_PRIORITY",
  "ticket_number": 5,
  "message": "Registered! Final position determined when registration closes on Feb 15.",
  "is_priority_activity": true,
  "is_student_priority": false
}
```

**Response (after finalization):**
```json
{
  "status": "CONFIRMED",
  "final_position": 8,
  "message": "Congratulations! You've been confirmed for this activity."
}
```

---

## ✅ Testing Checklist

### Unit Tests

- [ ] `is_student_priority()` helper function
- [ ] Sorting logic: priority + timestamp
- [ ] Edge case: No priority registrants
- [ ] Edge case: All registrants are priority
- [ ] Edge case: Exactly at capacity
- [ ] Edge case: Empty priority_departments list

### Integration Tests

- [ ] Create activity with priority_departments
- [ ] Publish activity → job scheduled
- [ ] Registration → correct response for priority activity
- [ ] Job execution → correct final ordering
- [ ] Server restart → job rescheduled

### E2E Tests

- [ ] Full flow: Create → Publish → Register → Finalize → Check status

---

## 🚀 Migration Strategy

### Step 1: Database Migration
```bash
alembic revision --autogenerate -m "add_priority_departments_to_activities"
alembic upgrade head
```

### Step 2: Deploy Backend
- All new code is backwards compatible
- Empty `priority_departments` = normal FCFS behavior

### Step 3: Update Frontend
- Show priority departments on activity cards
- Show appropriate status for priority activities

### Step 4: Monitor
- Watch scheduler logs for finalization jobs
- Check finalization results

---

## 📝 Notes for Implementation

### Performance Considerations

1. **Finalization query** joins Activity → Registration → Student
   - Add index on `(activity_id, status, registered_at)`
   - Consider caching `is_priority` at registration time

2. **Registration endpoint** may need DB query for student department
   - Only for priority activities (rare)
   - Can optimize later by adding department to JWT claims

### Future Enhancements

1. **Tiered priority** (multiple priority levels)
2. **Reserved slots** (guaranteed spots for priority majors)
3. **Priority expiry** (priority only applies for first N hours)
4. **Notifications** at finalization

---

## 📚 Related Files for Reference

- Current scheduler pattern: [app/services/scheduler_service.py](../../app/services/scheduler_service.py)
- Current registration flow: [app/services/registration_service.py](../../app/services/registration_service.py)
- Activity model: [app/models/activity.py](../../app/models/activity.py)
- Redis Lua script (NO CHANGES): [app/core/lua_scripts.py](../../app/core/lua_scripts.py)
- Worker: [app/workers/registration_worker.py](../../app/workers/registration_worker.py)
