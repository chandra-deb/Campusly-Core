# Measuring walk-in attendance with two checks

**Draft** · Campusly L2 backend

At a campus match, someone can turn up just for the second half. The president
still needs to know how many students checked in and how many made both
attendance checks. Asking spectators to reserve a seat first would change how
people attend the match.

We kept the registration record and moved its creation to the first verified
check-in. An assigned volunteer can look up and mark a student whose phone is
unavailable. The next check-in adds a mark to a different window. A student who
makes the closing check only appears as one of two. A student who makes both
finishes at two of two.

Two requests can reach the server if a QR scan arrives while a volunteer is
marking the same student. PostgreSQL keeps one registration, one mark for that
window, and one volunteer log.
A write failure rolls back all three
changes. The [backend tests](../../tests/test_walk_in_attendance.py) exercise
that behavior on independent connections.

Existing reports use those records immediately, so a president can see who
has made every check so far during the match. The
[attendance architecture](../architecture/attendance.md) shows the transaction.
