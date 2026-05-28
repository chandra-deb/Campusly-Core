"""update registrationstatus enum

Revision ID: 888d1eb84c04
Revises: 50e4ef1f1990
Create Date: 2026-05-28 01:53:11.280152

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '888d1eb84c04'
down_revision: Union[str, Sequence[str], None] = '50e4ef1f1990'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.get_context().autocommit_block():
        op.execute("ALTER TYPE registrationstatus ADD VALUE IF NOT EXISTS 'PENDING_APPROVAL'")
        op.execute("ALTER TYPE registrationstatus ADD VALUE IF NOT EXISTS 'REJECTED'")


def downgrade() -> None:
    """Downgrade schema."""
    # Downgrading enum values in Postgres is non-trivial and not supported natively
    # without recreating the type and rewriting columns. So we pass.
    pass
