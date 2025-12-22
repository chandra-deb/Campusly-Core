# Registration & Waitlist System

## Summary

Students can register for published activities. When an activity is full, students join a waitlist and are auto-promoted when spots open.

## Problem

- Activities have limited capacity (`max_participants`)
- Students need a fair way to queue when activities are full
- The system should auto-promote students when spots open
- Waitlist entries should expire when registration closes

## Solution

A two-tier system:
1. **Registration** - Direct enrollment when spots available
2. **Waitlist** - FIFO queue when activity is full, with auto-promotion

---

## User Flow

### Registration Flow

```
Student wants to register for Activity X
              │
              ▼
    Is registration period open?
         (NOW between registration_start and registration_end)
              │
         ┌────┴────┐
         │ NO      │ YES
         ▼         ▼
    Error:      Is activity full?
    "Registration   (current_count >= max_participants)
     not open"      │
              ┌─────┴─────┐
              │ NO        │ YES
              ▼           ▼
         Create        Add to Waitlist
         Registration  (position = last + 1)
              │           │
              ▼           ▼
         Status:       Status:
         REGISTERED    WAITING
```

### Waitlist Promotion Flow

```
Student A withdraws from Activity X
              │
              ▼
    Spot opens up (current_count < max_participants)
              │
              ▼
    Get first WAITING entry from waitlist
    (ORDER BY position ASC LIMIT 1)
              │
              ▼
    Create Registration for that student
              │
              ▼
    Update waitlist entry status → PROMOTED
              │
              ▼
    (Future) Notify promoted student
```

### Waitlist Expiration Flow

```
Activity registration_end time arrives
              │
              ▼
    APScheduler job fires:
    expire_waitlist_for_activity(activity_id)
              │
              ▼
    UPDATE all waitlist entries
    SET status = 'expired'
    WHERE activity_id = X AND status = 'waiting'
              │
              ▼
    (Future) Notify expired waitlisters
```

---

## Database Models

### ActivityRegistration

```python
class ActivityRegistration:
    id: int
    activity_id: int          # FK → Activity
    student_id: int           # FK → Student
    status: RegistrationStatus  # REGISTERED, WITHDRAWN, CANCELLED
    registered_at: datetime
```

**Unique Constraint:** One registration per student per activity

### RegistrationWaitlist

```python
class RegistrationWaitlist:
    id: int
    activity_id: int          # FK → Activity
    student_id: int           # FK → Student
    position: int             # Queue position (1, 2, 3...)
    status: WaitlistStatus    # WAITING, PROMOTED, EXPIRED, CANCELLED
    joined_at: datetime
```

**Unique Constraint:** One waitlist entry per student per activity

---

## Status Enums

### RegistrationStatus

| Status | Description |
|--------|-------------|
| `REGISTERED` | Active registration |
| `WITHDRAWN` | Student withdrew voluntarily |
| `CANCELLED` | Cancelled by admin/president |

### WaitlistStatus

| Status | Description |
|--------|-------------|
| `WAITING` | In queue, waiting for spot |
| `PROMOTED` | Spot opened, promoted to registered |
| `EXPIRED` | Registration period closed |
| `CANCELLED` | Student cancelled waitlist request |

---

## Waitlist Lifecycle

```
                    ┌─────────────────┐
                    │     WAITING     │
                    └────────┬────────┘
                             │
         ┌───────────────────┼───────────────────┐
         │                   │                   │
         ▼                   ▼                   ▼
   ┌───────────┐      ┌───────────┐      ┌───────────┐
   │ PROMOTED  │      │  EXPIRED  │      │ CANCELLED │
   │           │      │           │      │           │
   │ Spot      │      │ Reg time  │      │ Student   │
   │ opened    │      │ ended     │      │ cancelled │
   └───────────┘      └───────────┘      └───────────┘
```

---

## Business Rules

### Registration Rules

1. **Registration Period:** Student can only register between `registration_start` and `registration_end`
2. **No Duplicates:** One registration per student per activity
3. **Capacity Check:** If `current_count >= max_participants`, add to waitlist instead

### Waitlist Rules

1. **FIFO Order:** First come, first served (based on `position`)
2. **Auto-Promotion:** When spot opens, next in queue is auto-promoted
3. **Expiration:** All `WAITING` entries expire when registration closes
4. **No Double Entry:** Student cannot be both registered AND on waitlist

