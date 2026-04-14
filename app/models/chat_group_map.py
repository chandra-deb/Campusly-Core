"""Control-plane mapping between CAMS scopes and Tencent chat groups."""

from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String
from sqlmodel import Column, Field, Index, SQLModel, UniqueConstraint, func

from app.models.enums import ChatScopeType


class ChatGroupMap(SQLModel, table=True):
    """Maps an activity or organization scope to one external group."""

    __tablename__ = "chat_group_map"  # type: ignore
    __table_args__ = (
        UniqueConstraint("scope_type", "scope_id", name="uq_chat_group_scope"),
        UniqueConstraint("external_chat_group_id", name="uq_chat_group_external_id"),
        Index("idx_chat_group_scope", "scope_type", "scope_id"),
    )

    id: int | None = Field(default=None, primary_key=True)

    scope_type: ChatScopeType = Field(sa_column_kwargs={"nullable": False})
    scope_id: int = Field(sa_column=Column(Integer, nullable=False))
    external_chat_group_id: str = Field(max_length=128)
    display_name: Optional[str] = Field(default=None, max_length=255)
    is_public: bool = Field(default=True, sa_column=Column(Boolean, nullable=False, server_default="true"))
    created_by_user_id: Optional[str] = Field(
        default=None,
        sa_column=Column(
            String,
            ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )

    created_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), server_default=func.now()),
        default_factory=lambda: datetime.now(timezone.utc),
    )
    updated_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), server_default=func.now()),
        default_factory=lambda: datetime.now(timezone.utc),
    )
