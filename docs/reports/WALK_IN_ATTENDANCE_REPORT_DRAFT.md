# Campusly walk-in attendance backend

**Draft** · L2 product work · Staging baseline `ebf9957`

## Objective

Support verified attendance for a student audience without advance reservations.
The first accepted QR scan or assigned-volunteer manual mark persists
participation. Subsequent windows measure whether the student returned for
each attendance check.

## Method

Use FastAPI integration tests with synthetic president, volunteer, and student
accounts. Use a disposable PostgreSQL 15 instance migrated through Alembic and
fake Redis for the ordinary registration path. A concurrency test forces two
independent committed PostgreSQL connections to see the first check-in before
either inserts the registration. A separate error case forces a database write
failure after the registration insert.

## Evidence

- The match scenarios exercise QR and manual attendance, a late arrival, and
  the existing completion and reporting behavior while the session is still live.
- The manual check verifies that lookup and enrollment expand only for walk-in
  windows and that a second manual mark reuses the registration.
- Migration and runtime observations are recorded in the
  [engineering log](../engineering-log/2026-11-29-walk-in-attendance.md).
- Venue attendance, device testing, and production performance are
  **PENDING / NOT MEASURED**. This feature is outside the Cloud and ML course
  experiment scopes.
