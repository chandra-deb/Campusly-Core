"""Durable team state. All changes serialize on the parent activity row."""
from datetime import datetime, timezone
from typing import Optional
from sqlalchemy import (Column, DateTime, ForeignKey, ForeignKeyConstraint, Index,
                        Integer, BigInteger, String, CheckConstraint, UniqueConstraint, Sequence, text)
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import SQLModel, Field


def utcnow():
    return datetime.now(timezone.utc)


waitlist_sequence = Sequence("team_waitlist_sequence", metadata=SQLModel.metadata)
event_sequence = Sequence("team_registration_event_sequence", metadata=SQLModel.metadata)
ACTIVE_TEAM_STATUSES = ("CONFIRMED", "GRACE", "WAITLISTED")
CONFIRMED_TEAM_STATUSES = ("CONFIRMED", "GRACE")


class ActivityTeam(SQLModel, table=True):
    __tablename__ = "activity_teams"
    __table_args__ = (
        UniqueConstraint("id", "activity_id", name="uq_team_id_activity"),
        UniqueConstraint("activity_id", "waitlist_sequence", name="uq_team_queue_sequence"),
        CheckConstraint("status IN ('CONFIRMED','GRACE','WAITLISTED','WITHDRAWN','CANCELLED','EXPIRED')", name="ck_team_status"),
        CheckConstraint("version > 0 AND length(btrim(name)) BETWEEN 1 AND 100", name="ck_team_name_version"),
        CheckConstraint("status <> 'WAITLISTED' OR waitlist_sequence IS NOT NULL", name="ck_team_waiting_sequence"),
        CheckConstraint("status <> 'GRACE' OR (grace_started_at IS NOT NULL AND grace_expires_at IS NOT NULL AND grace_expires_at > grace_started_at)", name="ck_team_grace"),
        Index("idx_team_activity_status", "activity_id", "status"),
        Index("idx_team_activity_queue", "activity_id", "status", "waitlist_sequence"),
        Index("idx_team_due_grace", "grace_expires_at", postgresql_where=text("status = 'GRACE'")),
    )
    id: Optional[int] = Field(default=None, primary_key=True)
    activity_id: int = Field(foreign_key="activities.id", ondelete="RESTRICT")
    name: str = Field(max_length=100)
    leader_student_id: int = Field(foreign_key="students.id", ondelete="RESTRICT")
    status: str = Field(default="CONFIRMED", max_length=20)
    created_at: datetime = Field(default_factory=utcnow, sa_column=Column(DateTime(timezone=True), nullable=False))
    confirmed_at: Optional[datetime] = Field(default=None, sa_column=Column(DateTime(timezone=True)))
    waitlist_sequence: Optional[int] = Field(default=None, sa_column=Column(Integer))
    waitlisted_at: Optional[datetime] = Field(default=None, sa_column=Column(DateTime(timezone=True)))
    grace_started_at: Optional[datetime] = Field(default=None, sa_column=Column(DateTime(timezone=True)))
    grace_expires_at: Optional[datetime] = Field(default=None, sa_column=Column(DateTime(timezone=True)))
    ended_at: Optional[datetime] = Field(default=None, sa_column=Column(DateTime(timezone=True)))
    end_reason: Optional[str] = None
    minimum_size_waiver_event_id: Optional[str] = Field(default=None, sa_column=Column(String, ForeignKey("team_registration_events.id", name="fk_team_waiver_event", use_alter=True, ondelete="RESTRICT")))
    version: int = Field(default=1)


