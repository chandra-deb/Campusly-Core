"""add special student checks (activity-wide)

Revision ID: b8c4f2d9a6e1
Revises: f24a7b9c103e
Create Date: 2026-11-16 23:30:00.000000

Special Student Check feature:
- special_check_windows: president-opened activity-wide checking windows
- special_qr_keys:       per-(student, activity) HMAC secrets for the
                         student's rotating QR (30s)
- special_checks:        the "marked special" records (QR scan or manual)
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'b8c4f2d9a6e1'
down_revision: Union[str, Sequence[str], None] = 'f24a7b9c103e'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        'special_check_windows',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('activity_id', sa.Integer(), nullable=False),
        sa.Column('opened_by_user_id', sa.String(), nullable=True),
        sa.Column('opened_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('closed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('is_open', sa.Boolean(), nullable=False, server_default=sa.text('true')),
        sa.ForeignKeyConstraint(['activity_id'], ['activities.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['opened_by_user_id'], ['users.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
    )
    # Only ONE open window per activity at a time
    op.create_index(
        'uq_special_windows_one_open',
        'special_check_windows',
        ['activity_id'],
        unique=True,
        postgresql_where=sa.text("is_open"),
    )
    op.create_index('idx_special_windows_activity', 'special_check_windows', ['activity_id'], unique=False)

    op.create_table(
        'special_qr_keys',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('activity_id', sa.Integer(), nullable=False),
        sa.Column('student_id', sa.Integer(), nullable=False),
        sa.Column('window_id', sa.Integer(), nullable=False),
        sa.Column('secret_key', sa.String(length=64), nullable=True),
        sa.Column('is_active', sa.Boolean(), nullable=False, server_default=sa.text('true')),
        sa.Column('activated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('deactivated_at', sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(['activity_id'], ['activities.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['student_id'], ['students.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['window_id'], ['special_check_windows.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('activity_id', 'student_id', name='uq_special_qr_keys_activity_student'),
    )
    op.create_index('idx_special_qr_keys_activity', 'special_qr_keys', ['activity_id'], unique=False)
    op.create_index('idx_special_qr_keys_window', 'special_qr_keys', ['window_id'], unique=False)

    op.create_table(
        'special_checks',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('activity_id', sa.Integer(), nullable=False),
        sa.Column('student_id', sa.Integer(), nullable=False),
        sa.Column('window_id', sa.Integer(), nullable=False),
        sa.Column('marked_by_student_id', sa.Integer(), nullable=True),
        sa.Column(
            'method',
            sa.Enum('QR_SCAN', 'MANUAL', name='specialcheckmethod'),
            nullable=False,
        ),
        sa.Column('marked_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('device_info', sa.String(length=500), nullable=True),
        sa.Column('token_interval', sa.Integer(), nullable=True),
        sa.Column('is_valid', sa.Boolean(), nullable=False, server_default=sa.text('true')),
        sa.ForeignKeyConstraint(['activity_id'], ['activities.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['student_id'], ['students.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['window_id'], ['special_check_windows.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['marked_by_student_id'], ['students.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('activity_id', 'student_id', name='uq_special_checks_activity_student'),
    )
    op.create_index('idx_special_checks_activity', 'special_checks', ['activity_id'], unique=False)
    op.create_index('idx_special_checks_student', 'special_checks', ['student_id'], unique=False)
    op.create_index('idx_special_checks_window', 'special_checks', ['window_id'], unique=False)
    op.create_index('idx_special_checks_marked_by', 'special_checks', ['marked_by_student_id'], unique=False)
    op.create_index('idx_special_checks_marked_at', 'special_checks', ['marked_at'], unique=False)


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index('idx_special_checks_marked_at', table_name='special_checks')
    op.drop_index('idx_special_checks_marked_by', table_name='special_checks')
    op.drop_index('idx_special_checks_window', table_name='special_checks')
    op.drop_index('idx_special_checks_student', table_name='special_checks')
    op.drop_index('idx_special_checks_activity', table_name='special_checks')
    op.drop_table('special_checks')

    op.drop_index('idx_special_qr_keys_window', table_name='special_qr_keys')
    op.drop_index('idx_special_qr_keys_activity', table_name='special_qr_keys')
    op.drop_table('special_qr_keys')

    op.drop_index('idx_special_windows_activity', table_name='special_check_windows')
    op.drop_index(
        'uq_special_windows_one_open',
        table_name='special_check_windows',
        postgresql_where=sa.text("is_open"),
    )
    op.drop_table('special_check_windows')

    op.execute("DROP TYPE IF EXISTS specialcheckmethod")
