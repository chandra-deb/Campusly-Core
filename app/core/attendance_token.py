"""
Attendance QR Token utilities.
Generates and verifies signed JWT tokens for attendance windows.

Token contains:
- window_id: The attendance window ID
- activity_id: The activity ID (for context)
- session_id: The session ID (for context)
- exp: Expiry timestamp (when window closes)
- iat: Issued at timestamp
- type: "attendance" (to distinguish from auth tokens)
"""
from datetime import datetime, timezone
from typing import Optional
from jose import JWTError, jwt
from pydantic import BaseModel

from app.core.config import settings
from app.exceptions import ValidationError


class AttendanceTokenPayload(BaseModel):
    """Payload structure for attendance QR tokens."""
    window_id: int
    activity_id: int
    session_id: int
    exp: datetime
    iat: datetime
    type: str = "attendance"


def create_attendance_token(
    window_id: int,
    session_id: int,
    activity_id: int,
    expires_at: datetime
) -> str:
    """
    Create a signed JWT token for attendance QR code.
    
    Args:
        window_id: The attendance window ID
        session_id: The activity session ID
        activity_id: The activity ID
        expires_at: When the token expires (typically window.closes_at)
    
    Returns:
        Signed JWT token string
    
    Example:
        token = create_attendance_token(
            window_id=123,
            session_id=456,
            activity_id=789,
            expires_at=window.closes_at
        )
        # Returns: "eyJ0eXAiOiJKV1QiLCJhbGciOiJIUzI1NiJ9..."
    """
    now = datetime.now(timezone.utc)
    
    payload = {
        "window_id": window_id,
        "session_id": session_id,
        "activity_id": activity_id,
        "exp": expires_at,
        "iat": now,
        "type": "attendance"
    }
    
    return jwt.encode(payload, settings.SECRET_KEY, algorithm=settings.ALGORITHM)


def decode_attendance_token(token: str) -> AttendanceTokenPayload:
    """
    Decode and validate an attendance QR token.
    
    Args:
        token: The JWT token string from QR code
    
    Returns:
        AttendanceTokenPayload with decoded data
    
    Raises:
        ValidationError: If token is invalid, expired, or wrong type
    
    Example:
        try:
            payload = decode_attendance_token(token)
            print(f"Window ID: {payload.window_id}")
        except ValidationError as e:
            print(f"Invalid token: {e}")
    """
    try:
        payload = jwt.decode(
            token,
            settings.SECRET_KEY,
            algorithms=[settings.ALGORITHM]
        )
    except JWTError as e:
        # Token is invalid or expired
        error_msg = str(e).lower()
        if "expired" in error_msg:
            raise ValidationError("This QR code has expired.")
        raise ValidationError("Invalid QR code. Please scan again.")
    
    # Verify token type
    if payload.get("type") != "attendance":
        raise ValidationError("Invalid QR code type.")
    
    # Validate required fields
    required_fields = ["window_id", "session_id", "activity_id", "exp", "iat"]
    for field in required_fields:
        if field not in payload:
            raise ValidationError("Invalid QR code format.")
    
    return AttendanceTokenPayload(
        window_id=payload["window_id"],
        session_id=payload["session_id"],
        activity_id=payload["activity_id"],
        exp=datetime.fromtimestamp(payload["exp"], tz=timezone.utc),
        iat=datetime.fromtimestamp(payload["iat"], tz=timezone.utc),
        type=payload["type"]
    )


def generate_deep_link_url(token: str) -> str:
    """
    Generate the full deep link URL for the attendance QR code.
    
    Args:
        token: The signed JWT token
    
    Returns:
        Full URL: https://cams.app/attendance?token=...
    
    Example:
        url = generate_deep_link_url(token)
        # Returns: "https://cams.app/attendance?token=eyJ..."
        # This URL is encoded in the QR code
    """
    return f"https://cams.app/attendance?token={token}"
