# Activities API Documentation for Flutter Developers

This documentation details the API endpoints for managing activities and registrations in the Campus Activity Management System (CAMS).

## Base URL
`https://api.cams-system.com/api/v1` (Replace with actual base URL)

## Authentication
All endpoints require HTTP Basic Authentication.
`Authorization: Basic <base64(email:password)>`

---

## 0. Get Current User Profile

**Endpoint:** `GET /auth/me`

**Description:**
Get the authenticated user's profile with all context needed for Flutter UI routing. This endpoint should be called after login to determine which dashboard to show.

**Response:** `MeResponse`

### For Admin User:
```json
{
  "id": "550e8400-e29b-41d4-a716-446655440000",
  "email": "admin@university.edu",
  "name": "Admin User",
  "user_type": "ADMIN",
  "is_active": true,
  "created_at": "2024-01-15T10:00:00",
  "last_login": "2024-12-03T09:30:00",
  "student_profile": null,
  "organization_roles": []
}
```

### For Student (No Organization Role):
```json
{
  "id": "550e8400-e29b-41d4-a716-446655440001",
  "email": "student@university.edu",
  "name": "John Doe",
  "user_type": "STUDENT",
  "is_active": true,
  "created_at": "2024-01-15T10:00:00",
  "last_login": "2024-12-03T09:30:00",
  "student_profile": {
    "student_id": "STU2024001",
    "department": "Computer Science",
    "year": 3
  },
  "organization_roles": []
}
```

### For Student with President Role:
```json
{
  "id": "550e8400-e29b-41d4-a716-446655440002",
  "email": "president@university.edu",
  "name": "Jane Smith",
  "user_type": "STUDENT",
  "is_active": true,
  "created_at": "2024-01-15T10:00:00",
  "last_login": "2024-12-03T09:30:00",
  "student_profile": {
    "student_id": "STU2024002",
    "department": "Business",
    "year": 4
  },
  "organization_roles": [
    {
      "org_id": 5,
      "org_name": "Tech Club",
      "role": "PRESIDENT",
      "is_active": true
    }
  ]
}
```

### Flutter UI Routing Logic:

```dart
void determineUserView(MeResponse user) {
  if (user.userType == "ADMIN") {
    // Navigate to Admin Dashboard
    navigateTo(AdminDashboard());
  } 
  else if (user.userType == "STUDENT") {
    // Check if student is a president
    final presidentRole = user.organizationRoles.firstWhere(
      (role) => role.role == "PRESIDENT",
      orElse: () => null,
    );
    
    if (presidentRole != null) {
      // Student IS a president → Show President Dashboard
      navigateTo(PresidentDashboard(
        orgId: presidentRole.orgId,
        orgName: presidentRole.orgName,
      ));
    } else {
      // Regular student → Show Student Dashboard
      navigateTo(StudentDashboard());
    }
  }
}
```

### Response Schema:

| Field | Type | Description |
|---|---|---|
| `id` | `String` | User UUID |
| `email` | `String` | Email address |
| `name` | `String` | Full name |
| `user_type` | `String` | `"ADMIN"` or `"STUDENT"` |
| `is_active` | `bool` | Account status |
| `created_at` | `DateTime` | Account creation timestamp |
| `last_login` | `DateTime?` | Last login timestamp (nullable) |
| `student_profile` | `Object?` | Student profile (null for ADMIN) |
| `organization_roles` | `List<Object>` | List of org roles (empty if none) |

### Organization Role Object:

| Field | Type | Description |
|---|---|---|
| `org_id` | `int` | Organization ID |
| `org_name` | `String` | Organization name |
| `role` | `String` | `"PRESIDENT"`, `"VICE_PRESIDENT"`, or `"MEMBER"` |
| `is_active` | `bool` | Whether role is currently active |

---

## 1. List Activities

**Endpoint:** `GET /activities`

**Description:**
Fetch a list of activities with optional filtering. This is the main feed for students.

