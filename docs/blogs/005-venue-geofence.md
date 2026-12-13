# Checking in at the right place

**Draft** · Campusly venue geofence backend

A QR code on a volunteer's phone can be photographed and sent to a friend in a
dormitory ten minutes away. The walk-in attendance flow already records *who*
marked a student and *when*. It does not answer *where*.

We added a small venue catalog and a check-in zone on each session. An organizer
standing at the field taps "use my current location" on a phone, picks a radius,
and saves. Presidents can add venues for their own organizations; campus-wide
venues stay with the admins. A saved venue is copied into the session, so
fixing a typo in the catalog later does not silently move an event that is
already running.

At check-in, the app sends coordinates and the device's accuracy estimate. The
server computes the distance itself and never trusts a client-side "inside"
flag. We start in advisory mode: every check-in is recorded with its distance,
but nothing is blocked. After a couple of events we can see whether the radius
is sensible, then switch an outdoor venue to enforced mode.

The trade-off is honesty. GPS can be spoofed, and a gym roof can scatter a
signal by tens of meters. A geofence is a deterrent, not proof. That is why the
attendance record keeps distance and accuracy rather than exact coordinates,
and why volunteer verification remains the stronger check. The
[backend tests](../../tests/test_venue_geofence.py) cover the boundary cases;
the [architecture diagram](../architecture/attendance.md) shows where the
decision happens.
