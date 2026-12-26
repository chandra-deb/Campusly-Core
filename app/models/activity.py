"""
Activity model - Main entity for events/activities organized by student organizations.
"""

from datetime import datetime, date, timezone
from typing import TYPE_CHECKING, Optional
from sqlmodel import SQLModel, Field, Relationship, Index, Column, func
from sqlalchemy import Integer, String, ForeignKey, DateTime, Enum as SAEnum, ARRAY, CheckConstraint, text
from sqlalchemy.dialects.postgresql import JSON, JSONB
from app.models.enums import ActivityEntryMode, ActivityStatus, ActivityType, PlatformType

if TYPE_CHECKING:
    from app.models.organization import Organization
    from app.models.user import User
    from app.models.activity_session import ActivitySession
    from app.models.stamp_rule import StampRule
    from app.models.activity_registration import ActivityRegistration
    from app.models.registration_waitlist import RegistrationWaitlist
    from app.models.certificate import Certificate
    from app.models.stamp import Stamp




class Activity(SQLModel, table=True):
    """
    Activity/Event organized by a student organization.
    Can be multi-day with sessions, attendance tracking, and stamps.
    """
    __tablename__ = "activities" # type: ignore
    __table_args__ = (
        Index("idx_activities_status_start", "status", "start_date"),
        Index(
            "idx_activities_parent_id",
            "parent_activity_id",
            postgresql_where=text("parent_activity_id IS NOT NULL"),
        ),
        CheckConstraint("entry_mode IN ('REGISTERED', 'WALK_IN')", name="ck_activity_entry_mode"),
        CheckConstraint("registration_mode IN ('INDIVIDUAL','TEAM')", name="ck_activity_registration_mode"),
        CheckConstraint("(registration_mode = 'INDIVIDUAL' AND team_size_min IS NULL AND team_size_max IS NULL AND max_teams IS NULL AND max_waitlisted_teams IS NULL AND team_grace_seconds IS NULL AND team_boundary_resolved_at IS NULL AND team_boundary_effective_at IS NULL) OR (registration_mode = 'TEAM' AND team_size_min > 0 AND team_size_min IS NOT NULL AND team_size_max >= team_size_min AND team_size_max IS NOT NULL AND team_grace_seconds > 0 AND team_grace_seconds IS NOT NULL AND max_participants IS NULL AND waitlist_max IS NULL)", name="ck_activity_team_settings"),
        CheckConstraint("(max_teams IS NULL OR max_teams > 0) AND (max_waitlisted_teams IS NULL OR (max_waitlisted_teams > 0 AND has_waitlist))", name="ck_activity_team_capacity"),
        CheckConstraint("parent_activity_id IS NULL OR parent_activity_id <> id", name="ck_activity_not_self_parent"),
        CheckConstraint("role_label IS NULL OR char_length(btrim(role_label)) BETWEEN 1 AND 60", name="ck_activity_role_label_nonblank"),
        CheckConstraint("parent_activity_id IS NULL OR role_label IS NOT NULL", name="ck_activity_child_has_role_label"),
    )
    
    # Primary Key
    id: int | None = Field(default=None, primary_key=True)

    # Related Activities / Multi-Role Cluster (flat max depth = 1)
    parent_activity_id: Optional[int] = Field(
        default=None,
        sa_column=Column(
            Integer,
            ForeignKey("activities.id", ondelete="RESTRICT"),
            nullable=True,
        ),
    )
    role_label: Optional[str] = Field(
        default=None,
        sa_column=Column(String(60), nullable=True),
    )

    
    # Foreign Keys
    org_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("organizations.id", ondelete="RESTRICT"),
            index=True,
            nullable=False
        )
    )
    created_by: str = Field(
        sa_column=Column(
            String,
            ForeignKey("users.id", ondelete="RESTRICT"),
            index=True,
            nullable=False
        )
    )
    
    # Activity Info
    title: str = Field(max_length=255)
    description: Optional[str] = Field(default=None)
    category: Optional[str] = Field(default=None, max_length=100)  # e.g., "Technology", "Business"
    type: ActivityType = Field(sa_column_kwargs={"nullable": False})
    
    # Capacity & Waitlist
    entry_mode: ActivityEntryMode = Field(
        default=ActivityEntryMode.REGISTERED,
        sa_column=Column(String(10), nullable=False, server_default="REGISTERED"),
    )
    registration_mode: str = Field(default="INDIVIDUAL", sa_column=Column(String(10), nullable=False, server_default="INDIVIDUAL"))
    team_size_min: Optional[int] = None
    team_size_max: Optional[int] = None
    max_teams: Optional[int] = None
    max_waitlisted_teams: Optional[int] = None
    team_grace_seconds: Optional[int] = None
    team_boundary_resolved_at: Optional[datetime] = Field(default=None, sa_column=Column(DateTime(timezone=True)))
    team_boundary_effective_at: Optional[datetime] = Field(default=None, sa_column=Column(DateTime(timezone=True)))
    max_participants: Optional[int] = Field(default=None)  # NULL = unlimited
    has_waitlist: bool = Field(default=False)
    waitlist_max: Optional[int] = Field(default=None)  # NULL = unlimited waitlist
    
    # Questionnaire & Approvals
    requires_approval: bool = Field(default=False)
    questionnaire_schema: dict = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    
    # Reviewers List (Emails of trainers/delegates who can review applications)
    reviewer_emails: list[str] = Field(
        default_factory=list, 
        sa_column=Column(ARRAY(String), nullable=False, server_default="{}")
    )
    
    # Registration Period
    registration_open: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True)
    )
    registration_close: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True)
    )
    
    # Activity Period
    start_date: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), index=True, nullable=True)
    )
    end_date: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True)
    )
    
    # Status
    status: ActivityStatus = Field(
        default=ActivityStatus.DRAFT,
        index=True,
        sa_column_kwargs={"nullable": False}
    )
    
    # Timestamps
    created_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), server_default=func.now()),
        default_factory=lambda: datetime.now(timezone.utc)
    )
    updated_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), server_default=func.now()),
        default_factory=lambda: datetime.now(timezone.utc)
    )
    published_at: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True)
    )
    
    # Priority Registration
    # JSON array of department strings that get priority in registration
    # Empty list = normal FCFS (first-come-first-served)
    # Example: ["AI", "CST", "IT"] - these departments rank higher at registration close
    # Competition Rules
    # If set, students must have a linked profile for this platform to register.
    required_platform_for_competition: Optional[PlatformType] = Field(
        default=None,
        sa_column=Column(SAEnum(PlatformType), nullable=True),
        description="Optional required platform (e.g., HACKERRANK) for competition activities"
    )

    priority_departments: list[str] = Field(
        default_factory=list,
        sa_column=Column(JSON, nullable=False, server_default="[]")
    )
    
    # Member Invite Link
    # Secret token for org members to get priority registration (+1000 priority boost)
    # Generated by president, used by org members only
    member_invite_token: Optional[str] = Field(
        default=None,
        max_length=64,
        description="Secret token for org member priority registration"
    )
    member_invite_created_at: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
        description="When the member invite token was generated"
    )
    
    # Deferred priority allocation
    priority_academic_levels: list[str] = Field(
        default_factory=list,
        sa_column=Column(JSON, nullable=False, server_default="[]"),
    )
    priority_finalized_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True),
    )

    @property
    def is_priority_activity(self) -> bool:
        return bool(self.priority_departments or self.priority_academic_levels)

    @property
    def org_name(self) -> Optional[str]:
        """Organization name when the relationship has been eager-loaded."""
        from sqlalchemy import inspect as sa_inspect
        if "organization" in sa_inspect(self).unloaded:
            return None
        return self.organization.name if self.organization else None

    # Relationships
    organization: Optional["Organization"] = Relationship(back_populates="activities")
    creator: Optional["User"] = Relationship(back_populates="created_activities")
    sessions: list["ActivitySession"] = Relationship(back_populates="activity")
    stamp_rules: list["StampRule"] = Relationship(back_populates="activity")
    registrations: list["ActivityRegistration"] = Relationship(back_populates="activity")
    waitlist_entries: list["RegistrationWaitlist"] = Relationship(back_populates="activity")
    certificates: list["Certificate"] = Relationship(back_populates="activity")
    stamps: list["Stamp"] = Relationship(back_populates="activity")
    
    def __repr__(self) -> str:
        return f"<Activity(id={self.id}, title={self.title}, status={self.status})>"
