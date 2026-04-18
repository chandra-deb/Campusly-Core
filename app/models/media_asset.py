"""Media Asset model for decouple Cloudflare R2 uploads."""

import uuid
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Optional

from sqlalchemy import Column, DateTime, ForeignKey, Integer, String
from sqlmodel import Field, Index, Relationship, SQLModel, func

from app.models.enums import MediaStatus

if TYPE_CHECKING:
    from app.models.activity import Activity
    from app.models.organization import Organization
    from app.models.post_media_asset import PostMediaAsset
    from app.models.stamp_rule import StampRule
    from app.models.user import User


class MediaAsset(SQLModel, table=True):
    """
    Source of truth for files uploaded to Cloudflare R2 via presigned URLs.
    Can be tied to specific users, organizations, or activities.
    """
    __tablename__ = "media_assets"  # type: ignore
    __table_args__ = (
        Index("idx_media_status_created", "status", "created_at"),
        Index("idx_media_uploader_status", "uploaded_by_user_id", "status"),
        Index("idx_media_org_activity", "organization_id", "activity_id", "status"),
    )

    # Use UUID for ID, making it safe to use as part of the storage filename to prevent guessing
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)

    # File Metadata
    original_filename: str = Field(max_length=255)
    file_size_bytes: int = Field()
    content_type: str = Field(max_length=100)  # e.g., 'image/jpeg'

    # Storage Information
    bucket_path: str = Field(max_length=500, description="The R2 object key / path")
    public_url: str = Field(max_length=500, description="The Cloudflare Content Delivery Network URL")

    # Lifecycle Status
    status: MediaStatus = Field(
        default=MediaStatus.PENDING,
        sa_column_kwargs={"nullable": False},
        index=True,
    )

    # WHO uploaded it?
    uploaded_by_user_id: str = Field(
        sa_column=Column(
            String,
            ForeignKey("users.id", ondelete="SET NULL"),
            index=True,
            nullable=True,
        )
    )

    # ON BEHALF OF who? (If null, it is an individual upload)
    organization_id: Optional[int] = Field(
        default=None,
        sa_column=Column(
            Integer,
            ForeignKey("organizations.id", ondelete="CASCADE"),
            index=True,
            nullable=True,
        )
    )

    # TIED TO which activity? (For building activity-specific galleries/recaps)
    activity_id: Optional[int] = Field(
        default=None,
        sa_column=Column(
            Integer,
            ForeignKey("activities.id", ondelete="SET NULL"),
            index=True,
            nullable=True,
        )
    )

    # Timestamps
    created_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), server_default=func.now()),
        default_factory=lambda: datetime.now(timezone.utc),
    )
    updated_at: datetime = Field(
        sa_column=Column(
            DateTime(timezone=True),
            server_default=func.now(),
            onupdate=func.now(),
        ),
        default_factory=lambda: datetime.now(timezone.utc),
    )

    # Relationships
    uploader: Optional["User"] = Relationship(
        sa_relationship_kwargs={"foreign_keys": "[MediaAsset.uploaded_by_user_id]"}
    )
    organization: Optional["Organization"] = Relationship(
        sa_relationship_kwargs={"foreign_keys": "[MediaAsset.organization_id]"}
    )
    activity: Optional["Activity"] = Relationship(
        sa_relationship_kwargs={"foreign_keys": "[MediaAsset.activity_id]"}
    )
    post_links: list["PostMediaAsset"] = Relationship(back_populates="media_asset")
    stamp_rules: list["StampRule"] = Relationship(
        back_populates="stamp_image_asset",
        sa_relationship_kwargs={"foreign_keys": "[StampRule.stamp_image_asset_id]"}
    )

    def __repr__(self) -> str:
        return f"<MediaAsset(id={self.id}, status={self.status}, path={self.bucket_path})>"
