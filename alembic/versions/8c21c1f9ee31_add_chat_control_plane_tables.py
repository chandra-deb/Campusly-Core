"""add chat control-plane tables

Revision ID: 8c21c1f9ee31
Revises: d2a1e6b91b44
Create Date: 2026-04-14 12:40:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = "8c21c1f9ee31"
down_revision: Union[str, Sequence[str], None] = "d2a1e6b91b44"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


chat_provider_type = postgresql.ENUM("TENCENT", name="chatprovidertype", create_type=False)
chat_identity_status = postgresql.ENUM("ACTIVE", "DISABLED", name="chatidentitystatus", create_type=False)
chat_scope_type = postgresql.ENUM("ACTIVITY", "ORGANIZATION", name="chatscopetype", create_type=False)
chat_group_lifecycle_status = postgresql.ENUM(
    "ACTIVE", "WRITE_DISABLED", "ARCHIVED", name="chatgrouplifecyclestatus", create_type=False
)
chat_membership_status = postgresql.ENUM("JOINED", "LEFT", "MUTED", "KICKED", name="chatmembershipstatus", create_type=False)


def upgrade() -> None:
    """Upgrade schema."""
    op.execute(
        """
        DO $$
        BEGIN
            CREATE TYPE chatprovidertype AS ENUM ('TENCENT');
        EXCEPTION
            WHEN duplicate_object THEN NULL;
        END $$;
        """
    )
    op.execute(
        """
        DO $$
        BEGIN
            CREATE TYPE chatidentitystatus AS ENUM ('ACTIVE', 'DISABLED');
        EXCEPTION
            WHEN duplicate_object THEN NULL;
        END $$;
        """
    )
    op.execute(
        """
        DO $$
        BEGIN
            CREATE TYPE chatscopetype AS ENUM ('ACTIVITY', 'ORGANIZATION');
        EXCEPTION
            WHEN duplicate_object THEN NULL;
        END $$;
        """
    )
    op.execute(
        """
        DO $$
        BEGIN
            CREATE TYPE chatgrouplifecyclestatus AS ENUM ('ACTIVE', 'WRITE_DISABLED', 'ARCHIVED');
        EXCEPTION
            WHEN duplicate_object THEN NULL;
        END $$;
        """
    )
    op.execute(
        """
        DO $$
        BEGIN
            CREATE TYPE chatmembershipstatus AS ENUM ('JOINED', 'LEFT', 'MUTED', 'KICKED');
        EXCEPTION
            WHEN duplicate_object THEN NULL;
        END $$;
        """
    )

    op.create_table(
        "chat_provider_identity_map",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("cams_user_id", sa.String(), nullable=False),
        sa.Column("provider", chat_provider_type, nullable=False),
        sa.Column("provider_user_id", sa.String(length=128), nullable=False),
        sa.Column("status", chat_identity_status, nullable=False, server_default=sa.text("'ACTIVE'")),
        sa.Column("last_auth_issued_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.ForeignKeyConstraint(["cams_user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("cams_user_id", "provider", name="uq_chat_identity_user_provider"),
        sa.UniqueConstraint("provider", "provider_user_id", name="uq_chat_identity_provider_user"),
    )
    op.create_index("ix_chat_provider_identity_map_cams_user_id", "chat_provider_identity_map", ["cams_user_id"], unique=False)
    op.create_index("idx_chat_identity_provider_status", "chat_provider_identity_map", ["provider", "status"], unique=False)

    op.create_table(
        "chat_group_map",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("scope_type", chat_scope_type, nullable=False),
        sa.Column("scope_id", sa.Integer(), nullable=False),
        sa.Column("external_chat_group_id", sa.String(length=128), nullable=False),
        sa.Column("display_name", sa.String(length=255), nullable=True),
        sa.Column("is_public", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("lifecycle_status", chat_group_lifecycle_status, nullable=False, server_default=sa.text("'ACTIVE'")),
        sa.Column("created_by_user_id", sa.String(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.ForeignKeyConstraint(["created_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("scope_type", "scope_id", name="uq_chat_group_scope"),
        sa.UniqueConstraint("external_chat_group_id", name="uq_chat_group_external_id"),
    )
    op.create_index("idx_chat_group_scope", "chat_group_map", ["scope_type", "scope_id"], unique=False)
    op.create_index("idx_chat_group_lifecycle", "chat_group_map", ["lifecycle_status"], unique=False)

    op.create_table(
        "chat_group_membership_state",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("chat_group_map_id", sa.Integer(), nullable=False),
        sa.Column("cams_user_id", sa.String(), nullable=False),
        sa.Column("membership_status", chat_membership_status, nullable=False, server_default=sa.text("'JOINED'")),
        sa.Column("last_synced_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.ForeignKeyConstraint(["cams_user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["chat_group_map_id"], ["chat_group_map.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("chat_group_map_id", "cams_user_id", name="uq_chat_membership_group_user"),
    )
    op.create_index("ix_chat_group_membership_state_cams_user_id", "chat_group_membership_state", ["cams_user_id"], unique=False)
    op.create_index("idx_chat_membership_group_status", "chat_group_membership_state", ["chat_group_map_id", "membership_status"], unique=False)
    op.create_index("idx_chat_membership_user_status", "chat_group_membership_state", ["cams_user_id", "membership_status"], unique=False)


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index("idx_chat_membership_user_status", table_name="chat_group_membership_state")
    op.drop_index("idx_chat_membership_group_status", table_name="chat_group_membership_state")
    op.drop_index("ix_chat_group_membership_state_cams_user_id", table_name="chat_group_membership_state")
    op.drop_table("chat_group_membership_state")

    op.drop_index("idx_chat_group_lifecycle", table_name="chat_group_map")
    op.drop_index("idx_chat_group_scope", table_name="chat_group_map")
    op.drop_table("chat_group_map")

    op.drop_index("idx_chat_identity_provider_status", table_name="chat_provider_identity_map")
    op.drop_index("ix_chat_provider_identity_map_cams_user_id", table_name="chat_provider_identity_map")
    op.drop_table("chat_provider_identity_map")

    op.execute("DROP TYPE IF EXISTS chatmembershipstatus")
    op.execute("DROP TYPE IF EXISTS chatgrouplifecyclestatus")
    op.execute("DROP TYPE IF EXISTS chatscopetype")
    op.execute("DROP TYPE IF EXISTS chatidentitystatus")
    op.execute("DROP TYPE IF EXISTS chatprovidertype")
