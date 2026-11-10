"""Shared priority timing and immutable application ordering."""
from datetime import timedelta

from app.utils.datetime_utils import ensure_timezone_aware

PRIORITY_ALLOCATION_DELAY = timedelta(seconds=60)


def final_position_at(activity):
    if activity.is_priority_activity and activity.registration_close:
        return ensure_timezone_aware(activity.registration_close) + PRIORITY_ALLOCATION_DELAY
    return None


def application_sort_key(application):
    return (
        not application.used_member_invite,
        not application.is_level_priority,
        not application.is_priority,
        ensure_timezone_aware(application.registered_at),
        application.ticket_number or 0,
        application.id,
    )


def waitlist_sort_key(entry, department=None, activity=None):
    if entry.allocation_rank is not None:
        return (0, entry.allocation_rank)
    # Compatibility for waitlists created before immutable priority snapshots.
    major_match = entry.is_priority
    if entry.ticket_number is None and activity and department:
        major_match = department.upper() in [d.upper() for d in activity.priority_departments]
    return (1, not entry.used_member_invite, not entry.is_level_priority,
            not major_match, ensure_timezone_aware(entry.joined_at),
            entry.ticket_number or 0, entry.id)
