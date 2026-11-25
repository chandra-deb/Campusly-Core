"""Deliberately saved, workspace-scoped assistant preferences."""

from datetime import datetime, timezone
from uuid import UUID, uuid4

from sqlalchemy import CheckConstraint, Column, DateTime, ForeignKeyConstraint, Index, UniqueConstraint, func
from sqlmodel import Field, SQLModel


class PersonalPreference(SQLModel, table=True):
    __tablename__ = "personal_preferences"
    __table_args__ = (
        UniqueConstraint("org_id", "owner_id", "kind", name="uq_personal_preference_kind"),
        CheckConstraint(
            "(kind = 'format' AND value IN ('bullets', 'numbered')) OR "
            "(kind = 'detail' AND value IN ('concise', 'expanded')) OR "
            "(kind = 'tone' AND value IN ('direct', 'warm'))",
            name="ck_personal_preference_choice",
        ),
        ForeignKeyConstraint(
            ("source_conversation_id", "source_turn_id"),
            ("personal_turns.conversation_id", "personal_turns.turn_id"),
            name="fk_personal_preference_source_turn",
            ondelete="CASCADE",
        ),
        CheckConstraint(
            "(source_conversation_id IS NULL) = (source_turn_id IS NULL)",
            name="ck_personal_preference_source_pair",
        ),
        Index("ix_personal_preference_source", "source_conversation_id", "source_turn_id"),
    )

    id: UUID = Field(default_factory=uuid4, primary_key=True)
    org_id: int = Field(foreign_key="organizations.id", ondelete="CASCADE")
    owner_id: int = Field(foreign_key="students.id", ondelete="CASCADE")
    kind: str = Field(max_length=16)
    value: str = Field(max_length=16)
    source_conversation_id: UUID | None = None
    source_turn_id: UUID | None = None
    created_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        sa_column=Column(DateTime(timezone=True), nullable=False, server_default=func.now()),
    )
    updated_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        sa_column=Column(DateTime(timezone=True), nullable=False, server_default=func.now()),
    )
