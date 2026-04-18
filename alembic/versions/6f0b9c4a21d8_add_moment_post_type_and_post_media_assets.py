"""add moment post type and post media assets

Revision ID: 6f0b9c4a21d8
Revises: 1d771ebfaf27
Create Date: 2026-04-17 10:30:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "6f0b9c4a21d8"
down_revision: Union[str, Sequence[str], None] = "1d771ebfaf27"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    # Add MOMENT to posttype enum if missing.
    op.execute(
        """
        DO $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1
                FROM pg_enum e
                JOIN pg_type t ON e.enumtypid = t.oid
                WHERE t.typname = 'posttype'
                  AND e.enumlabel = 'MOMENT'
            ) THEN
                ALTER TYPE posttype ADD VALUE 'MOMENT';
            END IF;
        END $$;
        """
    )

    op.alter_column("posts", "title", existing_type=sa.String(length=255), nullable=True)
    op.create_index(
        "idx_posts_type_status_created",
        "posts",
        ["post_type", "status", "created_at"],
        unique=False,
    )

    op.create_table(
        "post_media_assets",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("post_id", sa.Integer(), nullable=False),
        sa.Column("media_asset_id", sa.Uuid(), nullable=False),
        sa.Column("order_index", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.CheckConstraint("order_index >= 0", name="ck_post_media_assets_order_index_nonnegative"),
        sa.ForeignKeyConstraint(["media_asset_id"], ["media_assets.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["post_id"], ["posts.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("post_id", "media_asset_id", name="uq_post_media_asset_link"),
    )

    op.create_index(
        "idx_post_media_assets_post_order",
        "post_media_assets",
        ["post_id", "order_index"],
        unique=False,
    )
    op.create_index(
        "idx_post_media_assets_media",
        "post_media_assets",
        ["media_asset_id"],
        unique=False,
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index("idx_post_media_assets_media", table_name="post_media_assets")
    op.drop_index("idx_post_media_assets_post_order", table_name="post_media_assets")
    op.drop_table("post_media_assets")
    op.drop_index("idx_posts_type_status_created", table_name="posts")

    op.alter_column("posts", "title", existing_type=sa.String(length=255), nullable=False)

    # PostgreSQL enum values cannot be removed safely in-place; keep MOMENT in type.
