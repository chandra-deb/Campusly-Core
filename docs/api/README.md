# CAMS API Documentation

> Complete REST API documentation for the Campus Activity Management System.

## 📚 Documentation Files

| File | Description | Audience |
|------|-------------|----------|
| [openapi.yaml](./openapi.yaml) | Full OpenAPI 3.1 specification | All developers |
| [auth.md](./auth.md) | Authentication, JWT, email verification, password reset | Backend/Mobile developers |
| [update_profile.md](./update_profile.md) | Change the authenticated student's display name | Frontend/Mobile developers |
| [phone_number_frontend_guide.md](./phone_number_frontend_guide.md) | Collect and edit a student's phone number (registration + profile) | Frontend/Mobile developers |
| [API_QUICK_REFERENCE.md](./API_QUICK_REFERENCE.md) | Quick endpoint reference with auth | All developers |
| [FLUTTER_INTEGRATION.md](./FLUTTER_INTEGRATION.md) | Flutter/Dart integration guide | Mobile developers |
| [waitlist_and_registration.md](./waitlist_and_registration.md) | Waitlist & Registration API Logic (Legacy) | Mobile/Backend developers |
| [registration.md](./registration.md) | Registration API (High Concurrency) | Mobile/Backend developers |
| [attendance.md](./attendance.md) | Attendance system endpoints | Backend/Mobile developers |
| [competition_profiles.md](./competition_profiles.md) | Competition handle setup and result import guide | Frontend/Admin developers |
| [competition_result_import_frontend_guide.md](./competition_result_import_frontend_guide.md) | Competition result import mapping flow and participant-with-handles API proposal | Frontend/Backend developers |
| [competition_result_import_implementation.md](./competition_result_import_implementation.md) | Participant-aware competition result import implementation | Backend developers |
| [APPLICATION_REVIEW_API.md](./APPLICATION_REVIEW_API.md) | Endpoints for President registration reviews | Frontend/Backend developers |
| [QUESTIONNAIRE_API.md](./QUESTIONNAIRE_API.md) | Questionnaires integration | Frontend/Mobile developers |
| [TRAINER_REVIEWERS_API.md](./TRAINER_REVIEWERS_API.md) | Trainer/Reviewer Allowlist and Permissions | Frontend/Backend developers |
| [ACTING_PRESIDENT_API.md](./ACTING_PRESIDENT_API.md) | Temporary org-wide acting-president delegations (multiple per organization) | Frontend/Backend developers |
| [PUSH_NOTIFICATIONS_API.md](./PUSH_NOTIFICATIONS_API.md) | Authenticated Android FCM device-token lifecycle and push payload contract | Frontend/Backend developers |

## 🔗 Base URL

```
Development: http://localhost:8000/api
Production:  https://api.cams.university.edu/api
```

## 🔐 Authentication

CAMS uses **JWT Bearer authentication** for protected endpoints.

### Public Auth Endpoints
- `POST /auth/register`
- `POST /auth/login`
- `POST /auth/refresh`
- `POST /auth/verify-email`
- `POST /auth/resend-verification`
- `POST /auth/forgot-password`
- `POST /auth/reset-password`

### Protected Endpoints
Include the access token in the `Authorization` header:

```bash
curl -H "Authorization: Bearer <access_token>" http://localhost:8000/api/auth/me
```

`POST /auth/register/admin` requires an existing active administrator's access
token. It is not a public setup or first-admin bootstrap endpoint.

### Token Model
- Access token: 15 minutes
- Refresh token: 7 days
- Token type: `bearer`

See [auth.md](./auth.md) for the full authentication API.

## 👥 Authorization Roles

| Role | Description | Capabilities |
|------|-------------|--------------|
| **ADMIN** | University administrator | Create orgs, assign presidents, view analytics |
| **STUDENT** | Regular student | View activities, register, scan QR, view stamps |
| **PRESIDENT** | Student with org leadership | Create/manage activities for their organization |

## 📋 Endpoints Summary

### Authentication (`/auth`)
- `POST /auth/register` - Register new student
- `POST /auth/register/admin` - Register new admin (active administrators only)
- `POST /auth/login` - Login and receive JWT tokens
- `POST /auth/refresh` - Refresh access token
- `GET /auth/me` - Get current user profile
- `PATCH /auth/me` - Update current user's display name
- `POST /auth/verify-email` - Verify email with 6-digit code
- `POST /auth/resend-verification` - Resend verification code
- `POST /auth/forgot-password` - Request password reset code
- `POST /auth/reset-password` - Reset password with code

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

### Notifications (`/notifications`)
- `POST /notifications/devices` - Register/refresh an authenticated Android FCM device token
- `POST /notifications/devices/unregister` - Unregister the current user's FCM device token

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
