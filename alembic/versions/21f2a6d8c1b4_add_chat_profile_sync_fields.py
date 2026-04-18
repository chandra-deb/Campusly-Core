"""add chat profile sync fields

Revision ID: 21f2a6d8c1b4
Revises: e13a44d3219b
Create Date: 2026-04-18 21:15:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "21f2a6d8c1b4"
down_revision: Union[str, Sequence[str], None] = "e13a44d3219b"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        "chat_provider_identity_map",
        sa.Column("last_profile_synced_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "chat_provider_identity_map",
        sa.Column("last_profile_sync_error", sa.Text(), nullable=True),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column("chat_provider_identity_map", "last_profile_sync_error")
    op.drop_column("chat_provider_identity_map", "last_profile_synced_at")