**Query Parameters:**
| Parameter | Type | Required | Description | Default |
|---|---|---|---|---|
| `skip` | `int` | No | Number of records to skip (pagination) | 0 |
| `limit` | `int` | No | Max records to return | 20 |
| `status` | `String` | No | Filter by status (`DRAFT`, `PUBLISHED`, `COMPLETED`, `CANCELLED`) | `PUBLISHED` |
| `org_id` | `int` | No | Filter by organization ID | `null` |

**Response:** `List<ActivityResponse>`

```json
[
  {
    "id": 1,
    "org_id": 101,
    "title": "Winter Coding Bootcamp",
    "description": "A 4-day intensive workshop...",
    "location": "Engineering Building, Room 301",
    "category": "Technology",
    "type": "WORKSHOP",
    "status": "PUBLISHED",
    "max_participants": 50,
    "current_participants": 12,
    "has_waitlist": true,
    "waitlist_max": 20,
    "registration_open": "2025-01-01T00:00:00",
    "registration_close": "2025-01-15T23:59:59",
    "start_date": "2025-01-20T09:00:00",
    "end_date": "2025-01-23T17:00:00",
    "created_at": "2024-12-01T10:00:00",
    "updated_at": "2024-12-01T10:00:00"
  }
]
```

---

## 2. Get Activity Details

**Endpoint:** `GET /activities/{activity_id}`

**Description:**
Get detailed information about a specific activity, including its sessions and stamp rules. This endpoint is for general viewing and does NOT include the student's personal registration status.

**Permission:** Any authenticated user

**Response:** `ActivityDetailResponse`

```json
{
  "id": 1,
  "org_id": 101,
  "title": "Winter Coding Bootcamp",
  "description": "...",
  "location": "Engineering Building, Room 301",
  "category": "Technology",
  "type": "WORKSHOP",
  "status": "PUBLISHED",
  "max_participants": 50,
  "has_waitlist": true,
  "waitlist_max": 20,
  "registration_open": "2025-01-01T00:00:00",
  "registration_close": "2025-01-15T23:59:59",
  "start_date": "2025-01-20T09:00:00",
  "end_date": "2025-01-23T17:00:00",
  "sessions": [
    {
      "id": 10,
      "activity_id": 1,
      "session_number": 1,
      "session_date": "2025-01-20",
      "total_windows": 2,
      "status": "SCHEDULED",
      "created_at": "2024-12-01T10:00:00"
    },
    {
      "id": 11,
      "activity_id": 1,
      "session_number": 2,
      "session_date": "2025-01-21",
      "total_windows": 2,
      "status": "SCHEDULED",
      "created_at": "2024-12-01T10:00:00"
    }
  ],
  "stamp_rules": [
    {
      "id": 5,
      "activity_id": 1,
      "rule_type": "ALL_SESSIONS",
      "name": "Perfect Attendance",
      "description": "Attend all sessions to get a stamp",
      "display_order": 1,
      "created_at": "2024-12-01T10:00:00"
    }
  ],
  "created_at": "2024-12-01T10:00:00",
  "updated_at": "2024-12-01T10:00:00",
  "published_at": "2024-12-02T08:00:00"
}
```

---

## 2.1. Get Activity Details for Student (with Registration Status)

**Endpoint:** `GET /activities/{activity_id}/for-student`

**Description:**
Get activity details along with the current student's personal registration status. This is the **primary endpoint for students** viewing an activity, as it tells them what action they can take (register, withdraw, join waitlist, etc.).

**Permission:** Student only

**Use Case:** When a student opens an activity page in the app, call this endpoint to:
1. Display activity information (sessions, stamp rules)
2. Show the correct action button based on `registration_status.status`

### Path Parameters

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `activity_id` | `int` | Yes | The activity ID |

### Response: `ActivityDetailWithStatusResponse`

Returns all fields from `ActivityDetailResponse` plus:

