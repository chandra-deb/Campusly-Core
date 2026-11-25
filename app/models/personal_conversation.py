"""Owner-scoped transcript for the local personal assistant."""

from uuid import UUID, uuid4

from sqlalchemy import CheckConstraint, Index, UniqueConstraint
from sqlmodel import Field, SQLModel


class PersonalConversation(SQLModel, table=True):
    __tablename__ = "personal_conversations"
    __table_args__ = (
        Index("ix_personal_conversation_owner", "org_id", "owner_id"),
        CheckConstraint("turn_count BETWEEN 0 AND 100", name="ck_personal_conversation_turn_count"),
    )

    id: UUID = Field(default_factory=uuid4, primary_key=True)
    org_id: int = Field(foreign_key="organizations.id", ondelete="CASCADE")
    owner_id: int = Field(foreign_key="students.id", ondelete="CASCADE")
    title: str = Field(default="Personal chat", max_length=80)
    turn_count: int = 0


class PersonalTurn(SQLModel, table=True):
    __tablename__ = "personal_turns"
    __table_args__ = (
        UniqueConstraint("conversation_id", "sequence", name="uq_personal_turn_sequence"),
    )

    conversation_id: UUID = Field(foreign_key="personal_conversations.id", ondelete="CASCADE", primary_key=True)
    turn_id: UUID = Field(primary_key=True)
    sequence: int
    prompt: str = Field(max_length=2000)
    reply: str = Field(max_length=4000)