### Withdrawal Rules

1. Student can withdraw any time before activity starts
2. Withdrawal opens a spot → triggers auto-promotion
3. Withdrawn students cannot re-register (business decision - TBD)

---

## Position Management

### How Positions Are Assigned

```python
# When adding to waitlist
new_position = (
    SELECT COALESCE(MAX(position), 0) + 1 
    FROM waitlist 
    WHERE activity_id = X
)
```

### Position After Promotion

When a student is promoted, their position remains (for historical record), but their status changes to `PROMOTED`.

Remaining `WAITING` entries keep their original positions - no reordering needed since we always query `ORDER BY position ASC`.

---

## Automatic Expiration

Waitlist entries are automatically expired when registration closes. This is handled by a **scheduled background job**.

See: [Background Jobs](./background-jobs.md) for implementation details.

**Key Points:**
- Job is scheduled when activity is published
- Runs exactly at `registration_end` timestamp
- Marks all `WAITING` entries as `EXPIRED`
- Future: Sends notifications to affected students

---

## API Endpoints

| Method | Endpoint | Description |
|--------|----------|-------------|
| POST | `/activities/{id}/register` | Register or join waitlist |
| DELETE | `/activities/{id}/register` | Withdraw registration |
| GET | `/activities/{id}/waitlist` | View waitlist (president) |
| GET | `/me/registrations` | Student's registrations |
| GET | `/me/waitlist` | Student's waitlist entries |

---

## Edge Cases

| Scenario | Handling |
|----------|----------|
| Student already registered | Return error: "Already registered" |
| Student already on waitlist | Return error: "Already on waitlist" |
| Registration closed | Return error: "Registration not open" |
| Activity full | Add to waitlist |
| Last spot taken during request | Use database locking (SELECT FOR UPDATE) |
| Multiple withdrawals at once | Each triggers separate promotion |

---

## Future Enhancements

| Feature | Status | Description |
|---------|--------|-------------|
| Notifications | ⏳ Planned | Notify on promotion/expiration |
| ~~Waitlist position display~~ | ✅ Done | "You are #3 in line" |
| Re-registration option | ❌ No | Students who withdraw cannot re-register |
| ~~Waitlist limit~~ | ✅ Done | `waitlist_max` field on Activity |

---

## Student Registration Status

### Summary

A calculated status that tells the student what action they can take on an activity. This is NOT stored in the database — it's computed on-the-fly based on multiple factors.

### Problem

When a student views an activity, the frontend needs to know:
- Can they register?
- Are they already registered?
- Are they on the waitlist? What position?
- Is the activity full? Can they join waitlist?
- Is registration closed? Did the activity end?

Without a unified status, the frontend would need to make multiple API calls and implement complex business logic.

### Solution

A single endpoint `GET /activities/{id}/for-student` returns all activity details plus a `registration_status` object with a clear status enum.

---

### Status Enum: `StudentRegistrationStatusForActivity`

| Status | Meaning | UI Action |
|--------|---------|-----------|
| `NOT_REGISTERED` | Seats available, student can register | Show **"Register"** button |
| `REGISTERED` | Student has active registration | Show **"Withdraw"** button |
| `WAITLISTED` | Student is on waitlist | Show **"Leave Waitlist"** + position |
| `CAPACITY_FULL` | Activity full, waitlist has space | Show **"Join Waitlist"** button |
| `WAITLIST_FULL` | Activity AND waitlist both full | Show **disabled** button |
| `REGISTRATION_CLOSED` | Registration deadline passed | Show **disabled** button |
| `ACTIVITY_ENDED` | Activity end_date passed | Show **disabled** button |
| `NOT_AVAILABLE` | Activity not PUBLISHED/ACTIVE | Show **disabled** button |
| `PREVIOUSLY_WITHDRAWN` | Student withdrew, cannot re-register | Show **disabled** button |

---

### Decision Tree

The status is calculated in this **exact order** (order matters!):