| Field | Type | Description |
|-------|------|-------------|
| `registration_status` | `Object` | Student's registration status |
| `registration_status.status` | `String` | The status enum (see table below) |
| `registration_status.waitlist_position` | `int?` | Position in waitlist (only when status is `WAITLISTED`) |

### Registration Status Values

| Status | Meaning | UI Action |
|--------|---------|-----------|
| `NOT_REGISTERED` | Student can register, seats available | Show **"Register"** button |
| `PENDING` | Registration request is being processed | Show **"Processing..."** spinner |
| `REGISTERED` | Student has an active registration | Show **"Withdraw"** button |
| `WAITLISTED` | Student is on the waitlist | Show **"Leave Waitlist"** button + position |
| `CAPACITY_FULL` | Activity full, but waitlist has space | Show **"Join Waitlist"** button |
| `WAITLIST_FULL` | Activity AND waitlist both full | Show **disabled** button ("Full") |
| `REGISTRATION_CLOSED` | Registration deadline passed | Show **disabled** button ("Registration Closed") |
| `ACTIVITY_ENDED` | Activity end_date has passed | Show **disabled** button ("Activity Ended") |
| `NOT_AVAILABLE` | Activity not PUBLISHED/ACTIVE | Show **disabled** button ("Not Available") |
| `PREVIOUSLY_WITHDRAWN` | Student withdrew, cannot re-register | Show **disabled** button ("Previously Withdrawn") |

### Example Response: Student Can Register

```json
{
  "id": 1,
  "org_id": 101,
  "title": "Winter Coding Bootcamp",
  "description": "A 4-day intensive workshop on modern web development",
  "location": "Engineering Building, Room 301",
  "category": "Technology",
  "type": "WORKSHOP",
  "status": "PUBLISHED",
  "max_participants": 50,
  "has_waitlist": true,
  "waitlist_max": 20,
  "registration_open": "2025-01-01T00:00:00",
  "registration_close": "2025-01-15T23:59:59",
  "start_date": "2025-01-20T09:00:00",
  "end_date": "2025-01-23T17:00:00",
  "sessions": [
    {
      "id": 10,
      "activity_id": 1,
      "session_number": 1,
      "session_date": "2025-01-20",
      "total_windows": 2,
      "status": "SCHEDULED",
      "created_at": "2024-12-01T10:00:00"
    }
  ],
  "stamp_rules": [
    {
      "id": 5,
      "activity_id": 1,
      "rule_type": "ALL_SESSIONS",
      "name": "Perfect Attendance",
      "description": "Attend all sessions to get a stamp",
      "display_order": 1,
      "created_at": "2024-12-01T10:00:00"
    }
  ],
  "created_at": "2024-12-01T10:00:00",
  "updated_at": "2024-12-01T10:00:00",
  "published_at": "2024-12-02T08:00:00",
  "registration_status": {
    "status": "NOT_REGISTERED",
    "waitlist_position": null
  }
}
```

### Example Response: Student is Waitlisted

```json
{
  "id": 1,
  "title": "Winter Coding Bootcamp",
  "...": "...(other fields)...",
  "registration_status": {
    "status": "WAITLISTED",
    "waitlist_position": 3
  }
}
```

### Example Response: Activity Full (Can Join Waitlist)

```json
{
  "id": 1,
  "title": "Winter Coding Bootcamp",
  "...": "...(other fields)...",
  "registration_status": {
    "status": "CAPACITY_FULL",
    "waitlist_position": null
  }
}
```

### Example Response: Student Previously Withdrew

```json
{
  "id": 1,
  "title": "Winter Coding Bootcamp",
  "...": "...(other fields)...",
  "registration_status": {
    "status": "PREVIOUSLY_WITHDRAWN",
    "waitlist_position": null
  }
}
```

### Error Responses

| Status Code | Error | Description |
|-------------|-------|-------------|
| 401 | Unauthorized | Missing or invalid authentication |
| 403 | Forbidden | User is not a student (e.g., Admin calling this endpoint) |
| 404 | Not Found | Activity with given ID does not exist |

