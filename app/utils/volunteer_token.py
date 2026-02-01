"""
Volunteer Token Utilities - HMAC-based rotating token generation and validation.

This module implements TOTP-style token generation for volunteer verification mode.
Volunteers display QR codes with rotating tokens; students scan to mark attendance.

Design Notes:
- Fixed 10-second rotation interval (not configurable)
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
ROTATION_INTERVAL_SECONDS = 10

# Accept previous interval for grace period (handles clock drift)
GRACE_INTERVALS = 1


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
    
    Checks the current interval and previous intervals (grace period)
    to handle clock drift between volunteer and student devices.
    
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
    
    # Check current and previous intervals (grace period)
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
