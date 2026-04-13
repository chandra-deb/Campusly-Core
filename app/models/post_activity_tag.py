"""Link table between social posts and activities."""

from datetime import datetime, timezone
from typing import TYPE_CHECKING, Optional

from sqlalchemy import DateTime, ForeignKey, Integer
from sqlmodel import Column, Field, Index, Relationship, SQLModel, UniqueConstraint, func

if TYPE_CHECKING:
    from app.models.activity import Activity
    from app.models.post import Post


class PostActivityTag(SQLModel, table=True):
    """Many-to-many mapping between posts and activities."""

    __tablename__ = "post_activity_tags"  # type: ignore
    __table_args__ = (
        UniqueConstraint("post_id", "activity_id", name="uq_post_activity_tag"),
        Index("idx_post_activity_tags_post", "post_id"),
        Index("idx_post_activity_tags_activity", "activity_id"),
    )

    id: int | None = Field(default=None, primary_key=True)

    post_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("posts.id", ondelete="CASCADE"),
            nullable=False,
        )
    )
    activity_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("activities.id", ondelete="CASCADE"),
            nullable=False,
        )
    )

    created_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), server_default=func.now()),
        default_factory=lambda: datetime.now(timezone.utc),
    )

    post: Optional["Post"] = Relationship(back_populates="activity_tags")
    activity: Optional["Activity"] = Relationship()
