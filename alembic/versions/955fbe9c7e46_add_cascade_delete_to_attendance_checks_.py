"""add_cascade_delete_to_attendance_checks_window_id

Revision ID: 955fbe9c7e46
Revises: 100df2610154
Create Date: 2026-02-06 01:15:24.791964

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '955fbe9c7e46'
down_revision: Union[str, Sequence[str], None] = '100df2610154'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    # Drop existing foreign key constraint
    op.drop_constraint('attendance_checks_window_id_fkey', 'attendance_checks', type_='foreignkey')
    
    # Re-create foreign key with CASCADE delete
    op.create_foreign_key(
        'attendance_checks_window_id_fkey',
        'attendance_checks',
        'attendance_windows',
        ['window_id'],
        ['id'],
        ondelete='CASCADE'
    )


def downgrade() -> None:
    """Downgrade schema."""
    # Drop CASCADE foreign key
    op.drop_constraint('attendance_checks_window_id_fkey', 'attendance_checks', type_='foreignkey')
    
    # Re-create foreign key without CASCADE
    op.create_foreign_key(
        'attendance_checks_window_id_fkey',
        'attendance_checks',
        'attendance_windows',
        ['window_id'],
        ['id']
    )
