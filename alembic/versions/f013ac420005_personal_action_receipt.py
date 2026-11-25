"""Record confirmed personal assistant actions.

Revision ID: f013ac420005
Revises: f013ac420004
"""

from alembic import op
import sqlalchemy as sa

revision = "f013ac420005"
down_revision = "f013ac420004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "personal_action_receipts",
        sa.Column("org_id", sa.Integer(), sa.ForeignKey("organizations.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("actor_id", sa.Integer(), sa.ForeignKey("students.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("action_id", sa.Uuid(), primary_key=True),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("payload_digest", sa.String(64), nullable=False),
        sa.Column("activity_id", sa.Integer(), nullable=False),
        sa.Column("result_id", sa.String(36), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("personal_action_receipts")
