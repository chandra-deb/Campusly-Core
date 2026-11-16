"""Shared admission mode and withdrawal policy, with no persistence side effects."""
from datetime import timedelta

from app.core.constants import WITHDRAWAL_LOCKDOWN_HOURS
from app.exceptions import ValidationError
from app.models.enums import RegistrationMode
from app.utils.datetime_utils import ensure_timezone_aware


def withdrawal_deadline(start_date):
    start = ensure_timezone_aware(start_date)
    return start - timedelta(hours=WITHDRAWAL_LOCKDOWN_HOURS) if start else None


def require_individual(activity):
    if activity.registration_mode == RegistrationMode.TEAM:
        raise ValidationError("Use this activity's team registration commands.",
                              details={"code": "TEAM_REGISTRATION_REQUIRED"})
