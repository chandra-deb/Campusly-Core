# ADR-0028 Reusable venues and session check-in geofences

**Status** — Backend implemented for owner review. cams-h5 (uni-app) client work is pending.

## Context

Walk-in attendance (ADR-0027) verifies that a student was marked by an assigned
volunteer, but it does not verify *where* the check-in happened. For a sports
audience, a QR token displayed on a volunteer's phone can be photographed or
forwarded. Organizers also need a reusable way to describe a venue without
re-entering coordinates for every session.

The client is cams-h5, built with uni-app. `uni.getLocation({ type: 'wgs84' })`
works in the mobile browser now and in the later APK build, so no separate
map SDK or coordinate conversion is required for this slice.

## Decision

- Add a `venues` table holding a WGS-84 center, a default radius, and an
  optional `org_id`. `org_id = NULL` means a campus-wide venue managed by
  admins; an org venue may be created and edited by that organization's
  president. Venues are deactivated, never hard-deleted.
- Add `venue_id`, `geofence_mode`, `latitude`, `longitude`, `radius_m`, and
  audit fields to `activity_sessions`. Selecting a venue **copies** its
  coordinates and radius into the session. Editing a venue later does not
  move already-configured or live sessions.
- `geofence_mode` is `OFF`, `ADVISORY`, or `ENFORCED`. `ADVISORY` records the
  outcome but never blocks a check-in; `ENFORCED` rejects a failed check-in.
  The geofence endpoint deliberately permits live sessions so a misplaced pin
  can be corrected during an event.
- Every check-in path evaluates location on the server: legacy `/scan`,
  token `/mark`, volunteer `/mark`, and volunteer manual marking. The client's
  "inside" flag is never trusted. Coordinates are WGS-84 only.
- Policy: reject when accuracy exceeds 100 m or a captured timestamp is older
  than 60 s; accept when `distance <= radius + min(accuracy, 30 m)`. On failure
  store `OUTSIDE`, `INACCURATE`, `MISSING`, or `STALE` on `AttendanceCheck`.
  `OVERRIDE` is reserved for a future explicit operator override.
- Store distance and accuracy, **not** raw student coordinates, on the
  attendance record. This keeps enough evidence for a dispute with less PII.

## API contract

| Task | Endpoint and fields |
|---|---|
| List venues | `GET /api/venues` — campus venues plus caller's org venues |
| Create venue | `POST /api/venues` with `name`, `latitude`, `longitude`, `default_radius_m`, optional `org_id` |
| Edit venue | `PATCH /api/venues/{venue_id}` |
| Deactivate venue | `DELETE /api/venues/{venue_id}` |
| Set session zone | `PATCH /api/activities/{activity_id}/sessions/{session_id}/geofence` with `mode` plus either `venue_id` or `latitude`/`longitude`/`radius_m` |
| Check in | Existing `POST /api/attendance/mark`, `/scan`, and manual-mark endpoints now accept `latitude`, `longitude`, `accuracy_m`, `location_captured_at` |

Failed enforced checks return `LOCATION_REQUIRED`, `LOCATION_INACCURATE`,
`LOCATION_STALE`, or `OUTSIDE_GEOFENCE` with distance and radius in `details`.

## Migration

Revision `7c1d2e3f4a5b` creates `venues` and adds the geofence columns.
Downgrade drops all of them; unlike ADR-0027, no history-preservation guard is
needed because geofence results are audit metadata and the venue table has no
independent business records.

## Consequences and limitations

- No map picker, geocoding, PostGIS, or polygon zones in this slice. An
  organizer captures a point on a phone while standing at the venue.
- GPS can be spoofed and indoor accuracy can be poor. Geofencing is a
  deterrent, not proof of presence. For credit-bearing events, use volunteer
  verification and consider a rotating gate QR. Do not enable `ENFORCED` at an
  indoor venue without field calibration.
- H5 requires HTTPS for browser geolocation; plain HTTP on a LAN IP fails.
- A faculty/admin can manage campus venues; presidents manage their own.
- cams-h5 UI work (venue dropdown, "use my current location", radius presets,
  test button, and error states) is outside this backend change.
