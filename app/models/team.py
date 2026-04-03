"""Team registration models for team-enabled registration tracks."""

from datetime import datetime, timezone
from typing import TYPE_CHECKING, Optional

from sqlmodel import SQLModel, Field, Relationship, Column, Index, UniqueConstraint, func
from sqlalchemy import Integer, DateTime, String, ForeignKey, ForeignKeyConstraint
from sqlalchemy.dialects.postgresql import JSONB

from app.models.enums import TeamStatus, TeamMemberStatus


if TYPE_CHECKING:
    from app.models.activity import Activity
    from app.models.registration_track import RegistrationTrack
    from app.models.student import Student
    from app.models.user import User


class Team(SQLModel, table=True):
    """Team aggregate for team-mode registration tracks."""

    __tablename__ = "teams"  # type: ignore
    __table_args__ = (
        ForeignKeyConstraint(
            ["activity_id", "track_id"],
            ["registration_tracks.activity_id", "registration_tracks.id"],
            name="fk_teams_activity_track",
            ondelete="RESTRICT",
        ),
        Index("idx_teams_activity_track_status", "activity_id", "track_id", "status"),
        Index("idx_teams_leader_status", "leader_student_id", "status"),
        UniqueConstraint("join_token", name="uq_teams_join_token"),
    )

    id: Optional[int] = Field(default=None, primary_key=True)

    activity_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("activities.id", ondelete="RESTRICT"),
            index=True,
            nullable=False,
        )
    )
    track_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("registration_tracks.id", ondelete="RESTRICT"),
            index=True,
            nullable=False,
        )
    )
    leader_student_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("students.id", ondelete="CASCADE"),
            index=True,
            nullable=False,
        )
    )

    team_name: str = Field(min_length=2, max_length=120)
    join_token: str = Field(max_length=64)
    status: TeamStatus = Field(
        default=TeamStatus.FORMING,
        sa_column=Column(String(length=40), nullable=False, index=True),
    )

    # Leader-owned answers for team-level questions
    team_answers: Optional[dict] = Field(
        default=None,
        sa_column=Column(JSONB, nullable=True),
    )
    team_answers_submitted_at: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )

    submitted_at: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )

    reviewed_by: Optional[str] = Field(
        default=None,
        sa_column=Column(
            String,
            ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    reviewed_at: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    review_note: Optional[str] = Field(default=None, max_length=1000)

    created_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), server_default=func.now()),
        default_factory=lambda: datetime.now(timezone.utc),
    )
    updated_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), server_default=func.now()),
        default_factory=lambda: datetime.now(timezone.utc),
    )

    activity: Optional["Activity"] = Relationship(back_populates="teams")
    track: Optional["RegistrationTrack"] = Relationship(
        back_populates="teams",
        sa_relationship_kwargs={"foreign_keys": "[Team.track_id]"},
    )
    leader: Optional["Student"] = Relationship(
        back_populates="led_teams",
        sa_relationship_kwargs={
            "foreign_keys": "[Team.leader_student_id]",
        },
    )
    members: list["TeamMember"] = Relationship(back_populates="team")
    reviewed_by_user: Optional["User"] = Relationship(
        sa_relationship_kwargs={
            "foreign_keys": "[Team.reviewed_by]",
            "lazy": "joined",
        }
    )


class TeamMember(SQLModel, table=True):
    """Teammate record with self-owned member questionnaire answers."""

    __tablename__ = "team_members"  # type: ignore
    __table_args__ = (
        UniqueConstraint("team_id", "student_id", name="uq_team_members_team_student"),
        Index("idx_team_members_team_status", "team_id", "status"),
        Index("idx_team_members_student_status", "student_id", "status"),
    )

    id: Optional[int] = Field(default=None, primary_key=True)

    team_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("teams.id", ondelete="CASCADE"),
            index=True,
            nullable=False,
        )
    )
    student_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("students.id", ondelete="CASCADE"),
            index=True,
            nullable=False,
        )
    )

    status: TeamMemberStatus = Field(
        default=TeamMemberStatus.COMPLETED,
        sa_column=Column(String(length=40), nullable=False, index=True),
    )
    answers: Optional[dict] = Field(
        default=None,
        sa_column=Column(JSONB, nullable=True),
    )
    answers_submitted_at: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )

    joined_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), server_default=func.now()),
        default_factory=lambda: datetime.now(timezone.utc),
    )
    updated_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), server_default=func.now()),
        default_factory=lambda: datetime.now(timezone.utc),
    )

    team: Optional["Team"] = Relationship(back_populates="members")
    student: Optional["Student"] = Relationship(back_populates="team_memberships")
