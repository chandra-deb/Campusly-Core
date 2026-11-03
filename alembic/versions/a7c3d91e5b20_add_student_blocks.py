"""add student blocks (batches, blocks, activity serves)

Revision ID: a7c3d91e5b20
Revises: ebef0df94f5b
Create Date: 2026-11-02 10:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = 'a7c3d91e5b20'
down_revision: Union[str, Sequence[str], None] = 'ebef0df94f5b'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        'block_batches',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('organization_id', sa.Integer(), nullable=False),
        sa.Column('reason', sa.String(length=500), nullable=False),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('max_activities', sa.Integer(), nullable=True),
        sa.Column(
            'source_activity_ids',
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column('created_by', sa.String(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint(
            'expires_at IS NOT NULL OR max_activities IS NOT NULL',
            name='ck_block_batches_has_limit',
        ),
        sa.CheckConstraint(
            'max_activities IS NULL OR max_activities > 0',
            name='ck_block_batches_max_activities_positive',
        ),
        sa.ForeignKeyConstraint(['organization_id'], ['organizations.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['created_by'], ['users.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('idx_block_batches_org', 'block_batches', ['organization_id'], unique=False)

    op.create_table(
        'student_blocks',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('batch_id', sa.Integer(), nullable=False),
        sa.Column('organization_id', sa.Integer(), nullable=False),
        sa.Column('student_id', sa.Integer(), nullable=False),
        sa.Column(
            'status',
            sa.Enum('ACTIVE', 'EXPIRED', 'LIFTED', name='blockstatus'),
            nullable=False,
        ),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('lifted_by', sa.String(), nullable=True),
        sa.Column('lifted_at', sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(['batch_id'], ['block_batches.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['organization_id'], ['organizations.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['student_id'], ['students.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['lifted_by'], ['users.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
    )
    # One ACTIVE block per student per organization
    op.create_index(
        'uq_student_blocks_org_student_active',
        'student_blocks',
        ['organization_id', 'student_id'],
        unique=True,
        postgresql_where=sa.text("status = 'ACTIVE'"),
    )
    op.create_index('idx_student_blocks_org_status', 'student_blocks', ['organization_id', 'status'], unique=False)
    op.create_index('idx_student_blocks_student', 'student_blocks', ['student_id'], unique=False)
    op.create_index('idx_student_blocks_batch_status', 'student_blocks', ['batch_id', 'status'], unique=False)

    op.create_table(
        'block_batch_activity_serves',
        sa.Column('batch_id', sa.Integer(), nullable=False),
        sa.Column('activity_id', sa.Integer(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['batch_id'], ['block_batches.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['activity_id'], ['activities.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('batch_id', 'activity_id'),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table('block_batch_activity_serves')
    op.drop_index('idx_student_blocks_batch_status', table_name='student_blocks')
    op.drop_index('idx_student_blocks_student', table_name='student_blocks')
    op.drop_index('idx_student_blocks_org_status', table_name='student_blocks')
    op.drop_index(
        'uq_student_blocks_org_student_active',
        table_name='student_blocks',
        postgresql_where=sa.text("status = 'ACTIVE'"),
    )
    op.drop_table('student_blocks')
    op.drop_index('idx_block_batches_org', table_name='block_batches')
    op.drop_table('block_batches')
    op.execute("DROP TYPE IF EXISTS blockstatus")
