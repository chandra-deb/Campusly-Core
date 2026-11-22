"""Record responder grants and revocations for the lifetime of the room."""
from alembic import op
import sqlalchemy as sa

revision = "f013ac420003"
down_revision = "f013ac420002"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "chat_responder_changes",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("room_id", sa.Uuid(), sa.ForeignKey("chat_rooms.id", ondelete="CASCADE"), nullable=False),
        sa.Column("student_id", sa.Integer(), nullable=False),
        sa.Column("actor_id", sa.Integer(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )


def downgrade():
    op.execute("LOCK TABLE chat_responder_changes IN ACCESS EXCLUSIVE MODE")
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT FROM chat_responder_changes)")):
        raise RuntimeError("Downgrade would discard responder assignment history")
    op.drop_table("chat_responder_changes")
