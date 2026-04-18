# Features Documentation

Feature-level documentation for user flows, business rules, and implementation references.

## Canonical Feature Docs (Authoritative Behavior Contracts)

| File | Focus | Status |
|------|-------|--------|
| [authentication.md](./authentication.md) | JWT authentication and RBAC model | Complete |
| [authentication-email-flows.md](./authentication-email-flows.md) | Email verification and password reset flows | Complete |
| [users-students.md](./users-students.md) | Student profile boundaries and /me namespace behavior | Complete |
| [organizations.md](./organizations.md) | Organization and president management behavior | Complete |
| [president-member-management.md](./president-member-management.md) | President-scoped organization member roster operations | Complete |
| [activities.md](./activities.md) | Activity lifecycle and management | Complete |
| [registration.md](./registration.md) | Registration, waitlist, and lifecycle states | Complete |
| [activity-registration.md](./activity-registration.md) | Activity registration behavior, rules, and role flows | Complete |
| [member-invite-link.md](./member-invite-link.md) | Organization member invite token lifecycle and priority usage behavior | Complete |
| [priority-registration-finalization.md](./priority-registration-finalization.md) | Priority registration finalization behavior at registration close | Complete |
| [attendance.md](./attendance.md) | Attendance and anti-cheat behavior | Complete |
| [volunteer-operations.md](./volunteer-operations.md) | Volunteer assignment, shift lifecycle, and verification operations | Complete |
| [background-jobs.md](./background-jobs.md) | Scheduled jobs and operational behavior | Complete |
| [analytics.md](./analytics.md) | Admin analytics behavior and KPI flow | Complete |
| [post-comments.md](./post-comments.md) | One-level social post comments behavior | Complete |
| [stamps-certificates.md](./stamps-certificates.md) | Stamp and certificate feature scope | Planned |

## MVP Guardrails

- Priority finalization is currently unsupported for multi-track activities.
- Track waitlist and promotion remain supported and are scoped by track.

## Supporting References (Non-Authoritative)

| File | Usage policy |
|------|--------------|
| [async-registration.md](./async-registration.md) | Supporting runtime notes for async registration behavior |
| [ATTENDANCE_SYSTEM_UPDATES.md](./ATTENDANCE_SYSTEM_UPDATES.md) | Attendance feature update log |
| [ATTENDANCE_WINDOW_GUARDRAILS.md](./ATTENDANCE_WINDOW_GUARDRAILS.md) | Window safety rules and constraints |
| [ATTENDANCE_WINDOW_GUARDRAILS_QUICK_REF.md](./ATTENDANCE_WINDOW_GUARDRAILS_QUICK_REF.md) | Guardrails quick reference |
| [ATTENDANCE_MARKING_MOBILE_API.md](./ATTENDANCE_MARKING_MOBILE_API.md) | Mobile API implementation notes for attendance marking |
| [VOLUNTEER_TOTP_UPDATE.md](./VOLUNTEER_TOTP_UPDATE.md) | Volunteer TOTP update guidance |

## Historical Implementation Plans (Non-Authoritative)

| File | Focus |
|------|-------|
| [MEMBER_INVITE_LINK_IMPLEMENTATION_PLAN.md](./MEMBER_INVITE_LINK_IMPLEMENTATION_PLAN.md) | Historical implementation plan (superseded by member-invite-link.md) |
| [PRIORITY_REGISTRATION_IMPLEMENTATION_PLAN.md](./PRIORITY_REGISTRATION_IMPLEMENTATION_PLAN.md) | Historical implementation plan (superseded by priority-registration-finalization.md) |
| Feature | Description | Status |
|---------|-------------|--------|
| [Authentication](./authentication.md) | JWT auth, bearer tokens, role-based access control | ✅ Complete |
| [Authentication Email Flows](./authentication-email-flows.md) | Email verification and password reset with Redis-backed codes | ✅ Complete |
| [Organizations](./organizations.md) | Organization management, president assignment | ✅ Complete |
| [Activities](./activities.md) | Activity lifecycle, publishing, sessions | ✅ Complete |
| [Registration](./registration.md) | Student registration, waitlist system | ✅ Complete |
| [Attendance](./attendance.md) | QR attendance, session tracking | ✅ Complete |
| [Background Jobs](./background-jobs.md) | Scheduled tasks, waitlist expiration | ✅ Complete |
| [Story Wall](./story-wall.md) | Activity-tagged MOMENT posts with ordered multi-image support | ✅ Complete |
| [Media Uploads](./media-uploads.md) | Decoupled image uploads with Cloudflare R2 | ✅ Complete |
| [Post Comments](./post-comments.md) | One-level social post comments, feed counts, and detail discussion flow | ✅ Complete |
| [Stamps & Certificates](./stamps-certificates.md) | Stamp rules, eligibility, earned stamp visibility | ✅ Complete |
| [Analytics](./analytics.md) | Admin dashboards, reports | 📝 Planned |
