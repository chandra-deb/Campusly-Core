"""Schemas for social posts MVP (posts, feed, likes, and activity tags)."""

from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field, HttpUrl, field_validator, model_validator

from app.models.enums import PostStatus, PostType


class PostCreateRequest(BaseModel):
    """Create a student blog post (global post route)."""

    post_type: PostType = Field(..., description="Post type")
    title: str = Field(..., min_length=3, max_length=255)
    content: str = Field(..., min_length=300)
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
    def validate_by_type(self) -> "PostCreateRequest":
        if self.post_type != PostType.BLOG:
            raise ValueError("Use organization route for NOTICE and RECAP posts")

        if len(self.content) > 10000:
            raise ValueError("Blog content must be at most 10000 characters")

        return self


class OrganizationPostCreateRequest(BaseModel):
    """Create an organization post under a specific organization."""

    post_type: PostType = Field(..., description="Must be NOTICE or RECAP")
    title: str = Field(..., min_length=3, max_length=255)
    content: str = Field(..., min_length=300)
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
    title: str
    summary: Optional[str]
    content: str
    cover_image_url: Optional[str]
    status: PostStatus
    organization: Optional[PostOrganizationInfo]
    author: PostAuthorInfo
    linked_activities: list[PostLinkedActivityInfo]
    like_count: int
    liked_by_me: bool
    published_at: Optional[datetime]
    created_at: datetime
    updated_at: datetime


class PostListResponse(BaseModel):
    """Paginated envelope for post feed endpoints."""

    items: list[PostResponse]
    total: int
    skip: int
    limit: int
    has_next: bool


class AddPostActivityTagRequest(BaseModel):
    """Request to link a post with an activity."""

    activity_id: int = Field(..., gt=0)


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

    model_config = {"extra": "forbid"}
