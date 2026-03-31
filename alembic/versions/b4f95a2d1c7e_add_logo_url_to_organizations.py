"""add logo_url to organizations

Revision ID: b4f95a2d1c7e
Revises: 3c9de4bdc8f1
Create Date: 2026-04-01 09:40:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "b4f95a2d1c7e"
down_revision: Union[str, Sequence[str], None] = "3c9de4bdc8f1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column("organizations", sa.Column("logo_url", sa.String(length=500), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column("organizations", "logo_url")
