"""Tie suggested preferences to the private turn that supplied them.

Revision ID: f013ac420007
Revises: f013ac420006
"""

from alembic import op
import sqlalchemy as sa

revision = "f013ac420007"
down_revision = "f013ac420006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("personal_preferences", sa.Column("source_conversation_id", sa.Uuid(), nullable=True))
    op.add_column("personal_preferences", sa.Column("source_turn_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        "fk_personal_preference_source_turn", "personal_preferences", "personal_turns",
        ["source_conversation_id", "source_turn_id"], ["conversation_id", "turn_id"], ondelete="CASCADE",
    )
    op.create_check_constraint(
        "ck_personal_preference_source_pair", "personal_preferences",
        "(source_conversation_id IS NULL) = (source_turn_id IS NULL)",
    )
    op.create_index("ix_personal_preference_source", "personal_preferences", ["source_conversation_id", "source_turn_id"])


def downgrade() -> None:
    # A C4 row cannot enforce the source chat's erasure rule.
    op.execute("DELETE FROM personal_preferences WHERE source_conversation_id IS NOT NULL")
    op.drop_index("ix_personal_preference_source", table_name="personal_preferences")
    op.drop_constraint("ck_personal_preference_source_pair", "personal_preferences", type_="check")
    op.drop_constraint("fk_personal_preference_source_turn", "personal_preferences", type_="foreignkey")
    op.drop_column("personal_preferences", "source_turn_id")
    op.drop_column("personal_preferences", "source_conversation_id")
