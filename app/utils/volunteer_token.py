"""
Volunteer Token Utilities - HMAC-based rotating token generation and validation.

This module implements TOTP-style token generation for volunteer verification mode.
Volunteers display QR codes with rotating tokens; students scan to mark attendance.

Design Notes:
- Fixed 20-second rotation interval (not configurable, increased for testing)
- Uses HMAC-SHA256 for token generation
- Grace period of ±1 interval for clock drift tolerance
- Tokens are 16 characters (first 16 hex chars of HMAC digest)
"""

import hmac
import hashlib
import secrets
import time
from typing import Optional

# Fixed rotation interval - not configurable per design doc
# 5-second intervals: frontend refreshes QR every 5 seconds,
# backend accepts current + 2 previous interval = max ~10 second token lifetime
ROTATION_INTERVAL_SECONDS = 5


# Accept 2 previous intervals for grace period (backward clock drift only)
GRACE_INTERVALS = 2


def generate_secret_key() -> str:
    """
    Generate a cryptographically secure 64-character secret key.
    
    Called when a volunteer starts their shift to get a new secret.
    This key is used for HMAC token generation.
    
    Returns:
        64-character hex string
    """
    return secrets.token_hex(32)  # 32 bytes = 64 hex chars


def generate_token_for_interval(
    secret_key: str,
    volunteer_id: int,
    window_id: int,
    interval: int
) -> str:
    """
    Generate the expected HMAC token for a specific time interval.
    
    Args:
        secret_key: The volunteer's 64-char secret key
        volunteer_id: The volunteer's student ID
        window_id: The attendance window ID
        interval: The TOTP interval number
        
    Returns:
        16-character hex token
    """
    payload = f"{volunteer_id}:{window_id}:{interval}"
    token = hmac.new(
        secret_key.encode('utf-8'),
        payload.encode('utf-8'),
        hashlib.sha256
    ).hexdigest()[:16]
    return token


def get_current_interval() -> int:
    """Get the current TOTP interval number based on UTC time."""
    return int(time.time()) // ROTATION_INTERVAL_SECONDS


def generate_current_token(
    secret_key: str,
    volunteer_id: int,
    window_id: int
) -> str:
    """
    Generate the current token for a volunteer's QR code.
    
    This is primarily for testing. In production, the frontend
    generates tokens using the same algorithm.
    
    Args:
        secret_key: The volunteer's 64-char secret key
        volunteer_id: The volunteer's student ID  
        window_id: The attendance window ID
        
    Returns:
        16-character hex token for the current interval
    """
    interval = get_current_interval()
    return generate_token_for_interval(secret_key, volunteer_id, window_id, interval)


def validate_token(
    secret_key: str,
    volunteer_id: int,
    window_id: int,
    provided_token: str
) -> Optional[int]:
    """
    Validate a volunteer QR token.
    
    Checks the current interval and previous GRACE_INTERVALS intervals
    to handle backward clock drift between volunteer and student devices.
    
    With ROTATION_INTERVAL_SECONDS=5 and GRACE_INTERVALS=2, this gives
    a maximum token lifetime of ~15 seconds (current 5s + previous 10s).
    
    Uses timing-safe comparison to prevent timing attacks.
    
    Args:
        secret_key: The volunteer's 64-char secret key
        volunteer_id: The volunteer's student ID
        window_id: The attendance window ID
        provided_token: The token from the scanned QR code
        
    Returns:
        The matching interval number if valid, None if invalid
    """
    current_interval = get_current_interval()
    
    # Check current and previous intervals (backward grace only)
    for offset in range(GRACE_INTERVALS + 1):
        interval = current_interval - offset
        expected_token = generate_token_for_interval(
            secret_key,
            volunteer_id,
            window_id,
            interval
        )
        # Use timing-safe comparison to prevent timing attacks
        if hmac.compare_digest(provided_token.lower(), expected_token.lower()):
            return interval
    
    return None


def get_seconds_until_next_rotation() -> int:
    """
    Get seconds until the next token rotation.
    
    Useful for frontend countdown display.
    
    Returns:
        Seconds remaining until next rotation (0-9)
    """
    now_seconds = int(time.time())
    elapsed_in_interval = now_seconds % ROTATION_INTERVAL_SECONDS
    return ROTATION_INTERVAL_SECONDS - elapsed_in_interval


# ==================== Phase 4: Time Sync Detection ====================

# Time sync thresholds (in seconds)
TIME_SYNC_WARNING_THRESHOLD = 15  # Warn if drift > 15 seconds
TIME_SYNC_ERROR_THRESHOLD = 30    # Error hint if drift > 30 seconds


def check_time_sync(client_timestamp: int) -> dict:
    """
    Check time synchronization between client and server.
    
    Compares client-provided timestamp with server time to detect
    clock drift that could cause QR validation failures.
    
    Args:
        client_timestamp: Unix timestamp from client device
        
    Returns:
        dict with:
            - server_time: Current server Unix timestamp
            - drift_seconds: Difference (positive = client ahead, negative = client behind)
            - is_synced: True if within acceptable drift
            - warning: Warning message if drift is problematic
            - hint: Actionable hint for the user if needed
    """
    server_timestamp = int(time.time())
    drift_seconds = client_timestamp - server_timestamp
    abs_drift = abs(drift_seconds)
    
    result = {
        "server_time": server_timestamp,
        "drift_seconds": drift_seconds,
        "is_synced": abs_drift <= TIME_SYNC_WARNING_THRESHOLD,
        "warning": None,
        "hint": None,
    }
    
    if abs_drift > TIME_SYNC_ERROR_THRESHOLD:
        direction = "ahead" if drift_seconds > 0 else "behind"
        result["warning"] = f"Your device clock is {abs_drift} seconds {direction} of server time."
        result["hint"] = "Please sync your device clock with network time. On most phones: Settings → Date & Time → Enable 'Automatic date & time'."
    elif abs_drift > TIME_SYNC_WARNING_THRESHOLD:
        direction = "ahead" if drift_seconds > 0 else "behind"
        result["warning"] = f"Your device clock is slightly off ({abs_drift}s {direction}). QR codes may occasionally fail."
        result["hint"] = "Consider enabling automatic time sync in your device settings."
    
    return result


def get_server_time() -> int:
    """Get current server Unix timestamp (UTC)."""
    return int(time.time())
