# Measuring walk-in attendance with two checks

**Draft** · Campusly L2 backend

At a campus match, someone can turn up just for the second half. The president
still needs to know how many students checked in and how many made both
attendance checks. Asking spectators to reserve a seat first would change how
people attend the match.

We kept the registration record and moved its creation to the first verified
check-in. The next check-in adds a mark to a different window. A student who
makes the closing check only appears as one of two. A student who makes both
finishes at two of two.

Two people can report the same student at once if a QR scan succeeds just as a
volunteer enters the student number. PostgreSQL keeps one registration, one mark
for that window, and one volunteer log. A write failure rolls back all three
changes. The [backend tests](../../tests/test_walk_in_attendance.py) exercise
that behavior on independent connections.

We report the number of unique students who checked in and the number who
completed every check. Anyone who watched without checking in is outside that
measurement. The [attendance architecture](../architecture/attendance.md)
shows the transaction.
