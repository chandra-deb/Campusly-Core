"""Durable activity discussion records. All conversation data belongs to one room."""

from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKeyConstraint,
    Index,
    UniqueConstraint,
    func,
)
from sqlmodel import Field, SQLModel


def timestamp():
    return Field(
        sa_column=Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    )


class ChatRoom(SQLModel, table=True):
    __tablename__ = "chat_rooms"
    id: UUID = Field(default_factory=uuid4, primary_key=True)
    activity_id: int = Field(foreign_key="activities.id", unique=True)
    link_nonce: UUID = Field(default_factory=uuid4)
    token_digest: str = Field(unique=True)
    sequence: int = Field(default=0, sa_type=BigInteger)


class ChatMember(SQLModel, table=True):
    __tablename__ = "chat_members"
    room_id: UUID = Field(foreign_key="chat_rooms.id", ondelete="CASCADE", primary_key=True)
    student_id: int = Field(foreign_key="students.id", primary_key=True)
    responder_assigned_by: int | None = Field(default=None, foreign_key="students.id")
    joined_at: datetime = timestamp()
    # Exactly one cursor per membership, removed with the membership.
    last_seen_sequence: int = Field(default=0, sa_type=BigInteger)


class ChatResponderChange(SQLModel, table=True):
    __tablename__ = "chat_responder_changes"
    id: int | None = Field(default=None, primary_key=True)
    room_id: UUID = Field(foreign_key="chat_rooms.id", ondelete="CASCADE")
    student_id: int
    actor_id: int
    enabled: bool
    created_at: datetime = timestamp()


class ChatMessage(SQLModel, table=True):
    __tablename__ = "chat_messages"
    __table_args__ = (
        ForeignKeyConstraint(
            ["room_id", "sender_id"],
            ["chat_members.room_id", "chat_members.student_id"],
            ondelete="CASCADE",
        ),
        UniqueConstraint("room_id", "id", name="uq_chat_message_room_id"),
        ForeignKeyConstraint(["room_id", "reply_to_message_id"], ["chat_messages.room_id", "chat_messages.id"], name="fk_chat_parent"),
        ForeignKeyConstraint(["room_id", "private_owner_id"], ["chat_members.room_id", "chat_members.student_id"], name="fk_chat_owner"),
        CheckConstraint("private_owner_id IS NULL OR kind = 'text'", name="ck_chat_private_text"),
        UniqueConstraint("room_id", "sender_id", "client_message_id"),
        UniqueConstraint("room_id", "sequence"),
        CheckConstraint("kind IN ('text', 'notice')"),
        Index("ix_chat_sender_rate", "room_id", "sender_id", "created_at"),
    )
    id: UUID = Field(default_factory=uuid4, primary_key=True)
    room_id: UUID = Field(foreign_key="chat_rooms.id", ondelete="CASCADE")
    sender_id: int = Field(foreign_key="students.id")
    private_owner_id: int | None = None
    reply_to_message_id: UUID | None = None
    president_post: bool
    client_message_id: UUID
    sequence: int = Field(sa_type=BigInteger)
    kind: str
    body: str = Field(max_length=4000)
    created_at: datetime = timestamp()


class ChatPinAction(SQLModel, table=True):
    """Latest action determines the pin. A null sequence records an attributed unpin."""

    __tablename__ = "chat_pin_actions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["room_id", "sequence"],
            ["chat_messages.room_id", "chat_messages.sequence"],
            ondelete="CASCADE",
        ),
        Index("ix_chat_pin_latest", "room_id", "id"),
    )
    id: int | None = Field(default=None, primary_key=True)
    room_id: UUID = Field(foreign_key="chat_rooms.id", ondelete="CASCADE")
    sequence: int | None = Field(default=None, sa_type=BigInteger)
    actor_id: int = Field(foreign_key="students.id")
    created_at: datetime = timestamp()


class ChatDeletion(SQLModel, table=True):
    __tablename__ = "chat_deletions"
    activity_id: int = Field(primary_key=True)
    actor_id: int
    deleted_at: datetime = timestamp()


class OutboxEvent(SQLModel, table=True):
    __tablename__ = "outbox_events"
    __table_args__ = (
        CheckConstraint(
            "(event_type = 'chat.room.deleted' AND owning_room_id IS NULL) OR "
            "(event_type <> 'chat.room.deleted' AND owning_room_id IS NOT NULL AND owning_room_id = room_id)",
            name="ck_outbox_room_lifetime",
        ),
    )
    id: UUID = Field(default_factory=uuid4, primary_key=True)
    event_type: str
    version: int = 1
    org_id: int
    room_id: UUID
    # Deletion events retain the aggregate ID without referencing an erased row.
    owning_room_id: UUID | None = Field(
        default=None, foreign_key="chat_rooms.id", ondelete="CASCADE", index=True
    )
    entity_id: UUID
    sequence: int | None = Field(default=None, sa_type=BigInteger)
    attempts: int = 0
    available_at: datetime = timestamp()
    dispatched_at: datetime | None = Field(default=None, sa_type=DateTime(timezone=True))
    retry_at: datetime | None = Field(default=None, sa_type=DateTime(timezone=True))
