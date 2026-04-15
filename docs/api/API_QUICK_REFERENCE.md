# CAMS API Quick Reference

> 📋 **For Frontend Developers**: This document provides a quick overview of all API endpoints.
> Use the full `openapi.yaml` for complete schema details and code generation.

## Authorization Legend
| Icon | Meaning |
|------|---------|
| ⚪ | Public (no authentication required) |
| 🔴 | Admin only |
| 🟡 | President or Admin |
| 🟣 | President only |
| 🟢 | Student only |
| 🔵 | Any authenticated user |

---

## Endpoints by Module

### Activities

| Method | Endpoint | Auth | Description |
|--------|----------|------|-------------|
| `GET` | `/api/activities/` | 🔵 Any | List Activities |
| `POST` | `/api/activities/` | 🟡 President/Admin | Create Activity |
| `POST` | `/api/activities/{activity_id}/sessions` | 🟡 President/Admin | Add Session |
| `POST` | `/api/activities/{activity_id}/stamp-rules` | 🟡 President/Admin | Add Stamp Rule |
| `PATCH` | `/api/activities/{activity_id}/publish` | 🟡 President/Admin | Publish Activity |
| `GET` | `/api/activities/{activity_id}` | 🔵 Any | Get Activity |
| `POST` | `/api/activities/{activity_id}/register` | 🟢 Student | Register for an activity |
| `POST` | `/api/activities/{activity_id}/withdraw` | 🟢 Student | Withdraw from an activity |
| `GET` | `/api/activities/{activity_id}/registrations` | 🟡 President/Admin | List activity registrations |
| `GET` | `/api/activities/{activity_id}/participants` | 🔵 Any | View activity participants (public, privacy-conscious) |
| `POST` | `/api/activities/{activity_id}/registrations/{student_id}/cancel` | 🟡 President/Admin | Cancel a student's registration |

### Team Registration

| Method | Endpoint | Auth | Description |
|--------|----------|------|-------------|
| `POST` | `/api/activities/{activity_id}/teams` | 🟢 Student | Create a team in a team-enabled track |
| `POST` | `/api/activities/{activity_id}/teams/join` | 🟢 Student | Join a team by token |
| `PATCH` | `/api/activities/{activity_id}/teams/{team_id}/leader-answers` | 🟢 Student | Update leader team-level answers |
| `PATCH` | `/api/activities/{activity_id}/teams/{team_id}/members/me/answers` | 🟢 Student | Update my member answers |
| `POST` | `/api/activities/{activity_id}/teams/{team_id}/submit` | 🟢 Student | Submit team registration |
| `GET` | `/api/activities/{activity_id}/teams/{team_id}/me` | 🟢 Student | Get my team details |
| `GET` | `/api/activities/{activity_id}/teams` | 🟡 President/Admin | List teams for an activity |
| `GET` | `/api/activities/{activity_id}/teams/pending` | 🟡 President/Admin | List pending teams |
| `POST` | `/api/activities/{activity_id}/teams/{team_id}/approve` | 🟡 President/Admin | Approve pending team |
| `POST` | `/api/activities/{activity_id}/teams/{team_id}/reject` | 🟡 President/Admin | Reject pending team |

### Admin

| Method | Endpoint | Auth | Description |
|--------|----------|------|-------------|
| `GET` | `/api/admin/organizations` | 🔴 Admin | Get all organizations |
| `POST` | `/api/admin/organizations` | 🔴 Admin | Create a new organization |
| `POST` | `/api/admin/organizations/{org_id}/president` | 🔴 Admin | Assign a president to an organization |
| `GET` | `/api/admin/organizations/{org_id}/president` | 🔴 Admin | Get president information for an organization |

### Attendance

| Method | Endpoint | Auth | Description |
|--------|----------|------|-------------|
| `POST` | `/api/attendance/sessions/{session_id}/windows` | 🟡 President/Admin | Create Attendance Window |
| `GET` | `/api/attendance/sessions/{session_id}/windows` | 🟡 President/Admin | Get Session Windows |
| `POST` | `/api/attendance/scan` | 🟢 Student | Scan Qr Code |
| `POST` | `/api/attendance/windows/{window_id}/deactivate` | 🟡 President/Admin | Deactivate Window |

### Volunteers

| Method | Endpoint | Auth | Description |
|--------|----------|------|-------------|
| `GET` | `/api/students/search` | 🔵 Any | Search students for volunteer assignment |
| `POST` | `/api/sessions/{session_id}/volunteers` | 🟡 President/Admin | Assign volunteers to session |
| `GET` | `/api/sessions/{session_id}/volunteers` | 🟡 President/Admin | List session volunteers |
| `DELETE` | `/api/sessions/{session_id}/volunteers/{student_id}` | 🟡 President/Admin | Remove volunteer from session |
| `GET` | `/api/sessions/{session_id}/volunteers/stats` | 🟡 President/Admin | Get volunteer statistics for a session |
| `GET` | `/api/activities/{activity_id}/volunteers/summary` | 🟡 President/Admin | Get activity-wide volunteer summary |
| `GET` | `/api/sessions/{session_id}/volunteer/start` | 🟢 Student | Start volunteer shift |
| `POST` | `/api/sessions/{session_id}/volunteer/end` | 🟢 Student | End volunteer shift |
| `GET` | `/api/sessions/{session_id}/volunteer/scans` | 🟢 Student | Poll recent scans for volunteer shift |
| `GET` | `/api/sessions/{session_id}/volunteer/status` | 🟢 Student | Get volunteer shift status |
| `POST` | `/api/sessions/{session_id}/volunteer/time-check` | 🟢 Student | Check device time synchronization |

### President Members

