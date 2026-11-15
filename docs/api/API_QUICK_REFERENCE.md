# CAMS API Quick Reference

> 📋 **For Frontend Developers**: This document provides a quick overview of all API endpoints.
> Use the full `openapi.yaml` for complete schema details and code generation.

## Authorization Legend
| Icon | Meaning |
|------|---------|
| 🔴 | Admin only |
| 🟡 | President or Admin |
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
| `PATCH` | `/api/attendance/windows/{window_id}/deactivate` | 🟡 President/Admin | Deactivate Window |

### Authentication

| Method | Endpoint | Auth | Description |
|--------|----------|------|-------------|
| `GET` | `/api/auth/me` | Any authenticated | Test |
| `POST` | `/api/auth/register` | 🔵 Any | Register a new student account |
| `POST` | `/api/auth/register/admin` | 🔴 Admin only | Register a new admin account |

### Other

| Method | Endpoint | Auth | Description |
|--------|----------|------|-------------|
| `GET` | `/` | 🔵 Any | Root |

### Student (Me)

| Method | Endpoint | Auth | Description |
|--------|----------|------|-------------|
| `GET` | `/api/me/registrations` | 🟢 Student | Get my registrations and waitlist entries |


## Enum Values

### ActivityStatus
- `DRAFT` - Activity is being configured
- `PUBLISHED` - Activity is visible to students
- `CANCELLED` - Activity was cancelled
- `COMPLETED` - Activity has ended

### ActivityType
- `SEMINAR` - Educational seminar
- `WORKSHOP` - Hands-on workshop
- `COMPETITION` - Competitive event
- `VOLUNTEER` - Volunteer activity
- `MEETING` - Organization meeting
- `OTHER` - Other activity type

### UserType
- `STUDENT` - Regular student
- `ADMIN` - University administrator

### RegistrationStatus
- `REGISTERED` - Successfully registered
- `WAITLISTED` - On waitlist
- `CANCELLED` - Registration cancelled by president
- `WITHDRAWN` - Withdrawn by student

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
  String? _authHeader;

  ApiClient({this.baseUrl = 'http://localhost:8000/api'});

  void setCredentials(String username, String password) {
    final credentials = base64Encode(utf8.encode('$username:$password'));
    _authHeader = 'Basic $credentials';
  }

  Future<http.Response> get(String endpoint) async {
    return http.get(
      Uri.parse('$baseUrl$endpoint'),
      headers: {'Authorization': _authHeader ?? ''},
    );
  }

  Future<http.Response> post(String endpoint, Map<String, dynamic> body) async {
    return http.post(
      Uri.parse('$baseUrl$endpoint'),
      headers: {
        'Authorization': _authHeader ?? '',
        'Content-Type': 'application/json',
      },
      body: jsonEncode(body),
    );
  }
}
```

*Generated on 2025-11-30 18:46:04*
