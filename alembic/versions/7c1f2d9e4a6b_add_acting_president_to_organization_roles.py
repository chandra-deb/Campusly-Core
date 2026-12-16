"""Add acting-president flag to organization roles."""

from alembic import op
import sqlalchemy as sa


revision = "7c1f2d9e4a6b"
down_revision = "4d9ba5fe3c17"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "organization_roles",
        sa.Column(
            "is_acting",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
    )


def downgrade() -> None:
    op.drop_column("organization_roles", "is_acting")