```
┌─────────────────────────────────────────────────────────────────┐
│                    DECISION TREE                                │
├─────────────────────────────────────────────────────────────────┤
│                                                                 │
│  1. Is activity PUBLISHED or ACTIVE?                            │
│     └─ NO  → NOT_AVAILABLE                                      │
│                                                                 │
│  2. Has activity end_date passed?                               │
│     └─ YES → ACTIVITY_ENDED                                     │
│                                                                 │
│  3. Has registration_close passed?                              │
│     └─ YES → REGISTRATION_CLOSED                                │
│                                                                 │
│  4. Does student have a WITHDRAWN registration?                 │
│     └─ YES → PREVIOUSLY_WITHDRAWN                               │
│                                                                 │
│  5. Does student have a REGISTERED status?                      │
│     └─ YES → REGISTERED                                         │
│                                                                 │
│  6. Does student have a WAITING waitlist entry?                 │
│     └─ YES → WAITLISTED (with position)                         │
│                                                                 │
│  7. Are seats available? (count < max_participants OR unlimited)│
│     └─ YES → NOT_REGISTERED                                     │
│                                                                 │
│  8. Is waitlist enabled AND has space?                          │
│     └─ YES → CAPACITY_FULL                                      │
│                                                                 │
│  9. Otherwise:                                                  │
│     └─ WAITLIST_FULL                                            │
│                                                                 │
└─────────────────────────────────────────────────────────────────┘
```

---

### Response Schema

```python
class StudentRegistrationStatusResponse:
    status: StudentRegistrationStatusForActivity  # The enum value
    waitlist_position: Optional[int]              # Only set when WAITLISTED
```

**Design Decision:** We keep this minimal. The frontend derives action buttons from the status enum:
- `status == NOT_REGISTERED` → can register
- `status == REGISTERED` → can withdraw
- `status == WAITLISTED` → can leave waitlist
- `status == CAPACITY_FULL` → can join waitlist
- All other statuses → no action available

---

### API Endpoint

**`GET /activities/{activity_id}/for-student`**

**Permission:** Student only

**Returns:** `ActivityDetailWithStatusResponse`
- All fields from `ActivityDetailResponse` (sessions, stamp_rules, etc.)
- Plus `registration_status` object

**Example Response:**
```json
{
  "id": 1,
  "title": "Winter Coding Bootcamp",
  "sessions": [...],
  "stamp_rules": [...],
  "registration_status": {
    "status": "WAITLISTED",
    "waitlist_position": 3
  }
}
```

---

### Implementation Location

| Component | File |
|-----------|------|
| Enum | `app/models/enums.py` → `StudentRegistrationStatusForActivity` |
| Service | `app/services/activity_service.py` → `get_student_registration_status()` |
| Schema | `app/schemas/activity.py` → `StudentRegistrationStatusResponse` |
| Endpoint | `app/api/endpoints/activities.py` → `get_activity_for_student()` |

---

### Business Rules

1. **Withdrawn students cannot re-register** — This is permanent. Once a student withdraws, they see `PREVIOUSLY_WITHDRAWN` forever for that activity.

2. **CANCELLED registrations are ignored** — If admin cancelled a student's registration, they can register again (treated as never registered).

3. **Activity must be PUBLISHED or ACTIVE** — Students can't see registration status for DRAFT, COMPLETED, ARCHIVED, or CANCELLED activities.

4. **Order of checks matters** — We check withdrawal BEFORE checking if they're registered. This handles edge cases where database might have stale data.

---

### Why Not Store This Status?

The status is **calculated, not stored** because it depends on:
- Current time (registration window, activity dates)
- Activity state (can change: PUBLISHED → ACTIVE → COMPLETED)
- Registration counts (changes as others register/withdraw)

Storing it would require constant updates and risk inconsistency.

---

## Public Participants View

### Summary

Any authenticated user can view who's participating in an activity. This is a separate, privacy-conscious endpoint distinct from the president's full registration management view.

### Problem

The original `/registrations` endpoint was designed for presidents to manage registrations — it includes sensitive data like student IDs, emails, and timestamps. But students wanted to see "who's going to this activity?" before deciding to register.

Using the same endpoint would:
1. Expose sensitive data to all students
2. Require loosening permissions on a management endpoint
3. Mix read-only viewing with management functionality

### Solution

A new endpoint `GET /activities/{id}/participants` that:
- Is accessible by **any authenticated user** (students, presidents, admins)
- Returns **minimal, privacy-conscious data** (name + department only)
- Includes waitlist for transparency (during testing phase)
- Is strictly read-only

