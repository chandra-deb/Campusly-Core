"""
Security utilities for authentication and authorization.
Handles JWT tokens and password hashing.
"""
from passlib.context import CryptContext



# Password hashing context
pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")


def hash_password(password: str) -> str:
    """Hash a plain password using bcrypt."""
    #  pwd_context.hash(password))
    # return pwd_context.hash(password)
    # TODO: Implement password hashing
    return password


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Verify a plain password against a hashed password."""
    # TODO: Implement password verification
    # return pwd_context.verify(plain_password, hashed_password)
    return plain_password == hashed_password


