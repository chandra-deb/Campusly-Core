"""Post-media junction model for ordered multi-image post attachments."""

import uuid
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Optional

from sqlalchemy import CheckConstraint, Column, DateTime, ForeignKey, Integer
from sqlmodel import Field, Index, Relationship, SQLModel, UniqueConstraint, func

if TYPE_CHECKING:
    from app.models.media_asset import MediaAsset
    from app.models.post import Post


class PostMediaAsset(SQLModel, table=True):
    """Ordered media references attached to a post."""

    __tablename__ = "post_media_assets"  # type: ignore
    __table_args__ = (
        UniqueConstraint("post_id", "media_asset_id", name="uq_post_media_asset_link"),
        CheckConstraint("order_index >= 0", name="ck_post_media_assets_order_index_nonnegative"),
        Index("idx_post_media_assets_post_order", "post_id", "order_index"),
        Index("idx_post_media_assets_media", "media_asset_id"),
    )

    id: int | None = Field(default=None, primary_key=True)

    post_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("posts.id", ondelete="CASCADE"),
            nullable=False,
        )
    )
    media_asset_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("media_assets.id", ondelete="RESTRICT"),
            nullable=False,
        )
    )
    order_index: int = Field(default=0, ge=0)

    created_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), nullable=False, server_default=func.now()),
        default_factory=lambda: datetime.now(timezone.utc),
    )

    post: Optional["Post"] = Relationship(back_populates="media_links")
    media_asset: Optional["MediaAsset"] = Relationship(back_populates="post_links")

    def __repr__(self) -> str:
        return (
            "<PostMediaAsset("
            f"id={self.id}, post_id={self.post_id}, media_asset_id={self.media_asset_id}, order_index={self.order_index}"
            ")>"
        )
