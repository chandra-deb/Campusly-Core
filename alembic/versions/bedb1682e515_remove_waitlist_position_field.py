"""remove waitlist position field

Revision ID: bedb1682e515
Revises: 1b28992dcb47
Create Date: 2025-01-20 15:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


# revision identifiers, used by Alembic.
revision: str = 'bedb1682e515'
down_revision: Union[str, None] = '1b28992dcb47'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """
    Remove position field from registration_waitlist table.
    Add index on (activity_id, joined_at) for efficient FIFO queries.
    """
    conn = op.get_bind()
    inspector = inspect(conn)
    dialect_name = conn.dialect.name
    
    # Check if table exists
    if 'registration_waitlist' not in inspector.get_table_names():
        return  # Table doesn't exist, skip migration
    
    # Drop the old index if it exists
    indexes = inspector.get_indexes('registration_waitlist')
    index_names = [idx['name'] for idx in indexes]
    
    if 'idx_waitlist_activity_position' in index_names:
        op.drop_index('idx_waitlist_activity_position', table_name='registration_waitlist')
    
    # Drop the position column if it exists
    columns = [col['name'] for col in inspector.get_columns('registration_waitlist')]
    if 'position' in columns:
        op.drop_column('registration_waitlist', 'position')
    
    # Add new index on (activity_id, joined_at) for efficient FIFO queries
    # Check if index already exists
    if 'idx_waitlist_activity_joined' not in index_names:
        op.create_index(
            'idx_waitlist_activity_joined',
            'registration_waitlist',
            ['activity_id', 'joined_at'],
            unique=False
        )


def downgrade() -> None:
    """
    Restore position field and old index.
    Note: Position values will be lost and need to be recalculated.
    """
    conn = op.get_bind()
    inspector = inspect(conn)
    dialect_name = conn.dialect.name
    
    # Check if table exists
    if 'registration_waitlist' not in inspector.get_table_names():
        return  # Table doesn't exist, skip downgrade
    
    # Drop the new index if it exists
    indexes = inspector.get_indexes('registration_waitlist')
    index_names = [idx['name'] for idx in indexes]
    
    if 'idx_waitlist_activity_joined' in index_names:
        op.drop_index('idx_waitlist_activity_joined', table_name='registration_waitlist')
    
    # Add back the position column
    columns = [col['name'] for col in inspector.get_columns('registration_waitlist')]
    if 'position' not in columns:
        op.add_column(
            'registration_waitlist',
            sa.Column('position', sa.Integer(), nullable=True)  # Nullable initially, can be populated later
        )
    
    # Add back the old index
    if 'idx_waitlist_activity_position' not in index_names:
        op.create_index(
            'idx_waitlist_activity_position',
            'registration_waitlist',
            ['activity_id', 'position'],
            unique=False
        )

