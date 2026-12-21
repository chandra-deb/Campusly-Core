"""Merge messaging and acting president migrations

Revision ID: b149c3c131e5
Revises: c8a3f1e29b40, 7c1f2d9e4a6b
Create Date: 2026-12-21 22:09:18.922033

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'b149c3c131e5'
down_revision: Union[str, Sequence[str], None] = ('c8a3f1e29b40', '7c1f2d9e4a6b')
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    pass


def downgrade() -> None:
    """Downgrade schema."""
    pass
