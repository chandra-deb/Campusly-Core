# CAMS API Documentation

> Complete REST API documentation for the Campus Activity Management System.

## 📚 Documentation Files

| File | Description | Audience |
|------|-------------|----------|
| [openapi.yaml](./openapi.yaml) | Full OpenAPI 3.1 specification | All developers |
| [auth.md](./auth.md) | Authentication, JWT, email verification, password reset | Backend/Mobile developers |
| [API_QUICK_REFERENCE.md](./API_QUICK_REFERENCE.md) | Quick endpoint reference with auth | All developers |
| [FLUTTER_INTEGRATION.md](./FLUTTER_INTEGRATION.md) | Flutter/Dart integration guide | Mobile developers |
| [waitlist_and_registration.md](./waitlist_and_registration.md) | Waitlist & Registration API Logic (Legacy) | Mobile/Backend developers |
| [registration.md](./registration.md) | Registration API (High Concurrency) | Mobile/Backend developers |
| [team-registration.md](./team-registration.md) | Team registration flow for team-enabled tracks | Mobile/Backend developers |
| [attendance.md](./attendance.md) | Attendance system endpoints | Backend/Mobile developers |
| [stamp-rules.md](./stamp-rules.md) | Stamp rules setup and eligibility endpoints | Backend/Mobile developers |
| [story-wall.md](./story-wall.md) | Story Wall APIs (MOMENT create, gallery/detail, media add/remove/reorder) | Backend/Mobile developers |
| [post-comments.md](./post-comments.md) | One-level social post comment contract | Backend/Mobile developers |
| [volunteer.md](./volunteer.md) | Volunteer assignment, shift, and scan polling endpoints | Backend/Mobile developers |
| [users.md](./users.md) | Current student profile and `/me` isolation | Backend/Mobile developers |
| [organizations.md](./organizations.md) | Organization creation and RBAC assignment | Backend/Mobile developers |
| [president-members.md](./president-members.md) | President-scoped organization member management | Backend/Mobile developers |
| [admin.md](./admin.md) | Admin analytics, dashboard KPIs, and management endpoints | Backend/Mobile developers |

## 🔗 Base URL

```
Development: http://localhost:8000/api
Production:  https://api.cams.university.edu/api
```

## 🔐 Authentication

CAMS uses **JWT Bearer authentication** for protected endpoints.

### Public Auth Endpoints
- `POST /auth/register`
- `POST /auth/register/admin`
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
- `POST /auth/register/admin` - Register new admin
- `POST /auth/login` - Login and receive JWT tokens
- `POST /auth/refresh` - Refresh access token
- `GET /auth/me` - Get current user profile
- `POST /auth/verify-email` - Verify email with 6-digit code
- `POST /auth/resend-verification` - Resend verification code
- `POST /auth/forgot-password` - Request password reset code
- `POST /auth/reset-password` - Reset password with code

### Admin (`/admin`)
- `GET /admin/stats/overview` - Get platform KPI overview (Analytics)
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

### Team Registration (`/activities/{activity_id}/teams`)
- `POST /activities/{id}/teams` - Create a team
- `POST /activities/{id}/teams/join` - Join by team token
- `PATCH /activities/{id}/teams/{team_id}/leader-answers` - Update leader answers
- `PATCH /activities/{id}/teams/{team_id}/members/me/answers` - Update member answers
- `POST /activities/{id}/teams/{team_id}/submit` - Submit team registration
- `GET /activities/{id}/teams/{team_id}/me` - View my team details
- `GET /activities/{id}/teams` - List teams (President/Admin)
- `GET /activities/{id}/teams/pending` - List pending teams (President/Admin)
- `POST /activities/{id}/teams/{team_id}/approve` - Approve team (President/Admin)
- `POST /activities/{id}/teams/{team_id}/reject` - Reject team (President/Admin)

### Attendance (`/attendance`)
- `POST /attendance/sessions/{id}/windows` - Create QR window
- `GET /attendance/sessions/{id}/windows` - List windows
- `POST /attendance/scan` - Scan QR code
- `PATCH /attendance/windows/{id}/deactivate` - Deactivate window

