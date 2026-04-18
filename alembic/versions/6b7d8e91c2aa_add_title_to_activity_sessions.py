"""add title to activity sessions

Revision ID: 6b7d8e91c2aa
Revises: 5b7c9d2e4f01
Create Date: 2026-04-19 00:00:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "6b7d8e91c2aa"
down_revision: Union[str, Sequence[str], None] = "5b7c9d2e4f01"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column("activity_sessions", sa.Column("title", sa.String(length=255), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column("activity_sessions", "title")
