"""Comment model for social posts with single-level discussions only."""

from datetime import datetime, timezone
from typing import TYPE_CHECKING, Optional

from sqlalchemy import DateTime, ForeignKey, Integer, String
from sqlmodel import Column, Field, Index, Relationship, SQLModel, func

if TYPE_CHECKING:
    from app.models.post import Post
    from app.models.user import User


class PostComment(SQLModel, table=True):
    """Top-level comment attached to a post."""

    __tablename__ = "post_comments"  # type: ignore
    __table_args__ = (
        Index("idx_post_comments_post_created", "post_id", "created_at"),
        Index("idx_post_comments_author_created", "author_user_id", "created_at"),
    )

    id: int | None = Field(default=None, primary_key=True)
    post_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("posts.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    )
    author_user_id: str = Field(
        sa_column=Column(
            String,
            ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    )
    content: str = Field(max_length=1000)
    created_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), server_default=func.now()),
        default_factory=lambda: datetime.now(timezone.utc),
    )
    updated_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now()),
        default_factory=lambda: datetime.now(timezone.utc),
    )

    post: Optional["Post"] = Relationship(back_populates="comments")
    author: Optional["User"] = Relationship()

    def __repr__(self) -> str:
        return f"<PostComment(id={self.id}, post_id={self.post_id}, author_user_id={self.author_user_id})>"
