# Activities

## Summary

Activities are events organized by student organizations. They follow a lifecycle from draft to completion, support multi-day sessions, attendance tracking, and stamp rules for rewarding participation.

---

## Problem

- Organizations need to create and manage events
- Events can span multiple days with different sessions
- Students need to register and track their participation
- System needs rules for awarding participation stamps

---

## Solution

A structured activity system with:
- Draft → Published → Completed lifecycle
- Multi-day support via sessions
- Registration with capacity limits and waitlist
- Configurable stamp rules for rewarding attendance

---

## Activity Lifecycle

```
┌──────────┐     publish      ┌───────────┐     time passes     ┌───────────┐
│  DRAFT   │ ───────────────> │ PUBLISHED │ ─────────────────> │ COMPLETED │
└──────────┘                  └───────────┘                     └───────────┘
     │                              │
     │ cancel                       │ cancel
     ▼                              ▼
┌───────────┐                 ┌───────────┐
│ CANCELLED │                 │ CANCELLED │
└───────────┘                 └───────────┘
```

### States

| Status | Description | Allowed Actions |
|--------|-------------|-----------------|
| **DRAFT** | Being configured | Add sessions, add stamp rules, edit, publish |
| **PUBLISHED** | Open for registration | Student registration, attendance tracking |
| **CANCELLED** | Event cancelled | None (terminal state) |
| **COMPLETED** | Event finished | View history, issue certificates |

---

## User Flows

### President: Create Activity

```
1. President opens organization dashboard
2. Clicks "Create Activity"
3. Fills in activity details:
   - Title, description, category
   - Start/end dates
   - Location
   - Registration period
   - Capacity (optional)
   - Waitlist enabled? (optional)
4. Activity created in DRAFT status
5. President adds sessions (days)
6. President adds stamp rules
7. President clicks "Publish"
8. Activity becomes visible to students
```

### President: Add Sessions

```
1. President opens DRAFT activity
2. Clicks "Add Session"
3. Enters session details:
   - Date (within activity date range)
   - Title (optional)
   - Start/end time
   - Location (if different from activity)
4. Session created
5. Repeat for each day of activity
```

### President: Configure Stamp Rules

```
1. President opens DRAFT activity
2. Clicks "Add Stamp Rule"
3. Selects rule type:
   - SESSION_RANGE: Attend X of Y sessions
   - ALL_SESSIONS: Attend every session
   - PER_SESSION: One stamp per session
   - MANUAL: President awards manually
4. Configures rule parameters
5. Rule saved
```

### Student: Browse Activities

```
1. Student opens "Activities" page
2. System shows PUBLISHED activities
3. Student can filter by:
   - Organization
   - Category
   - Date range
4. Student selects activity to view details
```

---

## Data Model

### Activity

```python
class Activity:
    id: int
    org_id: int              # FK → Organization
    created_by: str          # FK → User
    
    # Info
    title: str
    description: str
    category: str            # e.g., "Technology", "Sports"
    location: str
    type: ActivityType       # GENERAL or COMPETITION
    
    # Capacity
    max_participants: int    # NULL = unlimited
    has_waitlist: bool
    waitlist_max: int        # NULL = unlimited
    
    # Registration Period
    registration_open: datetime
    registration_close: datetime
    
    # Activity Period
    start_date: datetime
    end_date: datetime
    
    # Status
    status: ActivityStatus   # DRAFT, PUBLISHED, CANCELLED, COMPLETED
    published_at: datetime
    
    # Timestamps
    created_at: datetime
    updated_at: datetime
```

### ActivitySession

```python
class ActivitySession:
    id: int
    activity_id: int         # FK → Activity
    session_number: int      # Order: 1, 2, 3...
    date: date               # Session date
    title: str               # Optional title
    description: str
    start_time: time
    end_time: time
    location: str            # Override activity location
    created_at: datetime
```

### StampRule

```python
class StampRule:
    id: int
    activity_id: int         # FK → Activity
    name: str                # Rule name
    type: StampRuleType      # SESSION_RANGE, ALL_SESSIONS, etc.
    description: str
    
    # For SESSION_RANGE type
    from_session: int        # Start of range
    to_session: int          # End of range
    required_sessions: int   # How many must attend
    
    is_active: bool
    created_at: datetime
```

---

## API Endpoints

### Create Activity

```http
POST /api/activities
Authorization: Basic <president-credentials>
Content-Type: application/json

{
  "org_id": 1,
  "title": "Tech Workshop Series",
  "description": "Learn web development in 3 days",
  "category": "Technology",
  "location": "Room 101",
  "type": "GENERAL",
  "max_participants": 50,
  "has_waitlist": true,
  "required_platform_for_competition": null,
  "registration_open": "2024-02-01T00:00:00Z",
  "registration_close": "2024-02-10T23:59:59Z",
  "start_date": "2024-02-15T09:00:00Z",
  "end_date": "2024-02-17T17:00:00Z"
}
```

For coding competitions, set `required_platform_for_competition` to one of
`HACKERRANK`, `LEETCODE`, `CODEFORCES`, `CODECHEF`, or `CUSTOM`. Students must
have a matching linked competition profile before registering.

**Response**: `201 Created`
```json
{
  "id": 1,
  "org_id": 1,
  "title": "Tech Workshop Series",
  "status": "DRAFT",
  "start_date": "2024-02-15T09:00:00Z",
  "end_date": "2024-02-17T17:00:00Z",
  "created_at": "2024-01-20T10:00:00Z"
}
```

### Add Session

```http
POST /api/activities/{activity_id}/sessions
Authorization: Basic <president-credentials>
Content-Type: application/json

{
  "date": "2024-02-15",
  "title": "Day 1: HTML & CSS",
  "start_time": "09:00:00",
  "end_time": "17:00:00"
}
```