### Volunteers (`/sessions`, `/students`, `/activities`)
- `GET /students/search` - Search students for volunteer assignment
- `POST /sessions/{id}/volunteers` - Assign volunteers (President/Admin)
- `GET /sessions/{id}/volunteers` - List session volunteers (President/Admin)
- `DELETE /sessions/{id}/volunteers/{student_id}` - Remove volunteer (President/Admin)
- `GET /sessions/{id}/volunteers/stats` - Session volunteer stats (President/Admin)
- `GET /activities/{id}/volunteers/summary` - Activity volunteer summary (President/Admin)
- `GET /sessions/{id}/volunteer/start` - Start volunteer shift
- `POST /sessions/{id}/volunteer/end` - End volunteer shift
- `GET /sessions/{id}/volunteer/scans` - Poll volunteer scans
- `GET /sessions/{id}/volunteer/status` - Get shift status
# CAMS API Documentation

This folder contains API contracts, integration guides, and historical proposal notes.

## Read Order

1. [openapi.yaml](./openapi.yaml) for machine-readable contract and endpoint inventory.
2. Domain docs in this folder (auth, users, organizations, admin, registration, attendance).
3. [API_QUICK_REFERENCE.md](./API_QUICK_REFERENCE.md) for a compact endpoint view.
4. Client-specific guides and proposal notes for migration context.

## Canonical API References

| File | Scope | Notes |
|------|-------|-------|
| [openapi.yaml](./openapi.yaml) | Full API schema | Primary source for code generation and endpoint signatures |
| [openapi_story_wall.yaml](./openapi_story_wall.yaml) | Story Wall module schema | MOMENT, media upload, gallery/detail, media lifecycle endpoints |
| [API_QUICK_REFERENCE.md](./API_QUICK_REFERENCE.md) | Compact endpoint list | Human-friendly summary; validate with OpenAPI for latest contract |
| [auth.md](./auth.md) | Authentication and token lifecycle | JWT, verification, password reset |
| [users.md](./users.md) | Student self-service endpoints | All /me endpoints |
| [organizations.md](./organizations.md) | Organization and presidency management | Admin and organization management flows |
| [admin.md](./admin.md) | Admin analytics and management | Dashboard and governance endpoints |
| [registration.md](./registration.md) | Registration and waitlist behavior | Hybrid registration architecture overview |
| [attendance.md](./attendance.md) | Attendance and QR workflows | Window lifecycle and marking endpoints |
| [post-comments.md](./post-comments.md) | Social post comment contract | Feed/detail split and dedicated comment endpoints |

## Integration and Client Guides

| File | Audience | Purpose |
|------|----------|---------|
| [FLUTTER_INTEGRATION.md](./FLUTTER_INTEGRATION.md) | Flutter | General integration patterns |
| [activities_api_flutter.md](./activities_api_flutter.md) | Flutter | Activity endpoints and role-specific usage |
| [attendance_api_flutter.md](./attendance_api_flutter.md) | Flutter | Attendance and volunteer attendance integration |
| [auth_api_flutter.md](./auth_api_flutter.md) | Flutter | Authentication integration history and migration notes |
| [FLUTTER_REGISTRATION_OPTIMIZATION.md](./FLUTTER_REGISTRATION_OPTIMIZATION.md) | Flutter | Registration performance-oriented integration guidance |
| [SESSION_MANAGEMENT_API.md](./SESSION_MANAGEMENT_API.md) | Web and mobile | Session CRUD details |

## Proposals and Historical Notes

| File | Type | Notes |
|------|------|-------|
| [waitlist_and_registration.md](./waitlist_and_registration.md) | Legacy doc | Historical registration reference |
| [registration-status-fix-proposal.md](./registration-status-fix-proposal.md) | Proposal | Frontend-oriented status logic proposal |
| [registration-status-backend-counter-proposal.md](./registration-status-backend-counter-proposal.md) | Counter-proposal | Backend response and alternative contract |
| [volunteer_home_window_api.md](./volunteer_home_window_api.md) | Feature note | Volunteer quick-action API behavior |

## Base URL

- Development: http://localhost:8000/api
- Production: https://api.cams.university.edu/api

## Authentication Model

- Scheme: JWT Bearer
- Access token lifetime: 15 minutes
- Refresh token lifetime: 7 days
- Token type: bearer

## Common HTTP Errors

| Code | Meaning |
|------|---------|
| 400 | Validation or state error |
| 401 | Missing or invalid authentication |
| 403 | Permission denied |
| 404 | Resource not found |
| 409 | Conflict |
| 422 | Request payload validation failure |

## Update Process

Run the generator script after endpoint changes:

- python scripts/generate_api_docs.py

Generated artifacts:

- docs/api/openapi.yaml
- docs/api/API_QUICK_REFERENCE.md
| 400 | Validation Error |
