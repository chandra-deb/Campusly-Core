"""Shared major and academic-level deferred allocation.

Revision ID: d41c82f790ab
Revises: a7c3d91e5b20
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "d41c82f790ab"
down_revision = "a7c3d91e5b20"
branch_labels = None
depends_on = None


def upgrade():
    with op.get_context().autocommit_block():
        op.execute("ALTER TYPE registrationstatus ADD VALUE IF NOT EXISTS 'PENDING_PRIORITY'")
        op.execute("ALTER TYPE registrationstatus ADD VALUE IF NOT EXISTS 'NOT_SELECTED'")
    op.add_column("activities", sa.Column(
        "priority_academic_levels", postgresql.JSON(), nullable=False, server_default="[]"))
    op.add_column("activities", sa.Column("priority_finalized_at", sa.DateTime(timezone=True)))
    op.add_column("activity_registrations", sa.Column(
        "is_level_priority", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("activity_registrations", sa.Column("ticket_number", sa.Integer()))
    for name in ("is_priority", "is_level_priority", "used_member_invite"):
        op.add_column("registration_waitlist", sa.Column(
            name, sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("registration_waitlist", sa.Column("ticket_number", sa.Integer()))
    op.add_column("registration_waitlist", sa.Column("allocation_rank", sa.Integer()))
    op.create_index("ix_registration_waitlist_allocation_rank", "registration_waitlist", ["allocation_rank"])


def downgrade():
    # Never silently erase accepted applications or allocation outcomes.
    op.execute("""DO $$ BEGIN
        IF EXISTS (SELECT 1 FROM activity_registrations
                   WHERE status::text IN ('PENDING_PRIORITY', 'NOT_SELECTED')) THEN
            RAISE EXCEPTION 'Reconcile priority applications before downgrading';
        END IF;
    END $$""")
    op.drop_index("ix_registration_waitlist_allocation_rank", table_name="registration_waitlist")
    for name in ("allocation_rank", "ticket_number", "used_member_invite", "is_level_priority", "is_priority"):
        op.drop_column("registration_waitlist", name)
    op.drop_column("activity_registrations", "ticket_number")
    op.drop_column("activity_registrations", "is_level_priority")
    op.drop_column("activities", "priority_finalized_at")
    op.drop_column("activities", "priority_academic_levels")
    # PostgreSQL enum labels remain, consistent with the existing enum migration.
