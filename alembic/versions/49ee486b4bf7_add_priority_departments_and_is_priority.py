"""add_priority_departments_and_is_priority

Revision ID: 49ee486b4bf7
Revises: bedb1682e515
Create Date: 2026-01-31 04:01:34.133776

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = '49ee486b4bf7'
down_revision: Union[str, Sequence[str], None] = 'bedb1682e515'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema.
    
    Adds:
    - activities.priority_departments: JSON array of department strings for priority registration
    - activity_registrations.is_priority: Boolean flag cached at registration time
    """
    # Add priority_departments column to activities table
    # Empty array [] = normal FCFS (first-come-first-served)
    # Non-empty array = departments that get priority ranking at registration close
    op.add_column('activities', sa.Column(
        'priority_departments', 
        postgresql.JSON(astext_type=sa.Text()), 
        server_default='[]', 
        nullable=False
    ))
    
    # Add is_priority column to activity_registrations table
    # Cached at registration time to snapshot student's priority status
    # Prevents gaming by changing department after registration
    op.add_column('activity_registrations', sa.Column(
        'is_priority', 
        sa.Boolean(), 
        nullable=False,
        server_default='false'
    ))
    
    # Remove server_default after column is created (for new rows, Python will handle it)
    op.alter_column('activity_registrations', 'is_priority', server_default=None)


def downgrade() -> None:
    """Downgrade schema - remove priority registration columns."""
    op.drop_column('activity_registrations', 'is_priority')
    op.drop_column('activities', 'priority_departments')
