# Frontend guide — venue check-in geofence

**Audience:** cams-h5 (uni-app) team  
**Backend branch:** `feat/venue-geofence`  
**Status:** API is implemented; client work is pending owner review.

## Scope and assumptions

- Coordinates are **WGS-84** everywhere. Use `uni.getLocation({ type: 'wgs84' })`.
  Do not send Amap/GCJ-02 or Baidu/BD-09 coordinates without converting them.
- There is **no map SDK, geocoding, or place-search endpoint** in this slice.
  “Search location” in the modal means filtering the venues returned by
  `GET /venues` by name. “Add new location” means capturing the phone's current
  GPS position while standing at the venue.
- H5 geolocation needs **HTTPS**. `localhost` works in development. APK builds
  need foreground location permissions in the manifest; no background location.
- Organizers are on a phone. Desktop setup is not a target.

## Modal UX (recommended)

Open a **Check-in location** modal from the session editor. Keep everything in one modal:

1. **Search** — text input filters the `GET /venues` list locally by name. Show
   venue name, owner badge (`campus` / your org), and default radius.
2. **Add new location** — name field, **Use my current location** button,
   radius control, then **Create**. The new venue is org-scoped automatically
   by passing the activity's `org_id`.
3. **Radius** — presets `30 m` (gate), `75 m` (building), `150 m` (stadium),
   plus a custom input from 10 to 500 m. Show accuracy from the GPS fix; warn
   if it is above ~30 m and ask the user to retry.
4. **Mode** — `OFF`, `ADVISORY` (log only), `ENFORCED` (block outside check-ins).
   Recommend `ADVISORY` first, then switch to `ENFORCED` after field testing.
5. **Test** — show current distance from the chosen center and whether it is
   inside the radius. Compute this in the client for instant feedback; the
   server still enforces it.
6. **Save** — call the geofence endpoint below. Editing a saved venue is done
   with `PATCH /venues/{id}` inside the same modal; the user can then save the
   session again to re-copy the updated coordinates.

> Editing a venue does **not** move sessions that already copied its coordinates.
> If the president wants to apply a corrected venue to this session, call the
> geofence `PATCH` again.

## Auth

All endpoints use the existing bearer token. President or admin only for writes;
students can read venue geofences through the activity/session response.

## Endpoints

### Venues

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/venues` | Campus venues + venues of orgs the caller presides over |
| POST | `/api/venues` | Create a venue |
| PATCH | `/api/venues/{venue_id}` | Edit name, coordinates, or default radius |
| DELETE | `/api/venues/{venue_id}` | Deactivate (soft delete) |

`POST /api/venues`

```json
{
  "name": "North Field",
  "latitude": 32.05,
  "longitude": 118.05,
  "default_radius_m": 75,
  "org_id": 12
}
```

- President: `org_id` is required and must be an org they preside over.
- Admin: omit `org_id` to create a campus-wide venue.

`PATCH /api/venues/{venue_id}` — send only changed fields:

```json
{ "name": "North Field Gate 2", "latitude": 32.051, "longitude": 118.05 }
```

Latitude/longitude must be sent together. Radius range: 10–500 m.

`GET /api/venues` response item:

```json
{
  "id": 7,
  "name": "North Field",
  "latitude": 32.05,
  "longitude": 118.05,
  "default_radius_m": 75,
  "org_id": 12,
  "is_active": true,
  "created_at": "...",
  "updated_at": "..."
}
```

### Session geofence

| Method | Path | Purpose |
|---|---|---|
| PATCH | `/api/activities/{activity_id}/sessions/{session_id}/geofence` | Set or clear the check-in zone |

Body — choose **one** source:

```json
{ "mode": "ADVISORY", "venue_id": 7 }
```

or:

```json
{ "mode": "ENFORCED", "latitude": 32.05, "longitude": 118.05, "radius_m": 75 }
```

To clear:

```json
{ "mode": "OFF" }
```

`venue_id` and raw coordinates are mutually exclusive. When a venue is used,
the backend copies its coordinates and radius into the session and sets the
session's human-readable `location` label to the venue name. This endpoint is
allowed even while the session is live so a misplaced pin can be corrected.

The activity/session response exposes the effective zone:

```json
{
  "id": 21,
  "geofence_mode": "ENFORCED",
  "venue_id": 7,
  "latitude": 32.05,
  "longitude": 118.05,
  "radius_m": 75,
  "geofence": {
    "mode": "ENFORCED",
    "venue_id": 7,
    "latitude": 32.05,
    "longitude": 118.05,
    "radius_m": 75
  }
}
```

### Student check-in

No new endpoint. Add these optional fields to the existing check-in requests:

- `POST /api/attendance/mark` (both static and volunteer modes)
- `POST /api/attendance/scan` (legacy)
- `POST /api/sessions/{id}/volunteer/windows/{window_id}/mark-manual`

```json
{
  "token": "...",
  "latitude": 32.05,
  "longitude": 118.05,
  "accuracy_m": 12.5,
  "location_captured_at": "2026-11-29T10:15:00Z"
}
```

The server never trusts a client-side `inside` flag. It computes the distance
and applies the policy. Raw student coordinates are not stored; only distance,
accuracy, capture time, and the result are kept for audit.

## Result and error codes

| Code | Meaning | Suggested UI |
|---|---|---|
| `LOCATION_REQUIRED` | No coordinates sent for an enforced zone | “Enable location or ask a volunteer to mark you.” |
| `LOCATION_INACCURATE` | Accuracy above 100 m | “GPS signal is weak. Move outdoors or ask a volunteer.” |
| `LOCATION_STALE` | Reading older than 60 s | “Location expired. Scan again.” |
| `OUTSIDE_GEOFENCE` | Distance exceeds radius + accuracy buffer | “You are outside the check-in area. Move closer.” Includes `distance_m` and `radius_m` in `details`. |
| `GEOFENCE_MISCONFIGURED` | Zone enabled but center/radius missing | Contact the organizer. |

Acceptance rule: `distance <= radius + min(accuracy, 30 m)`. Accuracy above
100 m is rejected. In `ADVISORY` mode the same evaluation is recorded but the
check-in is allowed.

## Example: uni-app location capture

```js
uni.getLocation({
  type: 'wgs84',
  success: (res) => {
    // res.latitude, res.longitude, res.accuracy (metres)
    // send with the check-in or use for the venue "Add new location" button
  },
  fail: () => {
    // H5: browser permission denied or insecure context
    // APK: OS permission denied
    // show the volunteer/manual fallback message
  },
})
```

## Frontend acceptance checklist

- [ ] Modal contains search, add-new, radius, mode, test, and save.
- [ ] Search filters `GET /venues`; no external map provider is required.
- [ ] New venue uses the activity's `org_id` and current WGS-84 GPS.
- [ ] Radius presets and custom 10–500 m input are validated.
- [ ] Test shows distance and inside/outside before saving.
- [ ] Check-in requests include location fields when a zone is enabled.
- [ ] All five error codes have human-readable messages and a fallback.
- [ ] `ADVISORY` is offered before `ENFORCED`.
