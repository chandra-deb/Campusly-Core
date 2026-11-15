"""Remove unused post titles.

Revision ID: f24a7b9c103e
Revises: e93f1a6b2c04
"""
from alembic import op
import sqlalchemy as sa

revision = "f24a7b9c103e"
down_revision = "e93f1a6b2c04"
branch_labels = None
depends_on = None


def upgrade():
    op.drop_column("posts", "title")


def downgrade():
    # Dropped title values cannot be recovered; existing posts get empty titles.
    op.add_column("posts", sa.Column("title", sa.Text(), nullable=False,
                                    server_default=sa.text("''")))
