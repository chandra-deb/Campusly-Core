"""Persist private personal assistant conversations.

Revision ID: f013ac420004
Revises: f013ac420003
"""

from alembic import op
import sqlalchemy as sa

revision = "f013ac420004"
down_revision = "f013ac420003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "personal_conversations",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("org_id", sa.Integer(), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("owner_id", sa.Integer(), sa.ForeignKey("students.id", ondelete="CASCADE"), nullable=False),
        sa.Column("title", sa.String(80), nullable=False),
        sa.Column("turn_count", sa.Integer(), nullable=False),
        sa.CheckConstraint("turn_count BETWEEN 0 AND 100", name="ck_personal_conversation_turn_count"),
    )
    op.create_index("ix_personal_conversation_owner", "personal_conversations", ["org_id", "owner_id"])
    op.create_table(
        "personal_turns",
        sa.Column("conversation_id", sa.Uuid(), sa.ForeignKey("personal_conversations.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("turn_id", sa.Uuid(), primary_key=True),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("prompt", sa.String(2000), nullable=False),
        sa.Column("reply", sa.String(4000), nullable=False),
        sa.UniqueConstraint("conversation_id", "sequence", name="uq_personal_turn_sequence"),
    )


def downgrade() -> None:
    op.drop_table("personal_turns")
    op.drop_table("personal_conversations")
