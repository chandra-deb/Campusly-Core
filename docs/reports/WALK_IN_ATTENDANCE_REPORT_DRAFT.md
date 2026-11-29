# Campusly walk-in attendance backend

**Draft** · L2 product work · Staging baseline `ebf9957`

## Objective

Support verified attendance for a student audience without advance reservations.
The first accepted check-in persists participation. Subsequent windows measure
whether the student returned for each attendance check.

## Method

Use FastAPI integration tests with synthetic president, volunteer, and student
accounts. Use a disposable PostgreSQL 15 instance migrated through Alembic and
fake Redis for the ordinary registration path. A concurrency test forces two
independent committed PostgreSQL connections to see the first check-in before
either inserts the registration. A separate error case forces a database write
failure after the registration insert.

## Evidence

- The match scenario exercises an opening QR check, a president-created second
  window, manual marks, a late arrival, and completion after the session ends.
- Migration and runtime observations are recorded in the
  [engineering log](../engineering-log/2026-11-29-walk-in-attendance.md).
- Venue attendance, device testing, and production performance are
  **PENDING / NOT MEASURED**. This feature is outside the Cloud and ML course
  experiment scopes.
