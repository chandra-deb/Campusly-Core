# ADR-0004: Student Registration Status Calculation

## Status

Accepted

## Date

2025-12-10

## Context

When a student views an activity, the frontend needs to determine what action button to show:
- "Register" — if they can register
- "Withdraw" — if they're already registered
- "Join Waitlist" — if activity is full but waitlist has space
- "Leave Waitlist" — if they're on the waitlist
- Disabled button — if no action is possible (closed, ended, full, etc.)

### The Problem

This requires checking multiple factors:
1. Activity status (PUBLISHED? ACTIVE? CANCELLED?)
2. Activity dates (has it ended?)
3. Registration window (is it open?)
4. Student's registration record (REGISTERED? WITHDRAWN? CANCELLED?)
5. Student's waitlist entry (WAITING? PROMOTED?)
6. Activity capacity (seats available?)
7. Waitlist capacity (waitlist has space?)

**Options considered:**

1. **Frontend calculates status** — Make multiple API calls, implement logic in Flutter
2. **Backend returns boolean flags** — `can_register`, `can_withdraw`, etc.
3. **Backend returns single status enum** — One clear value like `NOT_REGISTERED`, `REGISTERED`, etc.
4. **Store status in database** — Persist the calculated status

## Decision

**Option 3: Backend returns a single status enum (`StudentRegistrationStatusForActivity`)**

### Reasons

1. **Single source of truth** — Business logic stays in backend, not duplicated in Flutter
2. **Simple for frontend** — Just switch on the status enum to show correct UI
3. **Extensible** — Easy to add new statuses without breaking frontend
4. **Efficient** — One API call returns everything needed
5. **Consistent** — Same logic applies regardless of platform (Flutter, web, etc.)

### Status Values

| Status | Meaning |
|--------|---------|
| `NOT_REGISTERED` | Can register |
| `REGISTERED` | Can withdraw |
| `WAITLISTED` | On waitlist (includes position) |
| `CAPACITY_FULL` | Can join waitlist |
| `WAITLIST_FULL` | No action available |
| `REGISTRATION_CLOSED` | Registration deadline passed |
| `ACTIVITY_ENDED` | Activity is over |
| `NOT_AVAILABLE` | Activity not published |
| `PREVIOUSLY_WITHDRAWN` | Cannot re-register |

### Why NOT Store in Database?

The status depends on:
- **Current time** — Registration window, activity dates
- **Activity state** — Can change (PUBLISHED → ACTIVE → COMPLETED)
- **Registration counts** — Changes as others register/withdraw

Storing it would require:
- Constant recalculation on every registration change
- Time-based triggers for deadline changes
- Risk of stale/inconsistent data

**Calculating on-demand is simpler and always accurate.**

## Implementation

### Enum Location
`app/models/enums.py` → `StudentRegistrationStatusForActivity`

### Service Method
`app/services/activity_service.py` → `get_student_registration_status()`

### Response Schema
```python
class StudentRegistrationStatusResponse(BaseModel):
    status: StudentRegistrationStatusForActivity
    waitlist_position: Optional[int]  # Only set when WAITLISTED
```

### API Endpoint
`GET /activities/{activity_id}/for-student`

Returns `ActivityDetailWithStatusResponse` — all activity details plus registration status.

## Decision Tree

The status is calculated in this **exact order**:

1. Activity not PUBLISHED/ACTIVE → `NOT_AVAILABLE`
2. Activity end_date passed → `ACTIVITY_ENDED`
3. Registration closed → `REGISTRATION_CLOSED`
4. Student has WITHDRAWN registration → `PREVIOUSLY_WITHDRAWN`
5. Student has REGISTERED status → `REGISTERED`
6. Student has WAITING waitlist entry → `WAITLISTED`
7. Seats available → `NOT_REGISTERED`
8. Seats full + waitlist has space → `CAPACITY_FULL`
9. Otherwise → `WAITLIST_FULL`

**Order matters!** We check withdrawal before registration to handle edge cases.

## Consequences

### Positive

- Frontend code is simple — just switch on status enum
- Business rules are centralized in backend
- Easy to add new statuses (e.g., `REGISTRATION_NOT_OPEN_YET`)
- Consistent behavior across all clients
- `waitlist_position` is included when relevant

### Negative

- Additional database queries per request (registration check, waitlist check, counts)
- Must remember to use this endpoint, not the generic `GET /activities/{id}`

### Mitigations

- Queries are optimized with indexes on `(activity_id, student_id)`
- Activity object can be passed to avoid duplicate fetch
- Clear API naming: `/for-student` suffix indicates student-specific data

## Related

- [Registration & Waitlist System](../features/registration.md)
- [Activities API Documentation](../api/activities_api_flutter.md)
