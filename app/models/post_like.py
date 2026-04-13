"""Post likes model with idempotent uniqueness per user/post."""

from datetime import datetime, timezone
from typing import TYPE_CHECKING, Optional

from sqlalchemy import DateTime, ForeignKey, Integer, String
from sqlmodel import Column, Field, Index, Relationship, SQLModel, UniqueConstraint, func

if TYPE_CHECKING:
    from app.models.post import Post
    from app.models.user import User


class PostLike(SQLModel, table=True):
    """A like event by a user on a post."""

    __tablename__ = "post_likes"  # type: ignore
    __table_args__ = (
        UniqueConstraint("post_id", "user_id", name="uq_post_like_user"),
        Index("idx_post_likes_post_created", "post_id", "created_at"),
        Index("idx_post_likes_user_created", "user_id", "created_at"),
    )

    id: int | None = Field(default=None, primary_key=True)

    post_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("posts.id", ondelete="CASCADE"),
            nullable=False,
        )
    )
    user_id: str = Field(
        sa_column=Column(
            String,
            ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        )
    )

    created_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), server_default=func.now()),
        default_factory=lambda: datetime.now(timezone.utc),
    )

    post: Optional["Post"] = Relationship(back_populates="likes")
    user: Optional["User"] = Relationship()
