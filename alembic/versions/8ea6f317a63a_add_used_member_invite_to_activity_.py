"""add_used_member_invite_to_activity_registrations

Revision ID: 8ea6f317a63a
Revises: 4fa811d4f6b8
Create Date: 2026-01-31 05:11:14.370903

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '8ea6f317a63a'
down_revision: Union[str, Sequence[str], None] = '4fa811d4f6b8'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    # Add used_member_invite column to track if registration used org member invite link
    # Default to False for existing registrations
    op.add_column(
        'activity_registrations',
        sa.Column('used_member_invite', sa.Boolean(), nullable=False, server_default=sa.text('false'))
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('activity_registrations', 'used_member_invite')