---

### Data Comparison

| Field | `/registrations` (President) | `/participants` (Any User) |
|-------|------------------------------|---------------------------|
| Student ID | ✅ Yes | ❌ No |
| Student Name | ✅ Yes | ✅ Yes |
| Department | ✅ Yes | ✅ Yes |
| Email | ✅ Yes | ❌ No |
| Phone | ✅ Yes | ❌ No |
| Registration Time | ✅ Yes | ❌ No |
| Status (withdrawn, etc.) | ✅ Yes | ❌ No (only REGISTERED shown) |
| Waitlist | ✅ Yes | ✅ Yes (position only) |

---

### Response Schema

```python
class ActivityParticipantsResponse:
    activity_id: int
    activity_title: str
    max_participants: Optional[int]
    
    # Confirmed participants (REGISTERED status only)
    participants: List[PublicParticipantInfo]  # name, department only
    participant_count: int
    
    # Waitlist (for transparency)
    waitlist_enabled: bool
    waitlist: List[PublicWaitlistEntry]  # position, name, department
    waitlist_count: int
    
    # Convenience fields
    available_spots: Optional[int]  # null if unlimited
    is_full: bool
```

---

### Waitlist Position Calculation

**Important:** Waitlist positions are calculated dynamically using FIFO ordering based on `joined_at` timestamp. Positions are not stored in the database.

```python
# Position calculation logic:
# For a student on the waitlist:
position = (
    COUNT(*) FROM registration_waitlist 
    WHERE activity_id = ? 
      AND status = 'WAITING'
      AND joined_at < (student's joined_at)
) + 1
```

**Why?** 
- Positions are always accurate and sequential (1, 2, 3, ...) with no gaps
- No need to update positions when students are promoted or leave
- True FIFO ordering ensures fair queue management
- Eliminates stale position data issues

---

### Business Rules

| Rule | Description |
|------|-------------|
| **Only REGISTERED shown** | Withdrawn and cancelled registrations are NOT included in participants |
| **Only WAITING shown** | Promoted and expired waitlist entries are NOT included |
| **Waitlist visible** | Included for transparency during testing (may be hidden in production) |
| **No sensitive data** | No IDs, emails, phones, or timestamps |
| **FIFO positions** | Waitlist ordered by `joined_at`, not stored `position` |

---

### API Endpoint

**`GET /activities/{activity_id}/participants`**

**Permission:** 🔵 Any authenticated user

**Returns:** `ActivityParticipantsResponse`

**Example Response:**
```json
{
  "activity_id": 9,
  "activity_title": "Winter Coding Bootcamp",
  "max_participants": 50,
  "participants": [
    {"student_name": "John Doe", "student_department": "CST"},
    {"student_name": "Jane Smith", "student_department": "EE"}
  ],
  "participant_count": 2,
  "waitlist_enabled": true,
  "waitlist": [],
  "waitlist_count": 0,
  "available_spots": 48,
  "is_full": false
}
```

---

### Implementation Location

| Component | File |
|-----------|------|
| Schemas | `app/schemas/registration.py` |
| Service | `app/services/registration_service.py` → `get_activity_participants()` |
| Endpoint | `app/api/endpoints/activities.py` |

---

### Data Consistency Rules

The convenience fields must be logically consistent:

| Scenario | `is_full` | `available_spots` | `waitlist_count` |
|----------|-----------|-------------------|------------------|
| Has space | `false` | > 0 | **must be 0** |
| Full, waitlist has entries | `true` | 0 | > 0 |
| Full, no waitlist | `true` | 0 | 0 |
| Unlimited capacity | `false` | `null` | 0 |

**Key Invariant:** If `available_spots > 0`, then `waitlist_count` must be 0. Students can only be on waitlist when the activity is full.

---

## Related Documentation

- [Async Registration](./async-registration.md) - High-concurrency registration architecture
- [Background Jobs](./background-jobs.md) - Waitlist expiration scheduling
- [Activities](./activities.md) - Activity lifecycle
- [API Documentation](../api/activities_api_flutter.md) - Full API reference
- [ADR-0005](../decisions/0005-public-participants-endpoint.md) - Design decision for this feature
