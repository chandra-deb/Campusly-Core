# Changelog

All notable changes to the CAMS project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/).

---

## [Unreleased]

### Added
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
- Created docs folder structure
- Added background jobs documentation
- Added registration & waitlist documentation
- Added ADR-0002: APScheduler for Background Jobs
- Added ADR-0006: AsyncIOScheduler for Database Operations
- Added ATTENDANCE_SYSTEM_UPDATES.md with detailed change documentation
