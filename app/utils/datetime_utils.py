"""Utility functions for timezone-aware datetime handling."""

from datetime import datetime, timezone
from typing import Optional


def ensure_timezone_aware(dt: Optional[datetime]) -> Optional[datetime]:
    """
    Ensure a datetime is timezone-aware (UTC).
    
    Converts naive datetimes to UTC-aware.
    Leaves already-aware datetimes unchanged.
    Returns None if input is None.
    
    Args:
        dt: Datetime object (may be naive or aware) or None
        
    Returns:
        Timezone-aware datetime in UTC, or None if input was None
        
    Example:
        >>> naive_dt = datetime(2025, 1, 1, 12, 0, 0)
        >>> aware_dt = ensure_timezone_aware(naive_dt)
        >>> aware_dt.tzinfo is not None
        True
        >>> ensure_timezone_aware(None) is None
        True
    """
    if dt is None:
        return None
    
    if dt.tzinfo is None:
        # Naive datetime - assume it's in UTC and make it aware
        return dt.replace(tzinfo=timezone.utc)
    
    # Already aware - return as-is
    return dt
