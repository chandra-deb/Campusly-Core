"""Provider identity mapping between CAMS users and Tencent chat users."""

from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import DateTime, ForeignKey, String, Text
from sqlmodel import Column, Field, Index, SQLModel, UniqueConstraint, func

from app.models.enums import ChatIdentityStatus, ChatProviderType


class ChatProviderIdentityMap(SQLModel, table=True):
    """Maps a CAMS user to a provider-side user identifier."""

    __tablename__ = "chat_provider_identity_map"  # type: ignore
    __table_args__ = (
        UniqueConstraint("cams_user_id", "provider", name="uq_chat_identity_user_provider"),
        UniqueConstraint("provider", "provider_user_id", name="uq_chat_identity_provider_user"),
        Index("idx_chat_identity_provider_status", "provider", "status"),
    )

    id: int | None = Field(default=None, primary_key=True)

    cams_user_id: str = Field(
        sa_column=Column(
            String,
            ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    )
    provider: ChatProviderType = Field(
        default=ChatProviderType.TENCENT,
        sa_column_kwargs={"nullable": False},
    )
    provider_user_id: str = Field(max_length=128)
    status: ChatIdentityStatus = Field(
        default=ChatIdentityStatus.ACTIVE,
        sa_column_kwargs={"nullable": False},
    )

    last_auth_issued_at: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    last_profile_synced_at: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    last_profile_sync_error: Optional[str] = Field(
        default=None,
        sa_column=Column(Text, nullable=True),
    )
    created_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), server_default=func.now()),
        default_factory=lambda: datetime.now(timezone.utc),
    )
    updated_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), server_default=func.now()),
        default_factory=lambda: datetime.now(timezone.utc),
    )
