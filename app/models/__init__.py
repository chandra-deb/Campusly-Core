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
    EvaluationJobStatus,
    EvaluationRecommendation,
    WaitlistStatus,
    TeamStatus,
    TeamMemberStatus,
    ActivityType,
    CertificateType,
    StampIssueType,
    UserRegistrationState,
    ActivityRegistrationState,
    AttendanceMode,
    VerificationMode,
    PostType,
    PostStatus,
    ChatProviderType,
    ChatIdentityStatus,
    ChatScopeType,
    ChatMembershipStatus,
)

# Base models (minimal dependencies)
from app.models.user import User
from app.models.organization import Organization

# Dependent models (require User/Organization)
from app.models.student import Student
from app.models.organization_role import OrganizationRole

# Activity models
from app.models.activity import Activity
from app.models.activity_session import ActivitySession
from app.models.stamp_rule import StampRule

# Attendance models
from app.models.attendance_window import AttendanceWindow
from app.models.attendance_check import AttendanceCheck

# Volunteer models
from app.models.session_volunteer import SessionVolunteer
from app.models.volunteer_scan_log import VolunteerScanLog

# Registration models
from app.models.registration_track import RegistrationTrack
from app.models.activity_registration import ActivityRegistration
from app.models.registration_evaluation import RegistrationEvaluation
from app.models.registration_waitlist import RegistrationWaitlist
from app.models.team import Team, TeamMember
from app.models.post import Post
from app.models.post_activity_tag import PostActivityTag
from app.models.post_comment import PostComment
from app.models.post_like import PostLike
from app.models.post_media_asset import PostMediaAsset
from app.models.media_asset import MediaAsset
from app.models.chat_provider_identity_map import ChatProviderIdentityMap
from app.models.chat_group_map import ChatGroupMap
from app.models.chat_group_membership_state import ChatGroupMembershipState

# Achievement models
from app.models.stamp import Stamp
from app.models.certificate import Certificate


__all__ = [
    # Enums
    "UserType",
    "OrgRole",
    "ActivityStatus",
    "SessionStatus",
    "StampRuleType",
    "RegistrationStatus",
    "EvaluationJobStatus",
    "EvaluationRecommendation",
    "WaitlistStatus",
    "TeamStatus",
    "TeamMemberStatus",
    "ActivityType",
    "CertificateType",
    "StampIssueType",
    "UserRegistrationState",
    "ActivityRegistrationState",
    "AttendanceMode",
    "VerificationMode",
    "PostType",
    "PostStatus",
    "ChatProviderType",
    "ChatIdentityStatus",
    "ChatScopeType",
    "ChatMembershipStatus",
    # Base models
    "User",
    "Organization",
    # Dependent models
    "Student",
    "OrganizationRole",
    # Activity models
    "Activity",
    "ActivitySession",
    "StampRule",
    # Attendance models
    "AttendanceWindow",
    "AttendanceCheck",
    # Volunteer models
    "SessionVolunteer",
    "VolunteerScanLog",
    # Registration models
    "RegistrationTrack",
    "ActivityRegistration",
    "RegistrationEvaluation",
    "RegistrationWaitlist",
    "Team",
    "TeamMember",
    "Post",
    "MediaAsset",
    "PostActivityTag",
    "PostComment",
    "PostLike",
    "PostMediaAsset",
    "ChatProviderIdentityMap",
    "ChatGroupMap",
    "ChatGroupMembershipState",
    # Achievement models
    "Stamp",
    "Certificate",
]
