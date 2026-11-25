"""Store explicit personal assistant preferences.

Revision ID: f013ac420006
Revises: f013ac420005
"""

from alembic import op
import sqlalchemy as sa

revision = "f013ac420006"
down_revision = "f013ac420005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "personal_preferences",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("org_id", sa.Integer(), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("owner_id", sa.Integer(), sa.ForeignKey("students.id", ondelete="CASCADE"), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("value", sa.String(16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("org_id", "owner_id", "kind", name="uq_personal_preference_kind"),
        sa.CheckConstraint(
            "(kind = 'format' AND value IN ('bullets', 'numbered')) OR "
            "(kind = 'detail' AND value IN ('concise', 'expanded')) OR "
            "(kind = 'tone' AND value IN ('direct', 'warm'))",
            name="ck_personal_preference_choice",
        ),
    )


def downgrade() -> None:
    op.drop_table("personal_preferences")
