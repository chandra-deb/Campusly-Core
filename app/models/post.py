"""Social post model for organization notices/recaps and student blogs."""

from datetime import datetime, timezone
from typing import TYPE_CHECKING, Optional

from sqlalchemy import DateTime, ForeignKey, Integer, String
from sqlmodel import Column, Field, Index, Relationship, SQLModel, func

from app.models.enums import PostStatus, PostType

if TYPE_CHECKING:
    from app.models.activity import Activity
    from app.models.post_media_asset import PostMediaAsset
    from app.models.organization import Organization
    from app.models.post_activity_tag import PostActivityTag
    from app.models.post_comment import PostComment
    from app.models.post_like import PostLike
    from app.models.user import User


class Post(SQLModel, table=True):
    """Social content item authored by students or organizations."""

    __tablename__ = "posts"  # type: ignore
    __table_args__ = (
        Index("idx_posts_status_created", "status", "created_at"),
        Index("idx_posts_status_published", "status", "published_at"),
        Index("idx_posts_org_status_created", "organization_id", "status", "created_at"),
        Index("idx_posts_post_type", "post_type"),
        Index("idx_posts_type_status_created", "post_type", "status", "created_at"),
    )

    id: int | None = Field(default=None, primary_key=True)

    author_user_id: str = Field(
        sa_column=Column(
            String,
            ForeignKey("users.id", ondelete="CASCADE"),
            index=True,
            nullable=False,
        )
    )
    updated_by_user_id: Optional[str] = Field(
        default=None,
        sa_column=Column(
            String,
            ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    organization_id: Optional[int] = Field(
        default=None,
        sa_column=Column(
            Integer,
            ForeignKey("organizations.id", ondelete="SET NULL"),
            index=True,
            nullable=True,
        ),
    )

    post_type: PostType = Field(sa_column_kwargs={"nullable": False}, index=True)
    title: Optional[str] = Field(default=None, max_length=255)
    summary: Optional[str] = Field(default=None, max_length=500)
    content: str = Field()
    cover_image_url: Optional[str] = Field(default=None, max_length=500)

    status: PostStatus = Field(
        default=PostStatus.DRAFT,
        sa_column_kwargs={"nullable": False},
        index=True,
    )

    published_at: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    created_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), server_default=func.now()),
        default_factory=lambda: datetime.now(timezone.utc),
    )
    updated_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), server_default=func.now()),
        default_factory=lambda: datetime.now(timezone.utc),
    )

    author: Optional["User"] = Relationship(
        sa_relationship_kwargs={"foreign_keys": "[Post.author_user_id]"}
    )
    updated_by: Optional["User"] = Relationship(
        sa_relationship_kwargs={"foreign_keys": "[Post.updated_by_user_id]"}
    )
    organization: Optional["Organization"] = Relationship()
    activity_tags: list["PostActivityTag"] = Relationship(back_populates="post")
    comments: list["PostComment"] = Relationship(
        back_populates="post",
        sa_relationship_kwargs={"cascade": "all, delete-orphan"},
    )
    likes: list["PostLike"] = Relationship(back_populates="post")
    media_links: list["PostMediaAsset"] = Relationship(back_populates="post")

    def __repr__(self) -> str:
        return f"<Post(id={self.id}, type={self.post_type}, status={self.status})>"
