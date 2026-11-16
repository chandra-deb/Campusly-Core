"""
Special QR Token Utilities - rotating tokens shown by STUDENTS, scanned by VOLUNTEERS.

This is the mirror image of the volunteer QR flow (app/utils/volunteer_token.py):
- Volunteer flow: volunteer displays the rotating QR, students scan it
- Special flow:   the registered student displays the rotating QR on their
                  phone, and a volunteer scans it to mark the student as
                  SPECIAL for the activity (activity-wide, not session-wide)

Token design (TOTP-style):
- Fixed 30-second rotation interval
- HMAC-SHA256 over payload "{student_id}:{activity_id}:{interval}"
- Tokens are 16 hex chars (first 16 chars of the digest)
- Grace of ±1 interval handles clock drift between devices
- The secret is issued per (student, activity) when the student activates
  their QR, and cleared when the president closes the special check window

QR payload format (what gets encoded in the QR image):
    "{student_id}:{activity_id}:{token}"
    e.g. "456:789:9f2a3b4c5d6e7f80"

The payload includes the student_id so the backend can look up the secret
directly (no guessing loop) and detect duplicates instantly. The activity_id
in the payload AND in the HMAC means a token for activity A can never be
validated for activity B.
"""

import hashlib
import hmac
import time
from typing import Optional

from app.utils.volunteer_token import generate_secret_key  # re-exported for reuse

# Fixed 30-second rotation interval (per feature spec)
ROTATION_INTERVAL_SECONDS = 30

# Accept 1 previous interval for grace period (backward clock drift only).
# Max token lifetime = current 30s + previous 30s = ~60 seconds.
GRACE_INTERVALS = 1

# Tokens are the first 16 hex chars of the HMAC digest
TOKEN_LENGTH = 16


def generate_token_for_interval(
    secret_key: str,
    student_id: int,
    activity_id: int,
    interval: int,
) -> str:
    """
    Generate the expected HMAC token for a specific time interval.
    """
    payload = f"{student_id}:{activity_id}:{interval}"
    return hmac.new(
        secret_key.encode("utf-8"),
        payload.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()[:TOKEN_LENGTH]


def get_current_interval() -> int:
    """Get the current TOTP interval number based on UTC time."""
    return int(time.time()) // ROTATION_INTERVAL_SECONDS


def generate_current_token(
    secret_key: str,
    student_id: int,
    activity_id: int,
) -> str:
    """
    Generate the current token for a student's special QR.

    Primarily for testing; the frontend generates tokens with the same
    algorithm after activating the QR.
    """
    return generate_token_for_interval(
        secret_key, student_id, activity_id, get_current_interval()
    )


def validate_token(
    secret_key: str,
    student_id: int,
    activity_id: int,
    provided_token: str,
) -> Optional[int]:
    """
    Validate a student's special QR token.

    Checks the current interval and previous GRACE_INTERVALS intervals.
    Uses timing-safe comparison to prevent timing attacks.

    Returns:
        The matching interval number if valid, None if invalid.
    """
    current_interval = get_current_interval()

    for offset in range(GRACE_INTERVALS + 1):
        interval = current_interval - offset
        expected = generate_token_for_interval(secret_key, student_id, activity_id, interval)
        if hmac.compare_digest(provided_token.lower(), expected.lower()):
            return interval

    return None


def build_qr_payload(student_id: int, activity_id: int, token: str) -> str:
    """Build the string that gets encoded into the QR image."""
    return f"{student_id}:{activity_id}:{token}"


def parse_qr_payload(payload: str) -> Optional[tuple[int, int, str]]:
    """
    Parse a special QR payload "{student_id}:{activity_id}:{token}".

    Returns:
        (student_id, activity_id, token) or None if malformed.
    """
    try:
        parts = payload.strip().split(":")
        if len(parts) != 3:
            return None
        student_id_raw, activity_id_raw, token = parts
        if not student_id_raw.isdigit() or not activity_id_raw.isdigit():
            return None
        token = token.strip().lower()
        if len(token) != TOKEN_LENGTH or not all(c in "0123456789abcdef" for c in token):
            return None
        return int(student_id_raw), int(activity_id_raw), token
    except Exception:
        return None
