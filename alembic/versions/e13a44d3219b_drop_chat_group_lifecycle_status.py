"""drop chat_group lifecycle status

Revision ID: e13a44d3219b
Revises: 8c21c1f9ee31
Create Date: 2026-04-14 13:30:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "e13a44d3219b"
down_revision: Union[str, Sequence[str], None] = "8c21c1f9ee31"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.drop_index("idx_chat_group_lifecycle", table_name="chat_group_map")
    op.drop_column("chat_group_map", "lifecycle_status")
    op.execute("DROP TYPE IF EXISTS chatgrouplifecyclestatus")


def downgrade() -> None:
    """Downgrade schema."""
    op.execute("CREATE TYPE chatgrouplifecyclestatus AS ENUM ('ACTIVE', 'WRITE_DISABLED', 'ARCHIVED')")
    op.add_column(
        "chat_group_map",
        sa.Column(
            "lifecycle_status",
            sa.Enum(
                "ACTIVE",
                "WRITE_DISABLED",
                "ARCHIVED",
                name="chatgrouplifecyclestatus",
            ),
            nullable=False,
            server_default=sa.text("'ACTIVE'"),
        ),
    )
    op.create_index("idx_chat_group_lifecycle", "chat_group_map", ["lifecycle_status"], unique=False)
