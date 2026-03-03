"""fix_volunteer_scan_logs_cascade_constraints

Revision ID: 3ab0184132a1
Revises: 595505dfe2bf
Create Date: 2026-03-03 19:23:17.568807

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '3ab0184132a1'
down_revision: Union[str, Sequence[str], None] = '595505dfe2bf'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Fix volunteer_scan_logs foreign key constraints to CASCADE on delete."""
    
    # Drop existing foreign key constraints
    op.drop_constraint(
        'volunteer_scan_logs_session_volunteer_id_fkey',
        'volunteer_scan_logs',
        type_='foreignkey'
    )
    op.drop_constraint(
        'volunteer_scan_logs_attendance_check_id_fkey',
        'volunteer_scan_logs',
        type_='foreignkey'
    )
    op.drop_constraint(
        'volunteer_scan_logs_window_id_fkey',
        'volunteer_scan_logs',
        type_='foreignkey'
    )
    
    # Re-add foreign key constraints with ON DELETE CASCADE
    op.create_foreign_key(
        'volunteer_scan_logs_session_volunteer_id_fkey',
        'volunteer_scan_logs',
        'session_volunteers',
        ['session_volunteer_id'],
        ['id'],
        ondelete='CASCADE'
    )
    op.create_foreign_key(
        'volunteer_scan_logs_attendance_check_id_fkey',
        'volunteer_scan_logs',
        'attendance_checks',
        ['attendance_check_id'],
        ['id'],
        ondelete='CASCADE'
    )
    op.create_foreign_key(
        'volunteer_scan_logs_window_id_fkey',
        'volunteer_scan_logs',
        'attendance_windows',
        ['window_id'],
        ['id'],
        ondelete='CASCADE'
    )


def downgrade() -> None:
    """Revert volunteer_scan_logs foreign key constraints."""
    
    # Drop CASCADE constraints
    op.drop_constraint(
        'volunteer_scan_logs_session_volunteer_id_fkey',
        'volunteer_scan_logs',
        type_='foreignkey'
    )
    op.drop_constraint(
        'volunteer_scan_logs_attendance_check_id_fkey',
        'volunteer_scan_logs',
        type_='foreignkey'
    )
    op.drop_constraint(
        'volunteer_scan_logs_window_id_fkey',
        'volunteer_scan_logs',
        type_='foreignkey'
    )
    
    # Re-add foreign key constraints without CASCADE (original state)
    op.create_foreign_key(
        'volunteer_scan_logs_session_volunteer_id_fkey',
        'volunteer_scan_logs',
        'session_volunteers',
        ['session_volunteer_id'],
        ['id']
    )
    op.create_foreign_key(
        'volunteer_scan_logs_attendance_check_id_fkey',
        'volunteer_scan_logs',
        'attendance_checks',
        ['attendance_check_id'],
        ['id']
    )
    op.create_foreign_key(
        'volunteer_scan_logs_window_id_fkey',
        'volunteer_scan_logs',
        'attendance_windows',
        ['window_id'],
        ['id']
    )
