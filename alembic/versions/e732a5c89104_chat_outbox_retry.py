"""Keep the original outbox timestamp across publish retries."""
from alembic import op
import sqlalchemy as sa

revision = "e732a5c89104"
down_revision = "d410c76bb321"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("outbox_events", sa.Column("retry_at", sa.DateTime(timezone=True)))
    op.create_index("ix_chat_pending", "outbox_events", ["available_at", "id"],
                    postgresql_where=sa.text("dispatched_at IS NULL"))


def downgrade():
    op.drop_index("ix_chat_pending", table_name="outbox_events")
    op.drop_column("outbox_events", "retry_at")
