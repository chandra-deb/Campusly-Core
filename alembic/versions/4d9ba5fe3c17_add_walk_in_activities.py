"""Add walk-in activity entry mode and registration source."""

import sqlalchemy as sa
from alembic import op

revision = "4d9ba5fe3c17"
down_revision = "b5e9f2a4c7d1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("activities", sa.Column("entry_mode", sa.String(10), nullable=False, server_default="REGISTERED"))
    op.create_check_constraint("ck_activity_entry_mode", "activities", "entry_mode IN ('REGISTERED', 'WALK_IN')")
    op.add_column("activity_registrations", sa.Column("source", sa.String(12), nullable=False, server_default="REGISTRATION"))
    op.create_check_constraint(
        "ck_activity_registration_source", "activity_registrations", "source IN ('REGISTRATION', 'WALK_IN')"
    )


def downgrade() -> None:
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM activities WHERE entry_mode = 'WALK_IN') THEN
                RAISE EXCEPTION 'Retain walk-in activity and attendance history before downgrading';
            END IF;
        END $$;
    """)
    op.drop_constraint("ck_activity_registration_source", "activity_registrations", type_="check")
    op.drop_column("activity_registrations", "source")
    op.drop_constraint("ck_activity_entry_mode", "activities", type_="check")
    op.drop_column("activities", "entry_mode")