### Flutter Implementation Example

```dart
// Model
class StudentRegistrationStatus {
  final String status;
  final int? waitlistPosition;
  
  StudentRegistrationStatus.fromJson(Map<String, dynamic> json)
    : status = json['status'],
      waitlistPosition = json['waitlist_position'];
  
  bool get canRegister => status == 'NOT_REGISTERED';
  bool get canWithdraw => status == 'REGISTERED';
  bool get canJoinWaitlist => status == 'CAPACITY_FULL';
  bool get canLeaveWaitlist => status == 'WAITLISTED';
  bool get isActionDisabled => [
    'WAITLIST_FULL',
    'REGISTRATION_CLOSED',
    'ACTIVITY_ENDED',
    'NOT_AVAILABLE',
    'PREVIOUSLY_WITHDRAWN'
  ].contains(status);
}

class ActivityDetailWithStatus extends ActivityDetail {
  final StudentRegistrationStatus registrationStatus;
  
  ActivityDetailWithStatus.fromJson(Map<String, dynamic> json)
    : registrationStatus = StudentRegistrationStatus.fromJson(json['registration_status']),
      super.fromJson(json);
}

// API Call
Future<ActivityDetailWithStatus> getActivityForStudent(int activityId) async {
  final response = await http.get(
    Uri.parse('$baseUrl/activities/$activityId/for-student'),
    headers: {'Authorization': 'Basic $credentials'},
  );
  
  if (response.statusCode == 200) {
    return ActivityDetailWithStatus.fromJson(jsonDecode(response.body));
  } else if (response.statusCode == 404) {
    throw ActivityNotFoundException();
  } else {
    throw ApiException(response.statusCode);
  }
}

// UI Widget
Widget buildActionButton(StudentRegistrationStatus status) {
  if (status.canRegister) {
    return ElevatedButton(
      onPressed: () => registerForActivity(),
      child: Text('Register'),
    );
  } else if (status.canWithdraw) {
    return OutlinedButton(
      onPressed: () => withdrawFromActivity(),
      style: OutlinedButton.styleFrom(foregroundColor: Colors.red),
      child: Text('Withdraw'),
    );
  } else if (status.canJoinWaitlist) {
    return ElevatedButton(
      onPressed: () => joinWaitlist(),
      child: Text('Join Waitlist'),
    );
  } else if (status.canLeaveWaitlist) {
    return Column(
      children: [
        Text('You are #${status.waitlistPosition} on the waitlist'),
        OutlinedButton(
          onPressed: () => leaveWaitlist(),
          child: Text('Leave Waitlist'),
        ),
      ],
    );
  } else {
    // Disabled states
    String buttonText;
    switch (status.status) {
      case 'WAITLIST_FULL':
        buttonText = 'Full';
        break;
      case 'REGISTRATION_CLOSED':
        buttonText = 'Registration Closed';
        break;
      case 'ACTIVITY_ENDED':
        buttonText = 'Activity Ended';
        break;
      case 'PREVIOUSLY_WITHDRAWN':
        buttonText = 'Previously Withdrawn';
        break;
      default:
        buttonText = 'Not Available';
    }
    return ElevatedButton(
      onPressed: null, // Disabled
      child: Text(buttonText),
    );
  }
}
```

### Decision Tree (Backend Logic)

The backend calculates status in this order:

1. **Activity not PUBLISHED/ACTIVE** → `NOT_AVAILABLE`
2. **Activity end_date passed** → `ACTIVITY_ENDED`
3. **Registration deadline passed** → `REGISTRATION_CLOSED`
4. **Student has WITHDRAWN registration** → `PREVIOUSLY_WITHDRAWN`
5. **Student has REGISTERED status** → `REGISTERED`
6. **Student has WAITING waitlist entry** → `WAITLISTED`
7. **Seats available** → `NOT_REGISTERED`
8. **Seats full + waitlist enabled + waitlist has space** → `CAPACITY_FULL`
9. **Seats full + (no waitlist OR waitlist full)** → `WAITLIST_FULL`

