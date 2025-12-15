# Changelog

All notable changes to the CAMS project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/).

---

## [Unreleased]

### Added
- APScheduler integration for background jobs
- Waitlist expiration scheduling on activity publish
- Re-schedule pending jobs on server startup
- Session time fields (`start_time`, `end_time`) to ActivitySession model

### Changed
- **BREAKING:** Removed `total_windows` field from ActivitySession model (now calculated dynamically)
- **BREAKING:** Updated ActivitySessionCreateRequest schema (removed `total_windows`, added `start_time`/`end_time`)
- Standardized all datetime operations to use UTC timezone
- Optimized attendance progress query to eliminate N+1 pattern (batch loading windows)
- Enhanced window overlap error messages for better clarity
- Added validation for scheduled windows (max 24-hour duration, closes_at > opens_at)

### Fixed
- Updated API documentation to match actual QR scan response format
- Fixed timezone inconsistencies across attendance and activity services

### Performance
- Optimized `get_student_attendance_progress()` method
  - Before: N+1 queries (1 query per session)
  - After: 2 queries total (batch loading)
  - Improvement: ~82% reduction in database queries

### Documentation
- Created docs folder structure
- Added background jobs documentation
- Added registration & waitlist documentation
- Added ADR-0002: APScheduler for Background Jobs
- Added ATTENDANCE_SYSTEM_UPDATES.md with detailed change documentation
- Added attendance_api_flutter.md for Flutter team integration guide
