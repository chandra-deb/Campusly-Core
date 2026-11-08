"""add activity groups (related activities)

Additive only: creates `activity_groups` and a nullable `activities.group_id`.
Existing activities remain ungrouped. Registration, waitlist, attendance,
award, competition, and Redis data are untouched.

Downgrade drops grouping metadata only (group membership and the group
table). Operational activity data is preserved.

Revision ID: d2f4a8b61c37
Revises: a7c3d91e5b20
Create Date: 2026-11-08 10:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'd2f4a8b61c37'
down_revision: Union[str, Sequence[str], None] = 'a7c3d91e5b20'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        'activity_groups',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('org_id', sa.Integer(), nullable=False),
        sa.Column('created_by', sa.String(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['org_id'], ['organizations.id'], ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['created_by'], ['users.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_activity_groups_org_id'), 'activity_groups', ['org_id'], unique=False)

    op.add_column('activities', sa.Column('group_id', sa.Integer(), nullable=True))
    op.create_index(op.f('ix_activities_group_id'), 'activities', ['group_id'], unique=False)
    op.create_foreign_key(
        'fk_activities_group_id_activity_groups',
        'activities',
        'activity_groups',
        ['group_id'],
        ['id'],
        ondelete='SET NULL',
    )


def downgrade() -> None:
    """Downgrade schema. WARNING: grouping metadata is lost."""
    op.drop_constraint('fk_activities_group_id_activity_groups', 'activities', type_='foreignkey')
    op.drop_index(op.f('ix_activities_group_id'), table_name='activities')
    op.drop_column('activities', 'group_id')

    op.drop_index(op.f('ix_activity_groups_org_id'), table_name='activity_groups')
    op.drop_table('activity_groups')