**Response**: `201 Created`
```json
{
  "id": 1,
  "activity_id": 1,
  "session_number": 1,
  "date": "2024-02-15",
  "title": "Day 1: HTML & CSS",
  "start_time": "09:00:00",
  "end_time": "17:00:00"
}
```

### Add Stamp Rule

```http
POST /api/activities/{activity_id}/stamp-rules
Authorization: Basic <president-credentials>
Content-Type: application/json

{
  "name": "Completion Stamp",
  "type": "SESSION_RANGE",
  "description": "Attend at least 2 of 3 sessions",
  "from_session": 1,
  "to_session": 3,
  "required_sessions": 2
}
```

**Response**: `201 Created`
```json
{
  "id": 1,
  "activity_id": 1,
  "name": "Completion Stamp",
  "type": "SESSION_RANGE",
  "from_session": 1,
  "to_session": 3,
  "required_sessions": 2,
  "is_active": true
}
```

### Publish Activity

```http
PATCH /api/activities/{activity_id}/publish
Authorization: Basic <president-credentials>
```

**Response**: `200 OK`
```json
{
  "id": 1,
  "status": "PUBLISHED",
  "published_at": "2024-01-25T14:00:00Z"
}
```

### List Activities

```http
GET /api/activities?status=PUBLISHED&org_id=1&skip=0&limit=20
Authorization: Basic <credentials>
```

**Response**: `200 OK`
```json
[
  {
    "id": 1,
    "title": "Tech Workshop Series",
    "status": "PUBLISHED",
    "start_date": "2024-02-15T09:00:00Z",
    "end_date": "2024-02-17T17:00:00Z"
  }
]
```

### Get Activity Details

```http
GET /api/activities/{activity_id}
Authorization: Basic <credentials>
```

**Response**: `200 OK`
```json
{
  "id": 1,
  "title": "Tech Workshop Series",
  "description": "Learn web development in 3 days",
  "status": "PUBLISHED",
  "sessions": [
    {
      "id": 1,
      "session_number": 1,
      "date": "2024-02-15",
      "title": "Day 1: HTML & CSS"
    },
    {
      "id": 2,
      "session_number": 2,
      "date": "2024-02-16",
      "title": "Day 2: JavaScript"
    }
  ],
  "stamp_rules": [
    {
      "id": 1,
      "name": "Completion Stamp",
      "type": "SESSION_RANGE",
      "required_sessions": 2
    }
  ]
}
```

---

## Stamp Rule Types

### SESSION_RANGE

Attend X sessions within a specified range.

```json
{
  "type": "SESSION_RANGE",
  "from_session": 1,
  "to_session": 5,
  "required_sessions": 3
}
```
*"Attend at least 3 of sessions 1-5"*

### ALL_SESSIONS

Must attend every session.

```json
{
  "type": "ALL_SESSIONS"
}
```
*"Attend all sessions to earn stamp"*

### PER_SESSION

One stamp per session attended.

```json
{
  "type": "PER_SESSION"
}
```
*"Earn one stamp for each session attended"*

### MANUAL

President manually awards stamps.

```json
{
  "type": "MANUAL"
}
```
*"President decides who gets stamps"*

---

## Business Rules

### Activity Creation

| Rule | Description |
|------|-------------|
| President/Admin only | Must be president of org or admin |
| Valid dates | end_date must be after start_date |
| Registration dates | registration_close before start_date |
| Draft status | New activities start as DRAFT |

### Session Creation

| Rule | Description |
|------|-------------|
| Within activity dates | Session date must be between start/end |
| No duplicates | One session per date |
| Sequential numbers | Session numbers auto-increment |
| Draft only | Cannot add sessions after publishing |

### Publishing

| Rule | Description |
|------|-------------|
| Requires sessions | Must have at least one session |
| One-way | Cannot unpublish once published |
| Sets timestamp | published_at is set automatically |

---

## Validations

### Activity

- Title: 1-255 characters
- max_participants: NULL or positive integer
- waitlist_max: NULL or positive integer
- start_date < end_date
- registration_open < registration_close

### Session

- Date must be within activity date range
- No duplicate dates per activity
- start_time < end_time (if provided)

### Stamp Rule

- SESSION_RANGE: from_session ≤ to_session
- SESSION_RANGE: required_sessions ≤ (to - from + 1)
- required_sessions > 0

---

## Error Responses

### 404 Not Found

```json
{
  "detail": "Activity with id 99 not found"
}
```

### 400 Bad Request

Invalid state transition:
```json
{
  "detail": "Activity must be in DRAFT status to add sessions"
}
```

No sessions:
```json
{
  "detail": "Activity must have at least one session to publish"
}
```

Duplicate session date:
```json
{
  "detail": "Session already exists for date 2024-02-15"
}
```

### 403 Forbidden

Not authorized:
```json
{
  "detail": "You can only modify activities you created"
}
```

---

## Integration Points

### Registration

After publishing, students can register via:
- `POST /api/activities/{id}/register`
- `POST /api/activities/{id}/withdraw`

See [Registration](./registration.md) for details.

### Attendance

Sessions support attendance tracking via:
- `POST /api/attendance/sessions/{id}/windows`
- `POST /api/attendance/scan`

See [Attendance](./attendance.md) for details.

### Stamps

Stamps are issued based on stamp rules and attendance records:
- Automatic: System evaluates rules after attendance
- Manual: President issues via stamp endpoint

---

## Related Documentation

- [Organizations](./organizations.md)
- [Registration & Waitlist](./registration.md)
- [Attendance](./attendance.md)
- [Background Jobs](./background-jobs.md)
