"""Latest synced membership status for a user in a mapped chat group."""

from datetime import datetime, timezone

from sqlalchemy import DateTime, ForeignKey, Integer, String
from sqlmodel import Column, Field, Index, SQLModel, UniqueConstraint, func

from app.models.enums import ChatMembershipStatus


class ChatGroupMembershipState(SQLModel, table=True):
    """Membership state snapshot used for deterministic reconciliation."""

    __tablename__ = "chat_group_membership_state"  # type: ignore
    __table_args__ = (
        UniqueConstraint("chat_group_map_id", "cams_user_id", name="uq_chat_membership_group_user"),
        Index("idx_chat_membership_group_status", "chat_group_map_id", "membership_status"),
        Index("idx_chat_membership_user_status", "cams_user_id", "membership_status"),
    )

    id: int | None = Field(default=None, primary_key=True)

    chat_group_map_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("chat_group_map.id", ondelete="CASCADE"),
            nullable=False,
        )
    )
    cams_user_id: str = Field(
        sa_column=Column(
            String,
            ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    )
    membership_status: ChatMembershipStatus = Field(
        default=ChatMembershipStatus.JOINED,
        sa_column_kwargs={"nullable": False},
    )
    last_synced_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), server_default=func.now()),
        default_factory=lambda: datetime.now(timezone.utc),
    )
    created_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), server_default=func.now()),
        default_factory=lambda: datetime.now(timezone.utc),
    )
    updated_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), server_default=func.now()),
        default_factory=lambda: datetime.now(timezone.utc),
    )
