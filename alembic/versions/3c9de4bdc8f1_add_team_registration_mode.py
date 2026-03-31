"""add team registration mode support

Revision ID: 3c9de4bdc8f1
Revises: 9f2f03c79d45
Create Date: 2026-03-31 16:10:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = "3c9de4bdc8f1"
down_revision: Union[str, Sequence[str], None] = "9f2f03c79d45"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    # ------------------------------------------------------------------
    # 1) Extend registration_tracks with team-mode configuration
    # ------------------------------------------------------------------
    op.add_column(
        "registration_tracks",
        sa.Column("team_mode_enabled", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )
    op.add_column(
        "registration_tracks",
        sa.Column("team_size_min", sa.Integer(), nullable=True),
    )
    op.add_column(
        "registration_tracks",
        sa.Column("team_size_max", sa.Integer(), nullable=True),
    )
    op.add_column(
        "registration_tracks",
        sa.Column(
            "team_questions_schema",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
    )
    op.add_column(
        "registration_tracks",
        sa.Column(
            "member_questions_schema",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
    )

    # ------------------------------------------------------------------
    # 2) Create teams table
    # ------------------------------------------------------------------
    op.create_table(
        "teams",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("activity_id", sa.Integer(), nullable=False),
        sa.Column("track_id", sa.Integer(), nullable=False),
        sa.Column("leader_student_id", sa.Integer(), nullable=False),
        sa.Column("team_name", sa.String(length=120), nullable=False),
        sa.Column("join_token", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=40), nullable=False, server_default=sa.text("'FORMING'")),
        sa.Column("team_answers", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("team_answers_submitted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reviewed_by", sa.String(), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("review_note", sa.String(length=1000), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.ForeignKeyConstraint(["activity_id"], ["activities.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["track_id"], ["registration_tracks.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["leader_student_id"], ["students.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["reviewed_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("join_token", name="uq_teams_join_token"),
    )

    op.create_index("ix_teams_activity_id", "teams", ["activity_id"], unique=False)
    op.create_index("ix_teams_track_id", "teams", ["track_id"], unique=False)
    op.create_index("ix_teams_leader_student_id", "teams", ["leader_student_id"], unique=False)
    op.create_index("ix_teams_status", "teams", ["status"], unique=False)
    op.create_index(
        "idx_teams_activity_track_status",
        "teams",
        ["activity_id", "track_id", "status"],
        unique=False,
    )
    op.create_index(
        "idx_teams_leader_status",
        "teams",
        ["leader_student_id", "status"],
        unique=False,
    )

    # ------------------------------------------------------------------
    # 3) Create team_members table
    # ------------------------------------------------------------------
    op.create_table(
        "team_members",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("team_id", sa.Integer(), nullable=False),
        sa.Column("student_id", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=40), nullable=False, server_default=sa.text("'COMPLETED'")),
        sa.Column("answers", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("answers_submitted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("joined_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.ForeignKeyConstraint(["team_id"], ["teams.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["student_id"], ["students.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("team_id", "student_id", name="uq_team_members_team_student"),
    )

    op.create_index("ix_team_members_team_id", "team_members", ["team_id"], unique=False)
    op.create_index("ix_team_members_student_id", "team_members", ["student_id"], unique=False)
    op.create_index("ix_team_members_status", "team_members", ["status"], unique=False)
    op.create_index(
        "idx_team_members_team_status",
        "team_members",
        ["team_id", "status"],
        unique=False,
    )
    op.create_index(
        "idx_team_members_student_status",
        "team_members",
        ["student_id", "status"],
        unique=False,
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index("idx_team_members_student_status", table_name="team_members")
    op.drop_index("idx_team_members_team_status", table_name="team_members")
    op.drop_index("ix_team_members_status", table_name="team_members")
    op.drop_index("ix_team_members_student_id", table_name="team_members")
    op.drop_index("ix_team_members_team_id", table_name="team_members")
    op.drop_table("team_members")

    op.drop_index("idx_teams_leader_status", table_name="teams")
    op.drop_index("idx_teams_activity_track_status", table_name="teams")
    op.drop_index("ix_teams_status", table_name="teams")
    op.drop_index("ix_teams_leader_student_id", table_name="teams")
    op.drop_index("ix_teams_track_id", table_name="teams")
    op.drop_index("ix_teams_activity_id", table_name="teams")
    op.drop_table("teams")

    op.drop_column("registration_tracks", "member_questions_schema")
    op.drop_column("registration_tracks", "team_questions_schema")
    op.drop_column("registration_tracks", "team_size_max")
    op.drop_column("registration_tracks", "team_size_min")
    op.drop_column("registration_tracks", "team_mode_enabled")
