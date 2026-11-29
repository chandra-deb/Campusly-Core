"""
Database enums for the CAMS application.
These enums define fixed value sets used across multiple models.
"""
from enum import Enum


class RegistrationMode(str, Enum):
    INDIVIDUAL = "INDIVIDUAL"
    TEAM = "TEAM"


class ActivityEntryMode(str, Enum):
    REGISTERED = "REGISTERED"
    WALK_IN = "WALK_IN"


class RegistrationSource(str, Enum):
    REGISTRATION = "REGISTRATION"
    WALK_IN = "WALK_IN"


class GeofenceMode(str, Enum):
    """How a session's check-in geofence is applied."""
    OFF = "OFF"
    ADVISORY = "ADVISORY"       # Evaluate and log, but never block a check-in
    ENFORCED = "ENFORCED"       # Reject a check-in that fails the geofence


class GeofenceResult(str, Enum):
    """Outcome of the geofence evaluation for one check-in."""
    PASS = "PASS"
    OUTSIDE = "OUTSIDE"
    INACCURATE = "INACCURATE"
    MISSING = "MISSING"
    STALE = "STALE"
    OVERRIDE = "OVERRIDE"       # Manual/volunteer override recorded by an operator


class TeamStatus(str, Enum):
    CONFIRMED = "CONFIRMED"
    GRACE = "GRACE"
    WAITLISTED = "WAITLISTED"
    WITHDRAWN = "WITHDRAWN"
    CANCELLED = "CANCELLED"
    EXPIRED = "EXPIRED"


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
    PENDING_PRIORITY = "PENDING_PRIORITY"
    NOT_SELECTED = "NOT_SELECTED"
    PENDING_APPROVAL = "PENDING_APPROVAL" # Questionnaire application submitted, needs review
    REJECTED = "REJECTED"        # Application denied
    WITHDRAWN = "WITHDRAWN"      # Student withdrew
    CANCELLED = "CANCELLED"      # Registration cancelled by admin/president


class WaitlistStatus(str, Enum):
    """Waitlist entry status."""
    WAITING = "WAITING"
    PROMOTED = "PROMOTED"
    EXPIRED = "EXPIRED"
    CANCELLED = "CANCELLED"


class SpecialCheckMethod(str, Enum):
    """
    How a student was marked as SPECIAL for an activity.

    - QR_SCAN:   Volunteer scanned the student's rotating QR code
    - MANUAL:    Volunteer manually marked the student by university ID/name
    """
    QR_SCAN = "QR_SCAN"
    MANUAL = "MANUAL"


class BlockStatus(str, Enum):
    """
    Lifecycle of a single student's block inside an organization.

    ACTIVE  -> block is in force
    EXPIRED -> ended by itself (time reached or activity count consumed)
    LIFTED  -> a president unblocked the student manually
    """
    ACTIVE = "ACTIVE"
    EXPIRED = "EXPIRED"
    LIFTED = "LIFTED"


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


class UserRegistrationState(str, Enum):
    """
    The student's personal registration state for an activity.
    
    📚 LEARNING NOTE:
    This represents the USER's state, independent of activity timing.
    The frontend uses this to determine the primary UI element.
    
    Note: There is no COMPLETED state. "Completed" is derived by frontend
    when user_state == REGISTERED && activity_state == ACTIVITY_ENDED.
    """
    NOT_REGISTERED = "NOT_REGISTERED"           # No registration or waitlist entry
    PENDING_PRIORITY = "PENDING_PRIORITY"
    NOT_SELECTED = "NOT_SELECTED"
    REGISTERED = "REGISTERED"                   # Active registration exists
    PENDING_APPROVAL = "PENDING_APPROVAL"       # Application submitted, waiting for president
    REJECTED = "REJECTED"                       # Application was reviewed and rejected
    WAITLISTED = "WAITLISTED"                   # On waitlist (WAITING status)
    PREVIOUSLY_WITHDRAWN = "PREVIOUSLY_WITHDRAWN"  # Withdrew, cannot re-register
    PREVIOUSLY_LEFT_WAITLIST = "PREVIOUSLY_LEFT_WAITLIST"  # Left waitlist, cannot re-register


class ActivityRegistrationState(str, Enum):
    """
    The activity's registration period state.
    
    📚 LEARNING NOTE:
    This represents the ACTIVITY's state for registration purposes.
    Used for informational display (badges, secondary UI).
    
    STATE MEANINGS:
    - NOT_STARTED: Registration window hasn't opened yet (show "Opens on X")
    - OPEN: Registration is currently accepting students
    - PENDING_APPROVAL: Registration accepts applications (requires approval)
    - CLOSED: Registration window has ended (show "Registration ended")
    - CAPACITY_FULL: Seats full but waitlist available
    - WAITLIST_FULL: Both seats and waitlist are full
    """
    REGISTRATION_NOT_STARTED = "REGISTRATION_NOT_STARTED"  # Registration hasn't opened yet
    REGISTRATION_OPEN = "REGISTRATION_OPEN"                 # Registration period is open
    PENDING_APPROVAL = "PENDING_APPROVAL"                   # Taking applications
    REGISTRATION_CLOSED = "REGISTRATION_CLOSED"             # Registration period has ended
    CAPACITY_FULL = "CAPACITY_FULL"             # No seats, but waitlist available
    WAITLIST_FULL = "WAITLIST_FULL"             # No seats AND waitlist is full
    ACTIVITY_ENDED = "ACTIVITY_ENDED"           # Activity end_date has passed
    NOT_AVAILABLE = "NOT_AVAILABLE"             # Activity not published/active


class AttendanceMode(str, Enum):
    """
    How attendance is verified for a window.
    
    📚 LEARNING NOTE:
    This determines the QR code behavior:
    - STATIC_QR: President shows a single QR on projector/screen
    - VOLUNTEER: Volunteers show rotating QR codes on their phones
    """
    STATIC_QR = "STATIC_QR"     # President shows QR on projector
    VOLUNTEER = "VOLUNTEER"     # Volunteers show rotating QR on their phones


class VerificationMode(str, Enum):
    """
    How a specific attendance check was verified.
    
    📚 LEARNING NOTE:
    Tracks WHO verified the attendance - useful for auditing:
    - SELF_SCAN: Student scanned QR themselves (standard flow)
    - VOLUNTEER_VERIFIED: A volunteer scanned the student
    """
    SELF_SCAN = "SELF_SCAN"                   # Student scanned themselves
    VOLUNTEER_VERIFIED = "VOLUNTEER_VERIFIED"  # Volunteer verified student


class AcademicLevel(str, Enum):
    BACHELOR = "BACHELOR"
    MASTER = "MASTER"
    PHD = "PHD"


class Department(str, Enum):
    """
    University departments.
    
    📚 LEARNING NOTE:
    Using an enum prevents silent mismatches between student departments
    and activity priority_departments. Both must use these exact values.
    
    Add new departments here when the university adds them.
    """
    CST = "CST"
    IET = "IET"
    AI = "AI"
    EIE = "EIE"
    OTHERS = "OTHERS"

class PlatformType(str, Enum):
    """
    Supported platforms for competition activities.
    """
    HACKERRANK = "HACKERRANK"
    LEETCODE = "LEETCODE"
    CODEFORCES = "CODEFORCES"
    CODECHEF = "CODECHEF"
    CUSTOM = "CUSTOM"

