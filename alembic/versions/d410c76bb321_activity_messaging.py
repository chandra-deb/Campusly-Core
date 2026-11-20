"""Persistent activity discussions."""
from alembic import op

revision = "d410c76bb321"
down_revision = "b5e9f2a4c7d1"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("ALTER TABLE activities ADD discussion_pending boolean NOT NULL DEFAULT false")
    op.execute("""
CREATE TABLE chat_rooms (
	id UUID NOT NULL,
	activity_id INTEGER NOT NULL,
	link_nonce UUID NOT NULL,
	token_digest VARCHAR NOT NULL,
	sequence BIGINT NOT NULL,
	PRIMARY KEY (id),
	UNIQUE (activity_id),
	FOREIGN KEY(activity_id) REFERENCES activities (id),
	UNIQUE (token_digest)
)
""")
    op.execute("""
CREATE TABLE chat_members (
	room_id UUID NOT NULL,
	student_id INTEGER NOT NULL,
	joined_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	last_seen_sequence BIGINT NOT NULL,
	PRIMARY KEY (room_id, student_id),
	FOREIGN KEY(room_id) REFERENCES chat_rooms (id) ON DELETE CASCADE,
	FOREIGN KEY(student_id) REFERENCES students (id)
)
""")
    op.execute("""
CREATE TABLE chat_messages (
	id UUID NOT NULL,
	room_id UUID NOT NULL,
	sender_id INTEGER NOT NULL,
	president_post BOOLEAN NOT NULL,
	client_message_id UUID NOT NULL,
	sequence BIGINT NOT NULL,
	kind VARCHAR NOT NULL,
	body VARCHAR(4000) NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(room_id, sender_id) REFERENCES chat_members (room_id, student_id) ON DELETE CASCADE,
	UNIQUE (room_id, sender_id, client_message_id),
	UNIQUE (room_id, sequence),
	CHECK (kind IN ('text', 'notice')),
	FOREIGN KEY(room_id) REFERENCES chat_rooms (id) ON DELETE CASCADE,
	FOREIGN KEY(sender_id) REFERENCES students (id)
)
""")
    op.execute("""
CREATE INDEX ix_chat_sender_rate ON chat_messages (room_id, sender_id, created_at)
""")
    op.execute("""
CREATE TABLE chat_pin_actions (
	id SERIAL NOT NULL,
	room_id UUID NOT NULL,
	sequence BIGINT,
	actor_id INTEGER NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(room_id, sequence) REFERENCES chat_messages (room_id, sequence) ON DELETE CASCADE,
	FOREIGN KEY(room_id) REFERENCES chat_rooms (id) ON DELETE CASCADE,
	FOREIGN KEY(actor_id) REFERENCES students (id)
)
""")
    op.execute("""
CREATE INDEX ix_chat_pin_latest ON chat_pin_actions (room_id, id)
""")
    op.execute("""
CREATE TABLE chat_deletions (
	activity_id SERIAL NOT NULL,
	actor_id INTEGER NOT NULL,
	deleted_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (activity_id)
)
""")
    op.execute("""
CREATE TABLE outbox_events (
	id UUID NOT NULL,
	event_type VARCHAR NOT NULL,
	version INTEGER NOT NULL,
	org_id INTEGER NOT NULL,
	room_id UUID NOT NULL,
	owning_room_id UUID,
	entity_id UUID NOT NULL,
	sequence BIGINT,
	attempts INTEGER NOT NULL,
	available_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	dispatched_at TIMESTAMP WITH TIME ZONE,
	PRIMARY KEY (id),
	CONSTRAINT ck_outbox_room_lifetime CHECK ((event_type = 'chat.room.deleted' AND owning_room_id IS NULL) OR (event_type <> 'chat.room.deleted' AND owning_room_id IS NOT NULL AND owning_room_id = room_id)),
	FOREIGN KEY(owning_room_id) REFERENCES chat_rooms (id) ON DELETE CASCADE
)
""")
    op.execute("""
CREATE INDEX ix_outbox_events_owning_room_id ON outbox_events (owning_room_id)
""")


def downgrade():
    op.drop_table("outbox_events")
    op.drop_table("chat_deletions")
    op.drop_table("chat_pin_actions")
    op.drop_table("chat_messages")
    op.drop_table("chat_members")
    op.drop_table("chat_rooms")
    op.drop_column("activities", "discussion_pending")
