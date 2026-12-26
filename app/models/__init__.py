"""
Models package - exports all database models.
Import models from here to ensure proper initialization order.
"""
# Enums (imported first - no dependencies)
from app.models.enums import (
    UserType,
    OrgRole,
    ActivityStatus,
    SessionStatus,
    StampRuleType,
    RegistrationStatus,
    WaitlistStatus,
    ActivityType,
    CertificateType,
    StampIssueType,
    UserRegistrationState,
    ActivityRegistrationState,
    AttendanceMode,
    VerificationMode,
    SpecialCheckMethod,
    BlockStatus,
)

# Base models (minimal dependencies)
from app.models.user import User
from app.models.organization import Organization

# Dependent models (require User/Organization)
from app.models.student import Student
from app.models.organization_role import OrganizationRole
from app.models.organization_power_grant import OrganizationPowerGrant

# Activity models
from app.models.activity import Activity
from app.models.activity_session import ActivitySession
from app.models.activity_session_role import ActivitySessionRole
from app.models.stamp_rule import StampRule

# Attendance models
from app.models.attendance_window import AttendanceWindow
from app.models.attendance_check import AttendanceCheck

# Volunteer models
from app.models.session_volunteer import SessionVolunteer
from app.models.volunteer_scan_log import VolunteerScanLog

# Special student check models
from app.models.special_check_window import SpecialCheckWindow
from app.models.special_qr_key import SpecialQrKey
from app.models.special_check import SpecialCheck

# Registration models
from app.models.competition import CompetitionProfile, CompetitionResult

from app.models.activity_registration import ActivityRegistration
from app.models.registration_waitlist import RegistrationWaitlist

# Block models (depend on Organization, Student, Activity)
from app.models.block import BlockBatch, StudentBlock, BlockBatchActivityServe

# Achievement models
from app.models.stamp import Stamp
from app.models.certificate import Certificate
from app.models.writing import (
    Post, PostActivity, PostLike, PostRead, Comment, Collection,
    CollectionPost, Report, AdminAuditLog,
)
from app.models.messaging import (
    AIApprovalReceipt,
    AILeaderNotification,
    AIPersonalDm,
    MessagingGroup,
    MessagingGroupActivity,
    MessagingGroupInvite,
    MessagingGroupInviteRedemption,
)
from app.models.scheduled_action import (
    ScheduledAction,
    ScheduledActionEvent,
)


__all__ = [
    # Enums
    "UserType",
    "OrgRole",
    "ActivityStatus",
    "SessionStatus",
    "StampRuleType",
    "RegistrationStatus",
    "WaitlistStatus",
    "ActivityType",
    "CertificateType",
    "StampIssueType",
    "UserRegistrationState",
    "ActivityRegistrationState",
    "AttendanceMode",
    "VerificationMode",
    "SpecialCheckMethod",
    "BlockStatus",
    # Base models
    "User",
    "Organization",
    # Dependent models
    "Student",
    "OrganizationRole",
    "OrganizationPowerGrant",
    # Activity models
    "Activity",
    "ActivitySession",
    "ActivitySessionRole",
    "StampRule",
    # Attendance models
    "AttendanceWindow",
    "AttendanceCheck",
    # Volunteer models
    "SessionVolunteer",
    "VolunteerScanLog",
    # Special student check models
    "SpecialCheckWindow",
    "SpecialQrKey",
    "SpecialCheck",
    # Registration models
    "ActivityRegistration",
    "RegistrationWaitlist",
    # Block models
    "BlockBatch",
    "StudentBlock",
    "BlockBatchActivityServe",
    # Achievement models
    "Stamp",
    "Certificate",
    "Post", "PostActivity", "PostLike", "PostRead", "Comment", "Collection",
    "CollectionPost", "Report", "AdminAuditLog",
    "MessagingGroup",
    "MessagingGroupActivity",
    "MessagingGroupInvite",
    "MessagingGroupInviteRedemption",
    "AILeaderNotification",
    "AIPersonalDm",
    "AIApprovalReceipt",
    "ScheduledAction",
    "ScheduledActionEvent",
]

from app.models.team_registration import (
    ActivityTeam, ActivityTeamMembership, TeamRegistrationEvent, TeamRegistrationRequest,
)
from app.models import team_constraints  # install deferred PostgreSQL invariants
from app.models import related_activity_constraints  # install related-activity DB invariants
