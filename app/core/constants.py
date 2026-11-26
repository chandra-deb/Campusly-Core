"""
Application-wide constants.
"""

# Time in hours before activity start when the roster is locked.
# - Waitlist expires
# - Withdrawals are disabled
# - Leaving waitlist is disabled
WITHDRAWAL_LOCKDOWN_HOURS = 1
REGISTRATION_LOCKDOWN_DAYS = 0

# Informational reminder sent to registered students this many hours before
# the activity starts. It leaves a two-hour window to withdraw before the
# withdrawal lock and waitlist expiry at WITHDRAWAL_LOCKDOWN_HOURS.
ATTENDANCE_REMINDER_HOURS_BEFORE = 3

# Attendance windows may open this many minutes before the session starts.
# This allows presidents to begin early check-in; students can scan as soon
# as the window opens (scan validation only requires now >= opens_at).
ATTENDANCE_EARLY_OPENING_MINUTES = 20