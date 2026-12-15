"""Add messaging groups, revocable invites, and leased invite redemptions tables."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "c8a3f1e29b40"
down_revision = "4d9ba5fe3c17"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "messaging_groups",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("conversation_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "creator_user_id",
            sa.String(),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("client_key", sa.String(length=64), nullable=False),
        sa.Column("engine_client_key", sa.String(length=128), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("description", sa.String(length=500), nullable=False, server_default=""),
        sa.Column("provision_body", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="provisioning"),
        sa.Column(
            "deleting_by_user_id",
            sa.String(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("creator_user_id", "client_key", name="uq_messaging_groups_creator_client_key"),
        sa.UniqueConstraint("engine_client_key", name="uq_messaging_groups_engine_client_key"),
        sa.UniqueConstraint("conversation_id", name="uq_messaging_groups_conversation_id"),
        sa.CheckConstraint(
            "status IN ('provisioning', 'active', 'deleting', 'deleted')",
            name="ck_mg_status",
        ),
        sa.CheckConstraint(
            "(status = 'provisioning' AND conversation_id IS NULL) "
            "OR (status IN ('active', 'deleting') AND conversation_id IS NOT NULL) "
            "OR (status = 'deleted')",
            name="ck_mg_conv_id_status",
        ),
        sa.CheckConstraint(
            "(status = 'deleted') = (deleted_at IS NOT NULL)",
            name="ck_mg_deleted_at",
        ),
        sa.CheckConstraint("char_length(btrim(name)) >= 1", name="ck_mg_name_nonblank"),
        sa.CheckConstraint("client_key ~ '^[A-Za-z0-9._-]{1,64}$'", name="ck_mg_client_key_format"),
        sa.CheckConstraint(
            "engine_client_key ~ '^[A-Za-z0-9._-]{1,128}$'",
            name="ck_mg_engine_client_key_format",
        ),
    )
    op.create_index(
        "idx_mg_creator_provisioning",
        "messaging_groups",
        ["creator_user_id", "created_at"],
        unique=False,
        postgresql_where=sa.text("status = 'provisioning'"),
    )

    op.create_table(
        "messaging_group_invites",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "group_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("messaging_groups.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("code", sa.String(length=16), nullable=False),
        sa.Column(
            "created_by_user_id",
            sa.String(),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("max_uses", sa.Integer(), nullable=True),
        sa.Column("consumed_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("reserved_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("code", name="uq_mgi_code"),
        sa.CheckConstraint("max_uses IS NULL OR max_uses >= 1", name="ck_mgi_max_uses_positive"),
        sa.CheckConstraint("consumed_count >= 0", name="ck_mgi_consumed_nonnegative"),
        sa.CheckConstraint("reserved_count >= 0", name="ck_mgi_reserved_nonnegative"),
        sa.CheckConstraint(
            "max_uses IS NULL OR consumed_count + reserved_count <= max_uses",
            name="ck_mgi_usage_within_max",
        ),
        sa.CheckConstraint(
            "code ~ '^[23456789ABCDEFGHJKMNPQRSTUVWXYZ]{12}$'",
            name="ck_mgi_code_format",
        ),
    )
    op.create_index(
        "idx_mgi_group_id",
        "messaging_group_invites",
        ["group_id"],
        unique=False,
    )
    op.create_index(
        "uq_mgi_one_active_per_group",
        "messaging_group_invites",
        ["group_id"],
        unique=True,
        postgresql_where=sa.text("revoked_at IS NULL"),
    )

    op.create_table(
        "messaging_group_invite_redemptions",
        sa.Column(
            "invite_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("messaging_group_invites.id", ondelete="CASCADE"),
            primary_key=True,
            nullable=False,
        ),
        sa.Column(
            "user_id",
            sa.String(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            primary_key=True,
            nullable=False,
        ),
        sa.Column("state", sa.String(length=16), nullable=False),
        sa.Column("redemption_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("lease_token", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("redeemed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("state IN ('reserved', 'redeemed')", name="ck_mgir_state"),
        sa.CheckConstraint("redemption_count >= 0", name="ck_mgir_redemption_count_nonnegative"),
        sa.CheckConstraint(
            "(state = 'reserved' AND lease_token IS NOT NULL AND lease_expires_at IS NOT NULL) "
            "OR (state = 'redeemed' AND lease_token IS NULL AND lease_expires_at IS NULL "
            "AND redemption_count >= 1 AND redeemed_at IS NOT NULL)",
            name="ck_mgir_lease_state",
        ),
    )
    op.create_index(
        "idx_mgir_reserved_expiry",
        "messaging_group_invite_redemptions",
        ["invite_id", "lease_expires_at"],
        unique=False,
        postgresql_where=sa.text("state = 'reserved'"),
    )


def downgrade() -> None:
    op.drop_index("idx_mgir_reserved_expiry", table_name="messaging_group_invite_redemptions")
    op.drop_table("messaging_group_invite_redemptions")
    op.drop_index("uq_mgi_one_active_per_group", table_name="messaging_group_invites")
    op.drop_index("idx_mgi_group_id", table_name="messaging_group_invites")
    op.drop_table("messaging_group_invites")
    op.drop_index("idx_mg_creator_provisioning", table_name="messaging_groups")
    op.drop_table("messaging_groups")