---

## 3. Create Activity (President Only)

**Endpoint:** `POST /activities`

**Description:**
Create a new activity in `DRAFT` status.

**Request Body:** `ActivityCreateRequest`

| Field | Type | Required | Description |
|---|---|---|---|
| `org_id` | `int` | Yes | Organization ID |
| `title` | `String` | Yes | Activity title (3-255 chars) |
| `description` | `String` | No | Detailed description |
| `location` | `String` | No | Location name |
| `category` | `String` | No | e.g., "Technology", "Sports" |
| `type` | `String` | Yes | `GENERAL`, `COMPETITION`, `WORKSHOP` |
| `max_participants` | `int` | No | Max capacity (null = unlimited) |
| `has_waitlist` | `bool` | No | Enable waitlist (default: false) |
| `waitlist_max` | `int` | No | Max waitlist size |
| `registration_open` | `DateTime` | No | ISO 8601 string |
| `registration_close` | `DateTime` | No | ISO 8601 string |
| `start_date` | `DateTime` | Yes | Activity start |
| `end_date` | `DateTime` | Yes | Activity end |
| `priority_departments` | `List<String>` | No | Departments prioritized during registration. Empty list = normal FCFS |
| `required_platform_for_competition` | `String` | No | Coding platform students must link before registering. Use `null`/omit for no requirement. Values: `HACKERRANK`, `LEETCODE`, `CODEFORCES`, `CODECHEF`, `CUSTOM` |

**Example Request:**
```json
{
  "org_id": 101,
  "title": "Hackathon 2025",
  "description": "Annual coding competition",
  "location": "Main Hall",
  "category": "Technology",
  "type": "COMPETITION",
  "max_participants": 100,
  "has_waitlist": true,
  "waitlist_max": 50,
  "registration_open": "2025-03-01T09:00:00Z",
  "registration_close": "2025-03-09T18:00:00Z",
  "start_date": "2025-03-10T09:00:00",
  "end_date": "2025-03-12T18:00:00",
  "priority_departments": [],
  "required_platform_for_competition": "HACKERRANK"
}
```

For non-competition activities, omit `required_platform_for_competition` or send `null`.

**Response:** `ActivityResponse` (Same as in List Activities)

---

## 4. Add Session (President Only)

**Endpoint:** `POST /activities/{activity_id}/sessions`

**Description:**
Add a specific date session to an activity.

**Request Body:** `ActivitySessionCreateRequest`

| Field | Type | Required | Description |
|---|---|---|---|
| `session_date` | `String` | Yes | Format: `YYYY-MM-DD` |
| `total_windows` | `int` | No | Number of QR check-ins required (default: 1) |

**Example Request:**
```json
{
  "session_date": "2025-03-10",
  "total_windows": 2
}
```

**Response:** `ActivitySessionResponse`

```json
{
  "id": 15,
  "activity_id": 1,
  "session_date": "2025-03-10",
  "total_windows": 2,
  "status": "SCHEDULED"
}
```

---

## 5. Add Stamp Rule (President Only)

**Endpoint:** `POST /activities/{activity_id}/stamp-rules`

**Description:**
Define how students earn stamps for this activity.

**Request Body:** `StampRuleCreateRequest`

| Field | Type | Required | Description |
|---|---|---|---|
| `rule_type` | `String` | Yes | `SESSION_RANGE`, `ALL_SESSIONS`, `PER_SESSION`, `MANUAL` |
| `name` | `String` | Yes | Rule name |
| `description` | `String` | No | Description |
| `required_sessions` | `int` | No | Required count (for `SESSION_RANGE`) |
| `from_session_number` | `int` | No | Start index (1-based) |
| `to_session_number` | `int` | No | End index (1-based) |

