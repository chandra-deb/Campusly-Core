# Changelog

All notable changes to the CAMS project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/).

---

## [Unreleased]

### Added
- Email verification flow for student registration using 6-digit Redis-backed codes.
- Password reset flow using 6-digit Redis-backed codes with one-time use semantics.
- New `email_verified` field on `users` plus Alembic migration `676a058c718f_add_email_verified_to_users.py`.
- Transactional email service with provider switching via `EMAIL_PROVIDER`.
- Resend provider support alongside SendCloud.
- `scripts/test_sendcloud.py` for manual outbound email integration checks.
- High-concurrency "Vending Machine" registration pattern using Redis Lua scripts.
- Microsecond-precise spot allocation for 100% fairness under load.
- 10-minute "Sync Window" for eventual consistency with PostgreSQL.
- New `is_pending` flag in student registration status to handle sync gaps.
- Comprehensive Flutter Migration Guide for the atomic registration refactor.
- APScheduler integration for background jobs
- Waitlist expiration scheduling on activity publish
- Re-schedule pending jobs on server startup
- Session time fields (`start_time`, `end_time`) to ActivitySession model

### Changed
- Student registration now creates unverified accounts and sends a verification code by email.
- Re-registration now cleans up stale unverified user/student records so expired onboarding attempts do not permanently block the same email or student ID.
- Student login now blocks access until `email_verified = true`.
- Auth configuration now includes email provider settings, verification expiry, and password reset expiry values.
- Environment templates now document SendCloud and Resend settings for local, staging, and production deployments.
- Dependency lockfiles now include the `resend` package and its transitive requirements.
- **BREAKING:** `POST /activities/{id}/register` now returns `201 Created` with instant status instead of `202 Accepted`.
- **PERFORMANCE:** Registration throughput increased from ~50 req/s to 500+ req/s.
- **BREAKING:** Removed `total_windows` field from ActivitySession model (now calculated dynamically)
- **BREAKING:** Updated ActivitySessionCreateRequest schema (removed `total_windows`, added `start_time`/`end_time`)
- Standardized all datetime operations to use UTC timezone
- Optimized attendance progress query to eliminate N+1 pattern (batch loading windows)
- Enhanced window overlap error messages for better clarity
- Added validation for scheduled windows (max 24-hour duration, closes_at > opens_at)

### Fixed
- Updated API documentation to match actual QR scan response format
- Fixed timezone inconsistencies across attendance and activity services
- **Critical:** Fixed `RuntimeError` in background jobs by switching to `AsyncIOScheduler` (was `BackgroundScheduler`)
  - Resolved "Future attached to a different loop" error with `asyncpg`

### Documentation
- Added authentication API documentation for JWT, verification, and password reset endpoints.
- Added feature documentation for email verification and password reset flows.
- Added Flutter integration guide for verification and password reset UX.
- Added ADR-0008 for Redis-backed verification and reset codes.
- Created docs folder structure
- Added background jobs documentation
- Added registration & waitlist documentation
- Added ADR-0002: APScheduler for Background Jobs
- Added ADR-0006: AsyncIOScheduler for Database Operations
- Added ATTENDANCE_SYSTEM_UPDATES.md with detailed change documentation
- Added stamp-rule documentation set:
  - docs/features/stamps-certificates.md
  - docs/api/stamp-rules.md
  - docs/architecture/stamp-rules.md
  - Updated docs indexes to include stamp docs links
- Added Story Wall documentation set:
  - docs/features/story-wall.md
  - docs/api/story-wall.md
  - docs/decisions/0009-unified-story-wall-post-model-and-media-linking.md
  - Updated docs indexes to include Story Wall links
- Added Story Wall implementation layer docs:
  - docs/architecture/story-wall-schema-migration.md
  - docs/guides/story-wall-implementation-checklist.md
  - Updated docs indexes and Story Wall feature references
- Added media upload documentation covering R2 architecture, API endpoints, and feature flow.
- Updated Story Wall documentation to match implemented backend behavior:
  - docs/features/story-wall.md
  - docs/api/story-wall.md
  - docs/architecture/story-wall-schema-migration.md
  - Updated docs/features/README.md and docs/api/README.md index entries.
