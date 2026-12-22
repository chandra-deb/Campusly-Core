"""Add AI assistant org/activity bindings and leader notification idempotency table.

Extends `messaging_groups` with nullable/defaulted columns (`org_id`, `assistant_enabled`,
`agent_sub`, `assistant_synced_at`) so existing user-created casual chat groups continue
unchanged. Adds `messaging_group_activities` and `ai_leader_notifications`.

Rollback note: For non-disposable databases, take a pg_dump backup prior to upgrading and
treat schema changes as forward-only; `downgrade()` drops the newly added tables and columns.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "d4f8a1c3e209"
down_revision = "b149c3c131e5"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "messaging_groups",
        sa.Column(
            "org_id",
            sa.Integer(),
            sa.ForeignKey("organizations.id", ondelete="RESTRICT"),
            nullable=True,
        ),
    )
    op.add_column(
        "messaging_groups",
        sa.Column(
            "assistant_enabled",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
    )
    op.add_column(
        "messaging_groups",
        sa.Column("agent_sub", sa.String(length=128), nullable=True),
    )
    op.add_column(
        "messaging_groups",
        sa.Column(
            "assistant_initial_mode",
            sa.String(length=16),
            nullable=False,
            server_default="auto",
        ),
    )
    op.add_column(
        "messaging_groups",
        sa.Column("assistant_last_mode", sa.String(length=16), nullable=True),
    )
    op.add_column(
        "messaging_groups",
        sa.Column(
            "assistant_joined_seq",
            sa.BigInteger(),
            nullable=False,
            server_default=sa.text("0"),
        ),
    )
    op.add_column(
        "messaging_groups",
        sa.Column("assistant_synced_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_check_constraint(
        "ck_mg_assistant_org",
        "messaging_groups",
        "NOT assistant_enabled OR (org_id IS NOT NULL AND agent_sub IS NOT NULL)",
    )
    op.create_check_constraint(
        "ck_mg_assistant_initial_mode",
        "messaging_groups",
        "assistant_initial_mode IN ('auto', 'mention_only', 'off')",
    )
    op.create_check_constraint(
        "ck_mg_assistant_last_mode",
        "messaging_groups",
        "assistant_last_mode IS NULL OR assistant_last_mode IN ('auto', 'mention_only', 'off')",
    )
    op.create_check_constraint(
        "ck_mg_assistant_joined_seq",
        "messaging_groups",
        "assistant_joined_seq >= 0",
    )
    op.create_check_constraint(
        "ck_mg_agent_sub_format",
        "messaging_groups",
        "agent_sub IS NULL OR agent_sub ~ '^[A-Za-z0-9._-]{1,128}$'",
    )
    op.create_index(
        "idx_mg_org_id",
        "messaging_groups",
        ["org_id"],
        unique=False,
        postgresql_where=sa.text("org_id IS NOT NULL"),
    )
    op.create_index(
        "idx_mg_agent_sub",
        "messaging_groups",
        ["agent_sub"],
        unique=False,
        postgresql_where=sa.text("agent_sub IS NOT NULL"),
    )

    op.create_table(
        "messaging_group_activities",
        sa.Column(
            "group_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("messaging_groups.id", ondelete="CASCADE"),
            primary_key=True,
            nullable=False,
        ),
        sa.Column(
            "activity_id",
            sa.Integer(),
            sa.ForeignKey("activities.id", ondelete="CASCADE"),
            primary_key=True,
            nullable=False,
        ),
        sa.Column(
            "linked_by_user_id",
            sa.String(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )
    op.create_index(
        "idx_mga_activity_id",
        "messaging_group_activities",
        ["activity_id"],
        unique=False,
    )

    op.create_table(
        "ai_leader_notifications",
        sa.Column(
            "group_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("messaging_groups.id", ondelete="CASCADE"),
            primary_key=True,
            nullable=False,
        ),
        sa.Column("idempotency_key", sa.String(length=128), primary_key=True, nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("message_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("summary", sa.String(length=500), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "kind IN ('escalation', 'conflict')",
            name="ck_aln_kind",
        ),
    )


def downgrade() -> None:
    op.drop_table("ai_leader_notifications")
    op.drop_index("idx_mga_activity_id", table_name="messaging_group_activities")
    op.drop_table("messaging_group_activities")
    op.drop_index("idx_mg_agent_sub", table_name="messaging_groups")
    op.drop_index("idx_mg_org_id", table_name="messaging_groups")
    op.drop_constraint("ck_mg_agent_sub_format", "messaging_groups", type_="check")
    op.drop_constraint("ck_mg_assistant_joined_seq", "messaging_groups", type_="check")
    op.drop_constraint("ck_mg_assistant_last_mode", "messaging_groups", type_="check")
    op.drop_constraint("ck_mg_assistant_initial_mode", "messaging_groups", type_="check")
    op.drop_constraint("ck_mg_assistant_org", "messaging_groups", type_="check")
    op.drop_column("messaging_groups", "assistant_synced_at")
    op.drop_column("messaging_groups", "assistant_joined_seq")
    op.drop_column("messaging_groups", "assistant_last_mode")
    op.drop_column("messaging_groups", "assistant_initial_mode")
    op.drop_column("messaging_groups", "agent_sub")
    op.drop_column("messaging_groups", "assistant_enabled")
    op.drop_column("messaging_groups", "org_id")
