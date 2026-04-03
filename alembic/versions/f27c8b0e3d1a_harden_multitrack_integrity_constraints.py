"""harden multitrack integrity constraints

Revision ID: f27c8b0e3d1a
Revises: b4f95a2d1c7e
Create Date: 2026-04-03 00:00:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "f27c8b0e3d1a"
down_revision: Union[str, Sequence[str], None] = "b4f95a2d1c7e"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    # Ensure each activity has at least one track for canonical repair mapping.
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
            team_mode_enabled,
            team_size_min,
            team_size_max,
            team_questions_schema,
            member_questions_schema,
            created_at,
            updated_at
        )
        SELECT
            a.id,
            'General',
            'Auto-created for multitrack integrity hardening',
            1,
            true,
            false,
            a.max_participants,
            a.has_waitlist,
            a.waitlist_max,
            '{}'::jsonb,
            false,
            NULL,
            NULL,
            '{}'::jsonb,
            '{}'::jsonb,
            now(),
            now()
        FROM activities a
        WHERE NOT EXISTS (
            SELECT 1 FROM registration_tracks rt WHERE rt.activity_id = a.id
        )
        """
    )

    # Repair registrations with mismatched (activity_id, track_id) references.
    op.execute(
        """
        WITH canonical_track AS (
            SELECT DISTINCT ON (activity_id)
                activity_id,
                id AS canonical_track_id
            FROM registration_tracks
            ORDER BY
                activity_id,
                CASE WHEN name = 'General' THEN 0 ELSE 1 END,
                display_order,
                id
        ),
        mismatched AS (
            SELECT
                ar.id,
                ct.canonical_track_id
            FROM activity_registrations ar
            LEFT JOIN registration_tracks rt ON rt.id = ar.track_id
            JOIN canonical_track ct ON ct.activity_id = ar.activity_id
            WHERE rt.id IS NULL OR rt.activity_id <> ar.activity_id
        )
        UPDATE activity_registrations ar
        SET track_id = mismatched.canonical_track_id
        FROM mismatched
        WHERE ar.id = mismatched.id
        """
    )

    # Repair waitlist entries with mismatched (activity_id, track_id) references.
    op.execute(
        """
        WITH canonical_track AS (
            SELECT DISTINCT ON (activity_id)
                activity_id,
                id AS canonical_track_id
            FROM registration_tracks
            ORDER BY
                activity_id,
                CASE WHEN name = 'General' THEN 0 ELSE 1 END,
                display_order,
                id
        ),
        mismatched AS (
            SELECT
                rw.id,
                ct.canonical_track_id
            FROM registration_waitlist rw
            LEFT JOIN registration_tracks rt ON rt.id = rw.track_id
            JOIN canonical_track ct ON ct.activity_id = rw.activity_id
            WHERE rt.id IS NULL OR rt.activity_id <> rw.activity_id
        )
        UPDATE registration_waitlist rw
        SET track_id = mismatched.canonical_track_id
        FROM mismatched
        WHERE rw.id = mismatched.id
        """
    )

    # Repair teams with mismatched (activity_id, track_id) references.
    op.execute(
        """
        WITH canonical_track AS (
            SELECT DISTINCT ON (activity_id)
                activity_id,
                id AS canonical_track_id
            FROM registration_tracks
            ORDER BY
                activity_id,
                CASE WHEN name = 'General' THEN 0 ELSE 1 END,
                display_order,
                id
        ),
        mismatched AS (
            SELECT
                t.id,
                ct.canonical_track_id
            FROM teams t
            LEFT JOIN registration_tracks rt ON rt.id = t.track_id
            JOIN canonical_track ct ON ct.activity_id = t.activity_id
            WHERE rt.id IS NULL OR rt.activity_id <> t.activity_id
        )
        UPDATE teams t
        SET track_id = mismatched.canonical_track_id
        FROM mismatched
        WHERE t.id = mismatched.id
        """
    )

    # If teams already exist on a track, ensure track is team-enabled and has valid team bounds.
    op.execute(
        """
        UPDATE registration_tracks rt
        SET
            team_mode_enabled = true,
            updated_at = now()
        WHERE EXISTS (
            SELECT 1 FROM teams t WHERE t.track_id = rt.id
        )
        AND rt.team_mode_enabled = false
        """
    )

    # Normalize track policy fields so new check constraints can be applied.
    op.execute(
        """
        UPDATE registration_tracks
        SET max_participants = NULL,
            updated_at = now()
        WHERE max_participants IS NOT NULL AND max_participants < 1
        """
    )
    op.execute(
        """
        UPDATE registration_tracks
        SET waitlist_max = NULL,
            updated_at = now()
        WHERE has_waitlist = false AND waitlist_max IS NOT NULL
        """
    )
    op.execute(
        """
        UPDATE registration_tracks
        SET waitlist_max = 1,
            updated_at = now()
        WHERE has_waitlist = true AND waitlist_max IS NOT NULL AND waitlist_max < 1
        """
    )

    op.execute(
        """
        UPDATE registration_tracks
        SET team_size_min = NULL,
            team_size_max = NULL,
            updated_at = now()
        WHERE team_mode_enabled = false
          AND (team_size_min IS NOT NULL OR team_size_max IS NOT NULL)
        """
    )
    op.execute(
        """
        UPDATE registration_tracks
        SET
            team_size_min = COALESCE(team_size_min, 2),
            team_size_max = COALESCE(team_size_max, GREATEST(2, COALESCE(team_size_min, 2))),
            updated_at = now()
        WHERE team_mode_enabled = true
        """
    )
    op.execute(
        """
        UPDATE registration_tracks
        SET
            team_size_min = GREATEST(team_size_min, 2),
            updated_at = now()
        WHERE team_mode_enabled = true
        """
    )
    op.execute(
        """
        UPDATE registration_tracks
        SET
            team_size_max = GREATEST(team_size_max, team_size_min),
            updated_at = now()
        WHERE team_mode_enabled = true
        """
    )

    op.create_unique_constraint(
        "uq_registration_tracks_activity_id_id",
        "registration_tracks",
        ["activity_id", "id"],
    )

    op.create_check_constraint(
        "ck_registration_tracks_max_participants_positive",
        "registration_tracks",
        "max_participants IS NULL OR max_participants >= 1",
    )
    op.create_check_constraint(
        "ck_registration_tracks_waitlist_max_positive",
        "registration_tracks",
        "waitlist_max IS NULL OR waitlist_max >= 1",
    )
    op.create_check_constraint(
        "ck_registration_tracks_waitlist_requires_flag",
        "registration_tracks",
        "has_waitlist OR waitlist_max IS NULL",
    )
    op.create_check_constraint(
        "ck_registration_tracks_team_bounds",
        "registration_tracks",
        """
        (team_mode_enabled = false AND team_size_min IS NULL AND team_size_max IS NULL)
        OR
        (
            team_mode_enabled = true
            AND team_size_min IS NOT NULL
            AND team_size_max IS NOT NULL
            AND team_size_min >= 2
            AND team_size_max >= team_size_min
        )
        """,
    )

    op.create_foreign_key(
        "fk_activity_registrations_activity_track",
        "activity_registrations",
        "registration_tracks",
        ["activity_id", "track_id"],
        ["activity_id", "id"],
        ondelete="RESTRICT",
    )
    op.create_foreign_key(
        "fk_registration_waitlist_activity_track",
        "registration_waitlist",
        "registration_tracks",
        ["activity_id", "track_id"],
        ["activity_id", "id"],
        ondelete="RESTRICT",
    )
    op.create_foreign_key(
        "fk_teams_activity_track",
        "teams",
        "registration_tracks",
        ["activity_id", "track_id"],
        ["activity_id", "id"],
        ondelete="RESTRICT",
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_constraint("fk_teams_activity_track", "teams", type_="foreignkey")
    op.drop_constraint(
        "fk_registration_waitlist_activity_track",
        "registration_waitlist",
        type_="foreignkey",
    )
    op.drop_constraint(
        "fk_activity_registrations_activity_track",
        "activity_registrations",
        type_="foreignkey",
    )

    op.drop_constraint(
        "ck_registration_tracks_team_bounds",
        "registration_tracks",
        type_="check",
    )
    op.drop_constraint(
        "ck_registration_tracks_waitlist_requires_flag",
        "registration_tracks",
        type_="check",
    )
    op.drop_constraint(
        "ck_registration_tracks_waitlist_max_positive",
        "registration_tracks",
        type_="check",
    )
    op.drop_constraint(
        "ck_registration_tracks_max_participants_positive",
        "registration_tracks",
        type_="check",
    )

    op.drop_constraint(
        "uq_registration_tracks_activity_id_id",
        "registration_tracks",
        type_="unique",
    )
