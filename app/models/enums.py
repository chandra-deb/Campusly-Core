"""
Database enums for the CAMS application.
These enums define fixed value sets used across multiple models.
"""
from enum import Enum


class UserType(str, Enum):
    """User account types."""
    ADMIN = "admin"
    STUDENT = "student"


class OrgRole(str, Enum):
    """Organization role types."""
    PRESIDENT = "president"
    VICE_PRESIDENT = "vice_president"
    MEMBER = "member"


class ActivityStatus(str, Enum):
    """Activity lifecycle status."""
    DRAFT = "draft"
    PUBLISHED = "published"
    ACTIVE = "active"
    COMPLETED = "completed"
    ARCHIVED = "archived"
    CANCELLED = "cancelled"


class SessionStatus(str, Enum):
    """Activity session status."""
    SCHEDULED = "scheduled"
    ACTIVE = "active"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


class StampRuleType(str, Enum):
    """Stamp rule issuance types."""
    SESSION_RANGE = "session_range"  # Attend X out of Y sessions in range
    ALL_SESSIONS = "all_sessions"    # Must attend all sessions
    PER_SESSION = "per_session"      # One stamp per session
    MANUAL = "manual"                # Manually issued by president


class RegistrationStatus(str, Enum):
    """Activity registration status."""
    PENDING = "pending"          # Awaiting confirmation
    CONFIRMED = "confirmed"      # Registration confirmed
    COMPLETED = "completed"      # Activity completed
    CANCELLED = "cancelled"      # Student cancelled/withdrew


class WaitlistStatus(str, Enum):
    """Waitlist entry status."""
    WAITING = "waiting"
    PROMOTED = "promoted"
    EXPIRED = "expired"
    CANCELLED = "cancelled"


class ActivityType(str, Enum):
    """Types of activities."""
    GENERAL = "general"
    COMPETITION = "competition"
    WORKSHOP = "workshop"
    SEMINAR = "seminar"
    VOLUNTEER = "volunteer"


class CertificateType(str, Enum):
    """Certificate types."""
    PARTICIPATION = "participation"
    COMPLETION = "completion"
    WINNER = "winner"
    SPECIAL = "special"


class StampIssueType(str, Enum):
    """How a stamp was issued."""
    AUTO = "auto"      # Automatically by system
    MANUAL = "manual"  # Manually by president
