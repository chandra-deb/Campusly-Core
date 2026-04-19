"""Schemas for social posts MVP (posts, feed, likes, and activity tags)."""

from datetime import datetime
import uuid
from typing import Optional

from pydantic import BaseModel, Field, HttpUrl, field_validator, model_validator

from app.models.enums import PostStatus, PostType


class PostCreateRequest(BaseModel):
    """Create a student post (BLOG or MOMENT)."""

    post_type: PostType = Field(..., description="Post type")
    title: Optional[str] = Field(default=None, min_length=3, max_length=255)
    content: Optional[str] = Field(default=None)
    cover_image_url: Optional[HttpUrl] = Field(default=None)
    media_asset_ids: list[uuid.UUID] = Field(default_factory=list)
    activity_id: Optional[int] = Field(default=None, gt=0)

    @field_validator("title")
    @classmethod
    def validate_title(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        title = value.strip()
        if not title:
            raise ValueError("Title cannot be empty")
        return title

    @field_validator("content")
    @classmethod
    def validate_content(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        content = value.strip()
        if not content:
            return None
        return content

    @model_validator(mode="after")
    def validate_by_type(self) -> "PostCreateRequest":
        if self.post_type in (PostType.NOTICE, PostType.RECAP):
            raise ValueError("Use organization route for NOTICE and RECAP posts")

        if self.post_type == PostType.BLOG:
            if not self.title:
                raise ValueError("Title is required for BLOG posts")

            if not self.content:
                raise ValueError("Content is required for BLOG posts")

            if len(self.content) > 10000:
                raise ValueError("Blog content must be at most 10000 characters")

            if self.activity_id is not None:
                raise ValueError("activity_id is only allowed for MOMENT posts")

            if len(self.media_asset_ids) > 10:
                raise ValueError("A post can include at most 10 media assets")

            return self

        if self.post_type == PostType.MOMENT:
            if self.content is not None and len(self.content) > 1000:
                raise ValueError("Moment content must be at most 1000 characters")

            if self.activity_id is None:
                raise ValueError("activity_id is required for MOMENT posts")

            if len(self.media_asset_ids) < 1:
                raise ValueError("MOMENT posts require at least one media asset")

            if len(self.media_asset_ids) > 10:
                raise ValueError("MOMENT posts can include at most 10 media assets")

            if len(set(self.media_asset_ids)) != len(self.media_asset_ids):
                raise ValueError("Duplicate media_asset_ids are not allowed")

            return self

        raise ValueError("Unsupported post type")


class OrganizationPostCreateRequest(BaseModel):
    """Create an organization post under a specific organization."""

    post_type: PostType = Field(..., description="Must be NOTICE or RECAP")
    title: str = Field(..., min_length=3, max_length=255)
    content: str = Field(..., min_length=1)
    cover_image_url: Optional[HttpUrl] = Field(default=None)

    @field_validator("title")
    @classmethod
    def validate_title(cls, value: str) -> str:
        title = value.strip()
        if not title:
            raise ValueError("Title cannot be empty")
        return title

    @field_validator("content")
    @classmethod
    def validate_content(cls, value: str) -> str:
        content = value.strip()
        if not content:
            raise ValueError("Content cannot be empty")
        return content

    @model_validator(mode="after")
    def validate_by_type(self) -> "OrganizationPostCreateRequest":
        if self.post_type not in (PostType.NOTICE, PostType.RECAP):
            raise ValueError("Organization posts must be NOTICE or RECAP")

        if len(self.content) > 5000:
            raise ValueError("Notice/recap content must be at most 5000 characters")

        return self


class PostUpdateRequest(BaseModel):
    """Update an existing post."""

    title: Optional[str] = Field(default=None, min_length=3, max_length=255)
    content: Optional[str] = Field(default=None, min_length=300)
    cover_image_url: Optional[HttpUrl] = Field(default=None)

    @field_validator("title")
    @classmethod
    def validate_title(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        title = value.strip()
        if not title:
            raise ValueError("Title cannot be empty")
        return title

    @field_validator("content")
    @classmethod
    def validate_content(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        content = value.strip()
        if not content:
            raise ValueError("Content cannot be empty")
        return content


class PostAuthorInfo(BaseModel):
    """Minimal author info for feed/detail rendering."""

    user_id: str
    name: str
    avatar_url: str | None = None


class PostOrganizationInfo(BaseModel):
    """Minimal organization info for org posts."""

    id: int
    name: str
    logo_url: Optional[str] = None


class PostLinkedActivityInfo(BaseModel):
    """Activity preview info attached to a post."""

    id: int
    title: str
    start_date: Optional[datetime] = None
    end_date: Optional[datetime] = None
    organization: Optional[PostOrganizationInfo] = None


class PostMediaAssetInfo(BaseModel):
    """Ordered media metadata attached to a post."""

    asset_id: str
    public_url: str
    content_type: str
    file_size_bytes: int
    order_index: int


class PostCommentCreateRequest(BaseModel):
    """Create a top-level comment on a post."""

    content: str = Field(..., min_length=1, max_length=1000)

    @field_validator("content")
    @classmethod
    def validate_content(cls, value: str) -> str:
        content = value.strip()
        if not content:
            raise ValueError("Content cannot be empty")
        return content


class PostCommentUpdateRequest(BaseModel):
    """Update a top-level comment on a post."""

    content: str = Field(..., min_length=1, max_length=1000)

    @field_validator("content")
    @classmethod
    def validate_content(cls, value: str) -> str:
        content = value.strip()
        if not content:
            raise ValueError("Content cannot be empty")
        return content


class RecentRegisteredActivityResponse(BaseModel):
    """Minimal activity payload for student tag picker shortcuts."""

    id: int
    title: str
    start_date: Optional[datetime] = None
    end_date: Optional[datetime] = None
    registered_at: datetime
    organization: Optional[PostOrganizationInfo] = None


class PostResponse(BaseModel):
    """Post response DTO."""

    id: int
    post_type: PostType
    title: Optional[str]
    summary: Optional[str]
    content: str
    cover_image_url: Optional[str]
    images: list[str] = Field(default_factory=list)
    media_assets: list[PostMediaAssetInfo] = Field(default_factory=list)
    status: PostStatus
    organization: Optional[PostOrganizationInfo]
    author: PostAuthorInfo
    linked_activities: list[PostLinkedActivityInfo]
    like_count: int
    comment_count: int
    liked_by_me: bool
    published_at: Optional[datetime]
    created_at: datetime
    updated_at: datetime


class PostCommentResponse(BaseModel):
    """Comment response DTO."""

    id: int
    post_id: int
    content: str
    author: PostAuthorInfo
    created_at: datetime
    updated_at: datetime


class PostDetailResponse(PostResponse):
    """Detailed post response including comments."""

    comments: list[PostCommentResponse] = Field(default_factory=list)


class PostListResponse(BaseModel):
    """Paginated envelope for post feed endpoints."""

    items: list[PostResponse]
    total: Optional[int] = None
    skip: int = 0
    limit: int
    next_cursor: Optional[str] = None
    has_next: bool


class AddPostActivityTagRequest(BaseModel):
    """Request to link a post with an activity."""

    activity_id: int = Field(..., gt=0)


class AddPostMediaAssetsRequest(BaseModel):
    """Request to append media assets to an existing post."""

    media_asset_ids: list[uuid.UUID] = Field(..., min_length=1, max_length=10)

    @model_validator(mode="after")
    def validate_unique_media_ids(self) -> "AddPostMediaAssetsRequest":
        if len(set(self.media_asset_ids)) != len(self.media_asset_ids):
            raise ValueError("Duplicate media_asset_ids are not allowed")
        return self


class ReorderPostMediaAssetsRequest(BaseModel):
    """Request to reorder all media assets for a post."""

    ordered_media_asset_ids: list[uuid.UUID] = Field(..., min_length=1, max_length=10)

    @model_validator(mode="after")
    def validate_unique_ordered_ids(self) -> "ReorderPostMediaAssetsRequest":
        if len(set(self.ordered_media_asset_ids)) != len(self.ordered_media_asset_ids):
            raise ValueError("ordered_media_asset_ids must not contain duplicates")
        return self


class PostLikeActionResponse(BaseModel):
    """Like/unlike action response."""

    post_id: int
    liked: bool
    like_count: int


class PostListFilters(BaseModel):
    """Validated query filters for service-layer listing."""

    post_type: Optional[PostType] = None
    organization_id: Optional[int] = None
    activity_id: Optional[int] = None
    created_after: Optional[datetime] = None
    include_moments: bool = False

    model_config = {"extra": "forbid"}
