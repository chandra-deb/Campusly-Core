"""add stamp rule image asset

Revision ID: 73c4f88d9a2b
Revises: 4a8c2d9f0b71
Create Date: 2026-04-18 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "73c4f88d9a2b"
down_revision: Union[str, Sequence[str], None] = "4a8c2d9f0b71"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column("stamp_rules", sa.Column("stamp_image_asset_id", sa.Uuid(), nullable=True))
    op.create_index("idx_stamp_rules_image_asset", "stamp_rules", ["stamp_image_asset_id"], unique=False)
    op.create_foreign_key(
        "fk_stamp_rules_stamp_image_asset_id_media_assets",
        "stamp_rules",
        "media_assets",
        ["stamp_image_asset_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_constraint("fk_stamp_rules_stamp_image_asset_id_media_assets", "stamp_rules", type_="foreignkey")
    op.drop_index("idx_stamp_rules_image_asset", table_name="stamp_rules")
    op.drop_column("stamp_rules", "stamp_image_asset_id")
