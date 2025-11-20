"""
Database enums for the CAMS application.
These enums define fixed value sets used across multiple models.
"""
from enum import Enum


class UserType(str, Enum):
    """User account types."""
    ADMIN = "admin"
    STUDENT = "student"

