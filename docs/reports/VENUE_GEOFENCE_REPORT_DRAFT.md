# Campusly venue geofence backend

**Draft** · L2 product work · Staging baseline `3af5e98`

## Objective

Add a location boundary to walk-in check-in so that a verified mark can be
evaluated against the venue where the session takes place. Organizers must be
able to add and correct venues without editing database rows directly.

## Method

Use FastAPI integration tests with synthetic president, volunteer, and student
accounts on disposable PostgreSQL 15 with Alembic migrations and fake Redis.
Unit tests exercise the Haversine distance and every geofence failure mode.
Integration tests exercise venue permissions, copy-on-select behavior,
enforced blocking, advisory logging, and manual marking.

## Evidence

- Eight focused tests passed in 10.48 seconds; the full backend suite passed
  659 tests with one pre-existing opt-in browser test skipped.
- Existing walk-in QR and manual attendance tests still pass unchanged.
- The geofence result, distance, and accuracy are stored on `attendance_checks`;
  raw student coordinates are not retained.
- Migration and runtime observations are in the
  [engineering log](../engineering-log/2026-11-29-venue-geofence.md).
- cams-h5 client implementation, real-device accuracy at NUIST venues, GPS
  spoofing tests, indoor calibration, production deployment, and any
  performance measurement are **PENDING / NOT MEASURED**. This feature is
  outside the Cloud and ML course experiment scopes.
