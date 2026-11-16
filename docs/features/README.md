# Features Documentation

Detailed documentation of CAMS features, including user flows, business logic, and technical implementation.

## Contents

| Feature | Description | Status |
|---------|-------------|--------|
| [Authentication](./authentication.md) | JWT auth, bearer tokens, role-based access control | ✅ Complete |
| [Authentication Email Flows](./authentication-email-flows.md) | Email verification and password reset with Redis-backed codes | ✅ Complete |
| [Organizations](./organizations.md) | Organization management, president assignment | ✅ Complete |
| [Activities](./activities.md) | Activity lifecycle, publishing, sessions | ✅ Complete |
| [Registration](./registration.md) | Student registration, waitlist system | ✅ Complete |
| [Team Registration Specification](../designs/TEAM_REGISTRATION_IMPLEMENTATION_SPEC.md) | Team membership, capacity, FIFO, grace periods, and shared withdrawal lock | 📝 Specified |
| [Team Registration Implementation](../guides/TEAM_REGISTRATION.md) | PostgreSQL teams, membership history, recovery, API and H5 rollout | ✅ Implemented; disabled until configured |
| [Priority Registration Bugfix Notes](./PRIORITY_REGISTRATION_BUGFIXES.md) | Root cause and fix notes for priority finalization and promotion ordering bugs | ✅ Complete |
| [Attendance](./attendance.md) | QR attendance, session tracking | ✅ Complete |
| [Background Jobs](./background-jobs.md) | Scheduled tasks, waitlist expiration | ✅ Complete |
| [Stamps & Certificates](./stamps-certificates.md) | Stamp rules, certificate issuance | 📝 Planned |
| [Analytics](./analytics.md) | Admin dashboards, reports | 📝 Planned |
| [Campus Writing v1 Specification](../specs/campus-writing-v1.md) | Reflective posts, anonymity, reflections, discussion, moderation, and parallel-agent work packages | 📝 Spec draft |
| [Campus Writing implementation](./campus-writing.md) | Student writing UI, protected moderation APIs, verification evidence and rollout checklist | Implemented; disabled by default |