**Example Request:**
```json
{
  "rule_type": "ALL_SESSIONS",
  "name": "Full Participation",
  "description": "Attend all days to receive the certificate"
}
```

**Response:** `StampRuleResponse`

---

## 6. Publish Activity (President Only)

**Endpoint:** `PATCH /activities/{activity_id}/publish`

**Description:**
Change activity status from `DRAFT` to `PUBLISHED`. Requires at least one session.

**Response:** `ActivityResponse`

---

## 7. Register for Activity (Student)

**Endpoint:** `POST /activities/{activity_id}/register`

**Description:**
Register the current user for an activity. If the activity is full, the student will be added to the waitlist (if enabled).

**See also:** [Waitlist & Registration Logic](./waitlist_and_registration.md) for detailed rules on queueing, promotion, and expiration.

**Response:** `RegistrationResultResponse`

```json
{
  "success": true,
  "message": "Successfully registered",
  "is_registered": true,
  "registration": {
    "id": 501,
    "activity_id": 1,
    "student_id": 200,
    "status": "REGISTERED",
    "registered_at": "2025-01-05T14:30:00"
  },
  "waitlist_entry": null
}
```

**Waitlist Response Example:**
```json
{
  "success": true,
  "message": "Added to waitlist",
  "is_registered": false,
  "registration": null,
  "waitlist_entry": {
    "id": 55,
    "activity_id": 1,
    "student_id": 200,
    "position": 3,
    "status": "WAITING",
    "joined_at": "2025-01-05T14:30:00"
  }
}
```

---

## 8. Withdraw from Activity (Student)

**Endpoint:** `POST /activities/{activity_id}/withdraw`

**Description:**
Withdraw from an activity.

**Response:** `WithdrawResponse`

```json
{
  "success": true,
  "message": "Successfully withdrawn",
  "withdrawn_at": "2025-01-06T10:00:00"
}
```

---

## 9. List Registrations (President Only)

**Endpoint:** `GET /activities/{activity_id}/registrations`

**Query Parameters:**
| Parameter | Type | Required | Description |
|---|---|---|---|
| `status` | `String` | No | Filter by `REGISTERED`, `WITHDRAWN`, `CANCELLED` |

**Response:** `ActivityRegistrationsResponse`

```json
{
  "activity_id": 1,
  "total_registered": 45,
  "total_waitlisted": 5,
  "remaining_spots": 5,
  "registrations": [
    {
      "id": 501,
      "student_id": 200,
      "student_name": "John Doe",
      "student_email": "john@example.com",
      "status": "REGISTERED",
      "registered_at": "2025-01-05T14:30:00"
    }
  ],
  "waitlist": []
}
```

---

## 9.1. View Activity Participants (Any Authenticated User)

**Endpoint:** `GET /activities/{activity_id}/participants`

**Description:**
Get public participant list for an activity. This is the **student-facing** view of who's attending — accessible by ANY logged-in user (students, presidents, admins).

**Permission:** Any authenticated user 🔵

**Use Case:** 
- Students want to see "who's going to this?" before deciding to register
- Display a participants list on the activity detail page

### Key Differences from `/registrations` (President Only)

| Aspect | `/registrations` | `/participants` |
|--------|------------------|-----------------|
| **Permission** | President/Admin only | Any authenticated user |
| **Data shown** | Full details (student IDs, timestamps, status) | Names + departments only |
| **Includes** | All statuses (registered, withdrawn, cancelled) | Only REGISTERED + WAITING |
| **Purpose** | Manage registrations | View who's attending |

### Path Parameters

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `activity_id` | `int` | Yes | The activity ID |

### Response Schema