| Method | Endpoint | Auth | Description |
|--------|----------|------|-------------|
| `GET` | `/api/president/organizations/{org_id}/members` | 🟣 President | List members in my organization |
| `POST` | `/api/president/organizations/{org_id}/members` | 🟣 President | Add a member to my organization |
| `DELETE` | `/api/president/organizations/{org_id}/members/{student_id}` | 🟣 President | Soft-delete a member in my organization |

### Authentication

| Method | Endpoint | Auth | Description |
|--------|----------|------|-------------|
| `GET` | `/api/auth/me` | 🔵 Any authenticated | Get current user profile with role context |
| `POST` | `/api/auth/register` | ⚪ Public | Register a new student account |
| `POST` | `/api/auth/register/admin` | ⚪ Public | Register a new admin account |
| `POST` | `/api/auth/login` | ⚪ Public | Login with email and password |
| `POST` | `/api/auth/refresh` | ⚪ Public | Refresh access token using refresh token |
| `POST` | `/api/auth/verify-email` | ⚪ Public | Verify email with 6-digit code |
| `POST` | `/api/auth/resend-verification` | ⚪ Public | Resend email verification code |
| `POST` | `/api/auth/forgot-password` | ⚪ Public | Request password reset code |
| `POST` | `/api/auth/reset-password` | ⚪ Public | Reset password with code |

### Other

| Method | Endpoint | Auth | Description |
|--------|----------|------|-------------|
| `GET` | `/` | 🔵 Any | Root |

### Student (Me)

| Method | Endpoint | Auth | Description |
|--------|----------|------|-------------|
| `GET` | `/api/me/registrations` | 🟢 Student | Get my registrations and waitlist entries |
| `GET` | `/api/me/volunteer-window` | 🟢 Student | Get my active or upcoming volunteer window |
| `GET` | `/api/me/participation-history` | 🟢 Student | Get my participation history across activities |


## Enum Values

### ActivityStatus
- `DRAFT` - Activity is being configured
- `PUBLISHED` - Activity is visible to students
- `ACTIVE` - Activity is currently running
- `ARCHIVED` - Activity is archived
- `CANCELLED` - Activity was cancelled
- `COMPLETED` - Activity has ended

### ActivityType
- `GENERAL` - General activity
- `COMPETITION` - Competitive event
- `WORKSHOP` - Hands-on workshop
- `SEMINAR` - Educational seminar
- `VOLUNTEER` - Volunteer activity

### UserType
- `STUDENT` - Regular student
- `ADMIN` - University administrator

### OrgRole
- `PRESIDENT` - Organization president
- `VICE_PRESIDENT` - Organization vice president
- `MEMBER` - Organization member

### RegistrationStatus
- `PENDING_APPROVAL` - Awaiting president/admin review
- `REGISTERED` - Successfully registered
- `REJECTED` - Registration request was rejected
- `CANCELLED` - Registration cancelled by president
- `WITHDRAWN` - Withdrawn by student

### WaitlistStatus
- `WAITING` - In waitlist queue
- `PROMOTED` - Promoted from waitlist
- `EXPIRED` - Waitlist entry expired
- `CANCELLED` - Waitlist entry cancelled

### TeamStatus
- `FORMING` - Team is being formed
- `PENDING_APPROVAL` - Team submitted and waiting review
- `WAITLISTED` - Team is on waitlist
- `APPROVED` - Team approved
- `REJECTED` - Team rejected
- `CANCELLED` - Team cancelled

### TeamMemberStatus
- `COMPLETED` - Team member active/completed answers
- `LEFT` - Team member left the team

### StampRuleType
- `SESSION_RANGE` - Attend X sessions within a range
- `ALL_SESSIONS` - Must attend all sessions
- `PER_SESSION` - One stamp per session
- `MANUAL` - President manually issues

## Authentication Example (Dart/Flutter)

```dart
import 'dart:convert';
import 'package:http/http.dart' as http;

class ApiClient {
  final String baseUrl;
  String? _accessToken;
  String? _refreshToken;

  ApiClient({this.baseUrl = 'http://localhost:8000/api'});

  void setTokens({required String accessToken, required String refreshToken}) {
    _accessToken = accessToken;
    _refreshToken = refreshToken;
  }

  Map<String, String> _headers({bool requiresAuth = true}) {
    return {
      'Content-Type': 'application/json',
      if (requiresAuth && _accessToken != null)
        'Authorization': 'Bearer $_accessToken',
    };
  }

  Future<http.Response> get(String endpoint) async {
    return http.get(
      Uri.parse('$baseUrl$endpoint'),
      headers: _headers(),
    );
  }

  Future<http.Response> post(
    String endpoint,
    Map<String, dynamic> body, {
    bool requiresAuth = true,
  }) async {
    return http.post(
      Uri.parse('$baseUrl$endpoint'),
      headers: _headers(requiresAuth: requiresAuth),
      body: jsonEncode(body),
    );
  }

  Future<void> login(String email, String password) async {
    final response = await post(
      '/auth/login',
      {'email': email, 'password': password},
      requiresAuth: false,
    );
    final json = jsonDecode(response.body) as Map<String, dynamic>;
    setTokens(
      accessToken: json['access_token'] as String,
      refreshToken: json['refresh_token'] as String,
    );
  }

  Future<void> refreshAccessToken() async {
    final response = await post(
      '/auth/refresh',
      {'refresh_token': _refreshToken},
      requiresAuth: false,
    );
    final json = jsonDecode(response.body) as Map<String, dynamic>;
    _accessToken = json['access_token'] as String;
    _refreshToken = json['refresh_token'] as String;
  }
}
```

*Updated on 2026-04-02*