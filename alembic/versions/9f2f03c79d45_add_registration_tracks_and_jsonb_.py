"""add registration tracks and jsonb questionnaire support

Revision ID: 9f2f03c79d45
Revises: c5e03ff420fe
Create Date: 2026-03-31 11:30:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = "9f2f03c79d45"
down_revision: Union[str, Sequence[str], None] = "c5e03ff420fe"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    # ---------------------------------------------------------------------
    # 1) Extend registration status enum for approval workflow
    # ---------------------------------------------------------------------
    op.execute("ALTER TYPE registrationstatus ADD VALUE IF NOT EXISTS 'PENDING_APPROVAL'")
    op.execute("ALTER TYPE registrationstatus ADD VALUE IF NOT EXISTS 'REJECTED'")

    # ---------------------------------------------------------------------
    # 2) Create registration_tracks table
    # ---------------------------------------------------------------------
    op.create_table(
        "registration_tracks",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("activity_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("description", sa.String(length=1000), nullable=True),
        sa.Column("display_order", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("requires_approval", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("max_participants", sa.Integer(), nullable=True),
        sa.Column("has_waitlist", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("waitlist_max", sa.Integer(), nullable=True),
        sa.Column(
            "questionnaire_schema",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.ForeignKeyConstraint(["activity_id"], ["activities.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("activity_id", "name", name="uq_registration_tracks_activity_name"),
    )
    op.create_index("ix_registration_tracks_activity_id", "registration_tracks", ["activity_id"], unique=False)
    op.create_index("idx_registration_tracks_activity_order", "registration_tracks", ["activity_id", "display_order"], unique=False)
    op.create_index("idx_registration_tracks_activity_active", "registration_tracks", ["activity_id", "is_active"], unique=False)

    # ---------------------------------------------------------------------
    # 3) Add columns to activity_registrations and registration_waitlist
    # ---------------------------------------------------------------------
    op.add_column("activity_registrations", sa.Column("track_id", sa.Integer(), nullable=True))
    op.add_column(
        "activity_registrations",
        sa.Column("questionnaire_answers", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column("activity_registrations", sa.Column("questionnaire_submitted_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("activity_registrations", sa.Column("questionnaire_updated_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("activity_registrations", sa.Column("reviewed_by", sa.String(), nullable=True))
    op.add_column("activity_registrations", sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("activity_registrations", sa.Column("review_note", sa.String(length=1000), nullable=True))

    op.add_column("registration_waitlist", sa.Column("track_id", sa.Integer(), nullable=True))

    op.create_foreign_key(
        "fk_activity_registrations_track_id",
        "activity_registrations",
        "registration_tracks",
        ["track_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_foreign_key(
        "fk_registration_waitlist_track_id",
        "registration_waitlist",
        "registration_tracks",
        ["track_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_foreign_key(
        "fk_activity_registrations_reviewed_by",
        "activity_registrations",
        "users",
        ["reviewed_by"],
        ["id"],
        ondelete="SET NULL",
    )

    op.create_index("ix_activity_registrations_track_id", "activity_registrations", ["track_id"], unique=False)
    op.create_index("ix_registration_waitlist_track_id", "registration_waitlist", ["track_id"], unique=False)

    # ---------------------------------------------------------------------
    # 4) Backfill default tracks and map existing rows
    # ---------------------------------------------------------------------
    # Create one default track for each activity.
    op.execute(
        """
        INSERT INTO registration_tracks (
            activity_id,
            name,
            description,
            display_order,
            is_active,
            requires_approval,
            max_participants,
            has_waitlist,
            waitlist_max,
            questionnaire_schema,
            created_at,
            updated_at
        )
        SELECT
            a.id,
            'General',
            'Auto-migrated default track',
            1,
            true,
            false,
            a.max_participants,
            a.has_waitlist,
            a.waitlist_max,
            '{}'::jsonb,
            now(),
            now()
        FROM activities a
        """
    )

    # Backfill registrations.track_id via activity_id -> default track.
    op.execute(
        """
        UPDATE activity_registrations ar
        SET track_id = rt.id
        FROM registration_tracks rt
        WHERE ar.activity_id = rt.activity_id
          AND rt.name = 'General'
        """
    )

    # Backfill waitlist.track_id via activity_id -> default track.
    op.execute(
        """
        UPDATE registration_waitlist rw
        SET track_id = rt.id
        FROM registration_tracks rt
        WHERE rw.activity_id = rt.activity_id
          AND rt.name = 'General'
        """
    )

    # Enforce NOT NULL only after backfill.
    op.alter_column("activity_registrations", "track_id", nullable=False)
    op.alter_column("registration_waitlist", "track_id", nullable=False)

    # ---------------------------------------------------------------------
    # 5) Add performance indexes for track-aware queries
    # ---------------------------------------------------------------------
    op.create_index(
        "idx_registrations_activity_track_status",
        "activity_registrations",
        ["activity_id", "track_id", "status"],
        unique=False,
    )
    op.create_index(
        "idx_registrations_pending_track",
        "activity_registrations",
        ["track_id", "status", "registered_at"],
        unique=False,
    )
    op.create_index(
        "idx_waitlist_activity_track_joined",
        "registration_waitlist",
        ["activity_id", "track_id", "joined_at"],
        unique=False,
    )


def downgrade() -> None:
    """Downgrade schema."""
    # Drop indexes added for track-aware queries.
    op.drop_index("idx_waitlist_activity_track_joined", table_name="registration_waitlist")
    op.drop_index("idx_registrations_pending_track", table_name="activity_registrations")
    op.drop_index("idx_registrations_activity_track_status", table_name="activity_registrations")

    # Drop added indexes for foreign-key columns.
    op.drop_index("ix_registration_waitlist_track_id", table_name="registration_waitlist")
    op.drop_index("ix_activity_registrations_track_id", table_name="activity_registrations")

    # Drop foreign keys.
    op.drop_constraint("fk_activity_registrations_reviewed_by", "activity_registrations", type_="foreignkey")
    op.drop_constraint("fk_registration_waitlist_track_id", "registration_waitlist", type_="foreignkey")
    op.drop_constraint("fk_activity_registrations_track_id", "activity_registrations", type_="foreignkey")

    # Drop columns.
    op.drop_column("registration_waitlist", "track_id")

    op.drop_column("activity_registrations", "review_note")
    op.drop_column("activity_registrations", "reviewed_at")
    op.drop_column("activity_registrations", "reviewed_by")
    op.drop_column("activity_registrations", "questionnaire_updated_at")
    op.drop_column("activity_registrations", "questionnaire_submitted_at")
    op.drop_column("activity_registrations", "questionnaire_answers")
    op.drop_column("activity_registrations", "track_id")

    # Drop registration_tracks table.
    op.drop_index("idx_registration_tracks_activity_active", table_name="registration_tracks")
    op.drop_index("idx_registration_tracks_activity_order", table_name="registration_tracks")
    op.drop_index("ix_registration_tracks_activity_id", table_name="registration_tracks")
    op.drop_table("registration_tracks")

    # NOTE: PostgreSQL enum value removal is non-trivial and unsafe in downgrade.
    # We intentionally keep registrationstatus values PENDING_APPROVAL and REJECTED.