| Field | Type | Description |
|-------|------|-------------|
| `activity_id` | `int` | Activity ID |
| `activity_title` | `String` | Activity title |
| `max_participants` | `int?` | Max capacity (null = unlimited) |
| `participants` | `List` | Confirmed participants |
| `participant_count` | `int` | Number of confirmed participants |
| `waitlist_enabled` | `bool` | Whether waitlist is enabled |
| `waitlist` | `List` | Waitlist entries (for transparency) |
| `waitlist_count` | `int` | Number on waitlist |
| `available_spots` | `int?` | Remaining spots (null if unlimited) |
| `is_full` | `bool` | Whether activity is at capacity |

### Participant Object (Privacy-Conscious)

| Field | Type | Description |
|-------|------|-------------|
| `student_name` | `String` | Participant's name |
| `student_department` | `String?` | Department (optional) |

**Note:** No student ID, phone, email, or timestamps — minimal data for privacy.

### Waitlist Entry Object

| Field | Type | Description |
|-------|------|-------------|
| `position` | `int` | Position in waitlist (1 = next to be promoted) |
| `student_name` | `String` | Student's name |
| `student_department` | `String?` | Department (optional) |

**Note:** Position is calculated based on FIFO order (`joined_at` timestamp), ensuring fair queue ordering.

### Example Response: Activity Has Space

```json
{
  "activity_id": 9,
  "activity_title": "Winter Coding Bootcamp",
  "max_participants": 50,
  "participants": [
    {
      "student_name": "John Doe",
      "student_department": "CST"
    },
    {
      "student_name": "Jane Smith",
      "student_department": "EE"
    }
  ],
  "participant_count": 2,
  "waitlist_enabled": true,
  "waitlist": [],
  "waitlist_count": 0,
  "available_spots": 48,
  "is_full": false
}
```

### Example Response: Activity Full, With Waitlist

```json
{
  "activity_id": 10,
  "activity_title": "Hackathon 2025",
  "max_participants": 30,
  "participants": [
    {"student_name": "Student 1", "student_department": "CST"},
    {"student_name": "Student 2", "student_department": "EE"}
  ],
  "participant_count": 30,
  "waitlist_enabled": true,
  "waitlist": [
    {
      "position": 1,
      "student_name": "Bob Wilson",
      "student_department": "CST"
    },
    {
      "position": 2,
      "student_name": "Alice Brown",
      "student_department": "ME"
    }
  ],
  "waitlist_count": 2,
  "available_spots": 0,
  "is_full": true
}
```

**Note:** `participants` array is truncated for brevity. In reality, it would contain all 30 participants.

### Example Response: Activity Full, No Waitlist

```json
{
  "activity_id": 15,
  "activity_title": "Workshop 101",
  "max_participants": 20,
  "participants": [
    {"student_name": "Student 1", "student_department": "CST"},
    {"student_name": "Student 2", "student_department": "EE"}
  ],
  "participant_count": 20,
  "waitlist_enabled": false,
  "waitlist": [],
  "waitlist_count": 0,
  "available_spots": 0,
  "is_full": true
}
```

**Note:** `participants` array is truncated for brevity.

### Example Response: Unlimited Capacity

```json
{
  "activity_id": 20,
  "activity_title": "Campus Cleanup",
  "max_participants": null,
  "participants": [
    {"student_name": "John Doe", "student_department": "CST"}
  ],
  "participant_count": 1,
  "waitlist_enabled": false,
  "waitlist": [],
  "waitlist_count": 0,
  "available_spots": null,
  "is_full": false
}
```

### Error Responses

| Status Code | Error | Description |
|-------------|-------|-------------|
| 401 | Unauthorized | Missing or invalid authentication |
| 404 | Not Found | Activity with given ID does not exist |

---

## 10. Cancel Registration (President Only)

**Endpoint:** `POST /activities/{activity_id}/registrations/{student_id}/cancel`

**Description:**
Force cancel a student's registration.

**Request Body:** `CancelRegistrationRequest`

```json
{
  "reason": "Student violated code of conduct"
}
```

**Response:** `CancelRegistrationResponse`

```json
{
  "success": true,
  "message": "Registration cancelled",
  "cancelled_at": "2025-01-07T09:00:00"
}
```
