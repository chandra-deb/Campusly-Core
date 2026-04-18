"""merge chat profile and stamp image heads

Revision ID: 5b7c9d2e4f01
Revises: 21f2a6d8c1b4, 73c4f88d9a2b
Create Date: 2026-04-19 00:00:00.000000

"""

from typing import Sequence, Union


# revision identifiers, used by Alembic.
revision: str = "5b7c9d2e4f01"
down_revision: Union[str, Sequence[str], None] = ("21f2a6d8c1b4", "73c4f88d9a2b")
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Merge parallel migration branches."""
    pass


def downgrade() -> None:
    """Split back into the pre-merge migration heads."""
    pass
