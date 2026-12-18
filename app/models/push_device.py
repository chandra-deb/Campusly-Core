"""FCM device token storage for authenticated mobile push notifications."""

from datetime import datetime, timezone

from sqlalchemy import Column, DateTime, ForeignKey, String, func
from sqlmodel import Field, Index, SQLModel


class PushDevice(SQLModel, table=True):
    """One FCM registration token bound to an authenticated CAMS user."""

    __tablename__ = "push_devices"  # type: ignore
    __table_args__ = (
        Index("idx_push_devices_user_id", "user_id"),
    )

    token: str = Field(
        sa_column=Column(String(512), primary_key=True),
        description="FCM registration token",
    )
    user_id: str = Field(
        sa_column=Column(
            String,
            ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        description="Owner of the device token (CAMS User.id UUID)",
    )
    platform: str = Field(
        default="android",
        max_length=20,
        description="Client platform that registered the token",
    )
    created_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), server_default=func.now()),
        default_factory=lambda: datetime.now(timezone.utc),
        description="When the token was first registered",
    )
    updated_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), server_default=func.now()),
        default_factory=lambda: datetime.now(timezone.utc),
        description="When the token registration was last refreshed",
    )

    def __repr__(self) -> str:
        return f"<PushDevice(user_id={self.user_id}, platform={self.platform})>"
