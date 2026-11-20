"""allow president special marks without a window

Revision ID: c9d4e7a1b2f3
Revises: b8c4f2d9a6e1
Create Date: 2026-11-20

The president may mark students special in bulk at any time, including before
a special check window has ever been opened. Such marks have no window, so
special_checks.window_id becomes nullable. QR/manual volunteer marks keep
their window_id unchanged.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'c9d4e7a1b2f3'
down_revision: Union[str, Sequence[str], None] = 'b8c4f2d9a6e1'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.alter_column(
        'special_checks',
        'window_id',
        existing_type=sa.Integer(),
        nullable=True,
    )


def downgrade() -> None:
    # Preserve window-less president marks by attaching them to an existing
    # window for the activity, or to a synthetic closed window if none exists.
    op.execute("""
        INSERT INTO special_check_windows (activity_id, opened_at, closed_at, is_open)
        SELECT DISTINCT sc.activity_id, now(), now(), false
        FROM special_checks sc
        WHERE sc.window_id IS NULL
          AND NOT EXISTS (
              SELECT 1 FROM special_check_windows w WHERE w.activity_id = sc.activity_id
          )
    """)
    op.execute("""
        UPDATE special_checks sc
        SET window_id = (
            SELECT w.id FROM special_check_windows w
            WHERE w.activity_id = sc.activity_id
            ORDER BY w.opened_at DESC
            LIMIT 1
        )
        WHERE sc.window_id IS NULL
    """)
    op.alter_column(
        'special_checks',
        'window_id',
        existing_type=sa.Integer(),
        nullable=False,
    )
