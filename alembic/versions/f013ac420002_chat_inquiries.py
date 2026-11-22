"""Preserve legacy public messages and constrain inquiry relationships to their room."""
from alembic import op
import sqlalchemy as sa


revision = "f013ac420002"
down_revision = "f013ac420001"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("chat_messages", sa.Column("private_owner_id", sa.Integer()))
    op.add_column("chat_messages", sa.Column("reply_to_message_id", sa.Uuid()))
    op.create_unique_constraint("uq_chat_message_room_id", "chat_messages", ["room_id", "id"])
    op.create_foreign_key("fk_chat_parent", "chat_messages", "chat_messages",
                          ["room_id", "reply_to_message_id"], ["room_id", "id"])
    op.create_foreign_key("fk_chat_owner", "chat_messages", "chat_members",
                          ["room_id", "private_owner_id"], ["room_id", "student_id"])
    op.create_check_constraint("ck_chat_private_text", "chat_messages",
                               "private_owner_id IS NULL OR kind = 'text'")


def downgrade():
    op.execute("LOCK TABLE chat_messages IN ACCESS EXCLUSIVE MODE")
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT FROM chat_messages WHERE "
                                    "private_owner_id IS NOT NULL OR reply_to_message_id IS NOT NULL)")):
        raise RuntimeError("Downgrade would discard inquiry audiences or reply relationships")
    for name in ("ck_chat_private_text", "fk_chat_owner", "fk_chat_parent", "uq_chat_message_room_id"):
        op.drop_constraint(name, "chat_messages")
    op.drop_column("chat_messages", "reply_to_message_id")
    op.drop_column("chat_messages", "private_owner_id")