class ActivityTeamMembership(SQLModel, table=True):
    __tablename__ = "activity_team_memberships"
    __table_args__ = (
        ForeignKeyConstraint(["team_id", "activity_id"], ["activity_teams.id", "activity_teams.activity_id"], name="fk_membership_team_activity", ondelete="RESTRICT"),
        Index("uq_active_team_student", "activity_id", "student_id", unique=True, postgresql_where=text("left_at IS NULL")),
        Index("idx_team_memberships_team", "team_id", "left_at"),
        CheckConstraint("left_at IS NULL OR left_at >= joined_at", name="ck_membership_dates"),
        CheckConstraint("(left_at IS NULL AND departure_kind IS NULL) OR (left_at IS NOT NULL AND departure_kind IS NOT NULL)", name="ck_membership_departure"),
    )
    id: Optional[int] = Field(default=None, primary_key=True)
    activity_id: int = Field(foreign_key="activities.id", ondelete="RESTRICT")
    team_id: int
    student_id: int = Field(foreign_key="students.id", ondelete="RESTRICT")
    joined_at: datetime = Field(default_factory=utcnow, sa_column=Column(DateTime(timezone=True), nullable=False))
    left_at: Optional[datetime] = Field(default=None, sa_column=Column(DateTime(timezone=True)))
    departure_kind: Optional[str] = None
    added_by_user_id: Optional[str] = Field(default=None, foreign_key="users.id", ondelete="SET NULL")
    removed_by_user_id: Optional[str] = Field(default=None, foreign_key="users.id", ondelete="SET NULL")


class TeamRegistrationEvent(SQLModel, table=True):
    __tablename__ = "team_registration_events"
    __table_args__ = (
        ForeignKeyConstraint(["team_id", "activity_id"], ["activity_teams.id", "activity_teams.activity_id"], name="fk_event_team_activity", ondelete="RESTRICT"),
        CheckConstraint("NOT is_administrative_override OR length(btrim(reason, E' \\t\\n\\r')) > 0 AND reason IS NOT NULL", name="ck_team_event_admin_reason"),
        Index("idx_team_events_activity_team", "activity_id", "team_id", "recorded_at"),
        Index("idx_team_events_activity_sequence", "activity_id", "event_sequence"),
        UniqueConstraint("event_sequence", name="uq_team_event_sequence"),
    )
    event_sequence: Optional[int] = Field(default=None, sa_column=Column(
        BigInteger, event_sequence, server_default=text("nextval('team_registration_event_sequence'::regclass)"), nullable=False))
    id: str = Field(primary_key=True)
    activity_id: int = Field(foreign_key="activities.id", ondelete="RESTRICT")
    team_id: Optional[int] = None
    event_type: str
    actor_user_id: Optional[str] = Field(default=None, foreign_key="users.id", ondelete="SET NULL")
    actor_snapshot: dict = Field(sa_column=Column(JSONB, nullable=False))
    affected_student_ids: list[int] = Field(default_factory=list, sa_column=Column(JSONB, nullable=False))
    before_state: dict = Field(sa_column=Column(JSONB, nullable=False))
    after_state: dict = Field(sa_column=Column(JSONB, nullable=False))
    reason: Optional[str] = None
    effective_at: datetime = Field(sa_column=Column(DateTime(timezone=True), nullable=False))
    recorded_at: datetime = Field(default_factory=utcnow, sa_column=Column(DateTime(timezone=True), nullable=False))
    request_id: Optional[str] = None
    is_administrative_override: bool = False


class TeamRegistrationRequest(SQLModel, table=True):
    __tablename__ = "team_registration_requests"
    __table_args__ = (UniqueConstraint("actor_user_id", "activity_id", "idempotency_key", name="uq_team_request_key"),)
    id: Optional[int] = Field(default=None, primary_key=True)
    actor_user_id: str = Field(foreign_key="users.id", ondelete="RESTRICT")
    activity_id: int = Field(foreign_key="activities.id", ondelete="RESTRICT")
    idempotency_key: str = Field(max_length=200)
    request_hash: str = Field(max_length=64)
    response: dict = Field(sa_column=Column(JSONB, nullable=False))
    created_at: datetime = Field(default_factory=utcnow, sa_column=Column(DateTime(timezone=True), nullable=False))
