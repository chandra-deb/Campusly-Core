"""add avatar fields to users

Revision ID: 12b7e44a5d2c
Revises: 6f0b9c4a21d8
Create Date: 2026-04-18 00:00:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = "12b7e44a5d2c"
down_revision: Union[str, Sequence[str], None] = "6f0b9c4a21d8"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("users", sa.Column("avatar_media_asset_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.add_column("users", sa.Column("avatar_url", sa.String(length=500), nullable=True))
    op.create_index(op.f("ix_users_avatar_media_asset_id"), "users", ["avatar_media_asset_id"], unique=False)
    op.create_foreign_key(
        "fk_users_avatar_media_asset_id_media_assets",
        "users",
        "media_assets",
        ["avatar_media_asset_id"],
        ["id"],
    )


def downgrade() -> None:
    op.drop_constraint("fk_users_avatar_media_asset_id_media_assets", "users", type_="foreignkey")
    op.drop_index(op.f("ix_users_avatar_media_asset_id"), table_name="users")
    op.drop_column("users", "avatar_url")
    op.drop_column("users", "avatar_media_asset_id")
