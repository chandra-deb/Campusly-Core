"""
Database enums for the CAMS application.
These enums define fixed value sets used across multiple models.
"""
from enum import Enum


class UserType(str, Enum):
    """User account types."""
    ADMIN = "ADMIN"
    STUDENT = "STUDENT"


class OrgRole(str, Enum):
    """Organization role types."""
    PRESIDENT = "PRESIDENT"
    VICE_PRESIDENT = "VICE_PRESIDENT"
    MEMBER = "MEMBER"


class ActivityStatus(str, Enum):
    """Activity lifecycle status."""
    DRAFT = "DRAFT"
    PUBLISHED = "PUBLISHED"
    ACTIVE = "ACTIVE"
    COMPLETED = "COMPLETED"
    ARCHIVED = "ARCHIVED"
    CANCELLED = "CANCELLED"


class SessionStatus(str, Enum):
    """Activity session status."""
    SCHEDULED = "SCHEDULED"
    ACTIVE = "ACTIVE"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"


class StampRuleType(str, Enum):
    """Stamp rule issuance types."""
    SESSION_RANGE = "SESSION_RANGE"  # Attend X out of Y sessions in range
    ALL_SESSIONS = "ALL_SESSIONS"    # Must attend all sessions
    PER_SESSION = "PER_SESSION"      # One stamp per session
    MANUAL = "MANUAL"                # Manually issued by president


class RegistrationStatus(str, Enum):
    """Activity registration status."""
    REGISTERED = "REGISTERED"    # Active registration
    WITHDRAWN = "WITHDRAWN"      # Student withdrew
    CANCELLED = "CANCELLED"      # Registration cancelled by admin/president


class WaitlistStatus(str, Enum):
    """Waitlist entry status."""
    WAITING = "WAITING"
    PROMOTED = "PROMOTED"
    EXPIRED = "EXPIRED"
    CANCELLED = "CANCELLED"


class ActivityType(str, Enum):
    """Types of activities."""
    GENERAL = "GENERAL"
    COMPETITION = "COMPETITION"
    WORKSHOP = "WORKSHOP"
    SEMINAR = "SEMINAR"
    VOLUNTEER = "VOLUNTEER"

# create activity category enum
class ActivityCategory(str, Enum):
    """Categories of activities."""
    ACADEMIC = "ACADEMIC"
    CULTURAL = "CULTURAL"
    SPORTS = "SPORTS"
    SOCIAL = "SOCIAL"
    PROFESSIONAL_DEVELOPMENT = "PROFESSIONAL_DEVELOPMENT"
    COMMUNITY_SERVICE = "COMMUNITY_SERVICE"

class CertificateType(str, Enum):
    """Certificate types."""
    PARTICIPATION = "PARTICIPATION"
    COMPLETION = "COMPLETION"
    WINNER = "WINNER"
    SPECIAL = "SPECIAL"


class StampIssueType(str, Enum):
    """How a stamp was issued."""
    AUTO = "AUTO"      # Automatically by system
    MANUAL = "MANUAL"  # Manually by president


class StudentRegistrationStatusForActivity(str, Enum):
    """
    Calculated registration status for a student viewing an activity.
    
    📚 LEARNING NOTE:
    This enum is NOT stored in the database - it's computed on-the-fly
    based on multiple factors (activity state, registration records, 
    waitlist entries, capacity, etc.).
    
    Used to determine what UI action to show the student:
    - PENDING → Registration being processed (show spinner)
    - NOT_REGISTERED → "Register" button
    - REGISTERED → "Withdraw" button
    - WAITLISTED → "Leave Waitlist" button
    - CAPACITY_FULL → "Join Waitlist" button
    - WAITLIST_FULL → Disabled button ("No slots available")
    - REGISTRATION_CLOSED → No action (deadline passed)
    - ACTIVITY_ENDED → No action (activity is over)
    - NOT_AVAILABLE → No action (activity not published)
    - PREVIOUSLY_WITHDRAWN → No action (cannot re-register)
    """
    PENDING = "PENDING"                         # Registration queued in Redis, being processed
    NOT_REGISTERED = "NOT_REGISTERED"           # Seats available, can register
    REGISTERED = "REGISTERED"                   # Student has active registration
    WAITLISTED = "WAITLISTED"                   # Student is on waitlist (WAITING status)
    CAPACITY_FULL = "CAPACITY_FULL"             # Seats full, but waitlist has space
    WAITLIST_FULL = "WAITLIST_FULL"             # Seats full AND waitlist full
    REGISTRATION_CLOSED = "REGISTRATION_CLOSED" # Registration deadline passed
    ACTIVITY_ENDED = "ACTIVITY_ENDED"           # Activity end_date has passed
    NOT_AVAILABLE = "NOT_AVAILABLE"             # Activity not PUBLISHED/ACTIVE
    PREVIOUSLY_WITHDRAWN = "PREVIOUSLY_WITHDRAWN"  # Student withdrew, cannot re-register
