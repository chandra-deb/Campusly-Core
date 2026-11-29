# Reusable venues and check-in geofences — backend

**Scope** — User-authorized CAMS backend implementation on staging baseline
`3af5e98` (after the walk-in attendance merge). The messaging and AI research
milestone schedule is independent. cams-h5 client work is not part of this run.

**Implementation** — A `venues` catalog with admin-managed campus venues and
president-managed org venues; a per-session geofence copied from a venue or raw
WGS-84 coordinates; server-side Haversine validation on all four check-in
paths. Modes are `OFF`, `ADVISORY`, and `ENFORCED`. Audit stores distance and
accuracy, not raw student coordinates.
[ADR-0028](../decisions/0028-venue-geofence.md) records the design and API.

**Scope revision** — The owner chose to let presidents create org-scoped
venues initially rather than relying only on admin-seeded venues. The session
copies venue coordinates, so later venue edits do not move configured or live
events. A dedicated geofence endpoint permits live-session correction because
the existing session-update endpoint refuses live or past sessions.

**Failure and recovery** — No production failure occurred locally. The policy
was designed so `ADVISORY` can validate a venue before `ENFORCED` blocks
students; enforced failures return structured codes with distance and radius.

**Verification** — Python 3.14.3 and pytest 9.0.1 in the repository virtual
environment, with disposable PostgreSQL 15 and fake Redis.

- `uv run pytest tests/test_venue_geofence.py -q` — 8 passed in 10.48 seconds.
  Covered Haversine math, all failure codes and modes, venue permissions,
  copy-on-select semantics, enforced blocking, advisory logging, and manual
  marking with a required location.
- `uv run pytest tests/test_walk_in_attendance.py -q` — 5 passed in 14.49
  seconds. Existing walk-in QR and manual flows were unchanged.
- `uv run pytest -q` — 659 passed, 1 skipped in 439.94 seconds. One opt-in H5
  browser test was skipped as before.

**Acceptance** — Owner review is pending. Device/H5 testing at real campus
venues, GPS spoofing resistance, indoor calibration, and production deployment
were outside this backend run. No map SDK, geocoding, PostGIS, or WeChat
mini-program target was added.
