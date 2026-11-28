"""
Security utilities for authentication and authorization.
Handles JWT tokens and password hashing.
"""
import bcrypt


def hash_password(password: str) -> str:
    """
    Hash a plain password using bcrypt.
    
    Note: Bcrypt has a 72-byte limit. Passwords longer than 72 bytes
    are automatically truncated to comply with this limit.
    
    Returns:
        A bcrypt hash string (starts with $2b$)
    """
    # Bcrypt has a 72-byte limit - truncate if necessary
    password_bytes = password.encode('utf-8')
    if len(password_bytes) > 72:
        password_bytes = password_bytes[:72]
    
    # Generate salt and hash
    salt = bcrypt.gensalt()
    hashed = bcrypt.hashpw(password_bytes, salt)
    
    # Return as string
    return hashed.decode('utf-8')


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """
    Verify a plain password against a hashed password.
    
    Note: Automatically truncates passwords to 72 bytes to match
    the truncation done during hashing.
    
    Args:
        plain_password: The plain text password to verify
        hashed_password: The bcrypt hash to verify against
    
    Returns:
        True if password matches, False otherwise
    """
    # Bcrypt has a 72-byte limit - truncate if necessary
    password_bytes = plain_password.encode('utf-8')
    if len(password_bytes) > 72:
        password_bytes = password_bytes[:72]
    
    # Convert hash to bytes
    hashed_bytes = hashed_password.encode('utf-8')
    
    try:
        return bcrypt.checkpw(password_bytes, hashed_bytes)
    except (ValueError, AttributeError):
        # Invalid hash format
        return False


# JWT Token Functions
from datetime import datetime, timedelta, timezone
from jose import JWTError, jwt
from app.core.config import settings
from app.exceptions import AuthenticationError


def create_access_token(data: dict, expires_delta: timedelta | None = None) -> str:
    """
    Create a JWT access token.
    
    Args:
        data: Payload data to encode (typically {"sub": user_id})
        expires_delta: Optional custom expiration time
    
    Returns:
        Encoded JWT token string
    """
    to_encode = data.copy()
    
    if expires_delta:
        expire = datetime.now(timezone.utc) + expires_delta
    else:
        expire = datetime.now(timezone.utc) + timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)
    
    to_encode.update({"exp": expire, "type": "access"})
    encoded_jwt = jwt.encode(to_encode, settings.SECRET_KEY, algorithm=settings.ALGORITHM)
    return encoded_jwt


def create_refresh_token(data: dict, expires_delta: timedelta | None = None) -> str:
    """
    Create a JWT refresh token.
    
    Args:
        data: Payload data to encode (typically {"sub": user_id})
        expires_delta: Optional custom expiration time
    
    Returns:
        Encoded JWT token string
    """
    to_encode = data.copy()
    
    if expires_delta:
        expire = datetime.now(timezone.utc) + expires_delta
    else:
        expire = datetime.now(timezone.utc) + timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS)
    
    from secrets import token_urlsafe
    to_encode.update({"exp": expire, "type": "refresh", "jti": token_urlsafe(32)})
    encoded_jwt = jwt.encode(to_encode, settings.SECRET_KEY, algorithm=settings.ALGORITHM)
    return encoded_jwt


def verify_token(token: str, expected_type: str = "access") -> dict:
    """
    Verify and decode a JWT token.
    
    Args:
        token: JWT token string to verify
        expected_type: Expected token type ("access" or "refresh")
    
    Returns:
        Decoded payload dictionary
    
    Raises:
        AuthenticationError: If token is invalid, expired, or wrong type
    """
    try:
        payload = jwt.decode(token, settings.SECRET_KEY, algorithms=[settings.ALGORITHM])
        
        # Verify token type
        token_type: str | None = payload.get("type")
        if token_type != expected_type:
            raise AuthenticationError(f"Invalid token type. Expected {expected_type}")
        
        return payload
    
    except JWTError as e:
        raise AuthenticationError(f"Invalid token: {str(e)}")


def create_tokens_for_user(
    user_id: str,
    student_id: int | None = None,
    student_email: str | None = None,
    password_hash: str | None = None,
) -> tuple[str, str]:
    """
    Create both access and refresh tokens for a user.
    
    Args:
        user_id: User's unique identifier
        student_id: Optional Student ID (for student users) to bake into the token
        student_email: Optional student email to bake into the token
    
    Returns:
        Tuple of (access_token, refresh_token)
    """
    access_payload = {"sub": user_id}
    if student_id:
        access_payload["student_id"] = student_id
    if student_email:
        access_payload["student_email"] = student_email
        
    access_token = create_access_token(data=access_payload)
    refresh_payload = {"sub": user_id}
    if password_hash is not None:
        refresh_payload["password_version"] = password_version(password_hash)
    refresh_token = create_refresh_token(data=refresh_payload)
    return access_token, refresh_token


def password_version(password_hash: str) -> str:
    """Bind refresh tokens to the current password without exposing its hash."""
    import hashlib
    import hmac
    return hmac.new(settings.SECRET_KEY.encode(), password_hash.encode(), hashlib.sha256).hexdigest()


def generate_verification_code() -> str:
    """
    Generate a 6-digit numeric verification code.
    
    Uses secrets module for cryptographically secure random generation.
    Returns a zero-padded string (e.g., "048291").
    """
    import secrets
    return f"{secrets.randbelow(1000000):06d}"


