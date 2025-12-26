# CAMS API Documentation

> Complete REST API documentation for the Campus Activity Management System.

## 📚 Documentation Files

| File | Description | Audience |
|------|-------------|----------|
| [openapi.yaml](./openapi.yaml) | Full OpenAPI 3.1 specification | All developers |
| [API_QUICK_REFERENCE.md](./API_QUICK_REFERENCE.md) | Quick endpoint reference with auth | All developers |
| [FLUTTER_INTEGRATION.md](./FLUTTER_INTEGRATION.md) | Flutter/Dart integration guide | Mobile developers |
| [waitlist_and_registration.md](./waitlist_and_registration.md) | Waitlist & Registration API Logic (Legacy) | Mobile/Backend developers |
| [registration.md](./registration.md) | Registration API (High Concurrency) | Mobile/Backend developers |
| [attendance.md](./attendance.md) | Attendance system endpoints | Backend/Mobile developers |

## 🔗 Base URL

```
Development: http://localhost:8000/api
Production:  https://api.cams.university.edu/api
```

## 🔐 Authentication

CAMS uses **HTTP Basic Authentication**. Include credentials in every request:

```bash
# Using curl
curl -u "username:password" http://localhost:8000/api/activities/

# Using header directly
curl -H "Authorization: Basic dXNlcm5hbWU6cGFzc3dvcmQ=" http://localhost:8000/api/activities/
```

### Encoding Credentials

```python
# Python
import base64
credentials = base64.b64encode(b"username:password").decode()
header = f"Basic {credentials}"
```

```dart
// Dart/Flutter
import 'dart:convert';
final credentials = base64Encode(utf8.encode('$username:$password'));
final header = 'Basic $credentials';
```

```javascript
// JavaScript
const credentials = btoa(`${username}:${password}`);
const header = `Basic ${credentials}`;
```

## 👥 Authorization Roles

| Role | Description | Capabilities |
|------|-------------|--------------|
| **ADMIN** | University administrator | Create orgs, assign presidents, view analytics |
| **STUDENT** | Regular student | View activities, register, scan QR, view stamps |
| **PRESIDENT** | Student with org leadership | Create/manage activities for their organization |

## 📋 Endpoints Summary

### Authentication (`/auth`)
- `POST /auth/register` - Register new student
- `POST /auth/register/admin` - Register new admin
- `GET /auth/me` - Test authentication

### Admin (`/admin`)
- `GET /admin/organizations` - List all organizations
- `POST /admin/organizations` - Create organization
- `POST /admin/organizations/{id}/president` - Assign president
- `GET /admin/organizations/{id}/president` - Get president info

### Activities (`/activities`)
- `GET /activities/` - List activities
- `POST /activities/` - Create activity (President/Admin)
- `GET /activities/{id}` - Get activity details
- `POST /activities/{id}/sessions` - Add session
- `POST /activities/{id}/stamp-rules` - Add stamp rule
- `PATCH /activities/{id}/publish` - Publish activity
- `POST /activities/{id}/register` - Register for activity
- `POST /activities/{id}/withdraw` - Withdraw from activity

### Attendance (`/attendance`)
- `POST /attendance/sessions/{id}/windows` - Create QR window
- `GET /attendance/sessions/{id}/windows` - List windows
- `POST /attendance/scan` - Scan QR code
- `PATCH /attendance/windows/{id}/deactivate` - Deactivate window

### Student (`/me`)
- `GET /me/registrations` - Get my registrations

## 📊 Response Format

### Success Response
```json
{
  "id": 1,
  "title": "Winter Bootcamp",
  "status": "PUBLISHED"
}
```

### Error Response
```json
{
  "detail": "Activity not found"
}
```

## ⚠️ Common Error Codes

| Code | Meaning |
|------|---------|
| 400 | Validation error (bad request data) |
| 401 | Authentication required |
| 403 | Permission denied |
| 404 | Resource not found |
| 409 | Conflict (duplicate resource) |
| 422 | Unprocessable entity |

## 🔄 Regenerating Documentation

Run the generator script to update API docs from code:

```bash
python scripts/generate_api_docs.py
```

This will update:
- `docs/api/openapi.yaml`
- `docs/api/API_QUICK_REFERENCE.md`

## 📅 Date/Time Format

All datetime fields use ISO 8601 format:
- Datetime: `YYYY-MM-DDTHH:mm:ss` (e.g., `2025-01-20T09:00:00`)
- Date: `YYYY-MM-DD` (e.g., `2025-01-20`)
- Timezone: UTC

## 📄 Pagination

Use query parameters for pagination:
- `skip`: Number of records to skip (default: 0)
- `limit`: Max records to return (default: 20, max: 100)

```
GET /api/activities/?skip=0&limit=20&status=PUBLISHED
```


## HTTP Status Codes

| Code | Meaning |
|------|---------|
| 200 | Success |
| 201 | Created |
| 400 | Validation Error |
| 401 | Unauthorized |
| 403 | Forbidden |
| 404 | Not Found |
| 409 | Conflict |
| 500 | Server Error |
