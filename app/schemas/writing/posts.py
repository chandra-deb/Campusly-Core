"""Post requests and separate public/private projections."""
from typing import Literal
from pydantic import StrictBool, StrictStr, model_validator
from app.schemas.writing.common import (
    WritingDTO, PositiveId, NonNegativeInt, UTCDateTime, AuthorSummary,
    ActivitySummary,
)


class CreatePostRequest(WritingDTO):
    body: StrictStr = ""
    is_anonymous: StrictBool = False
    activity_ids: list[PositiveId] = []


class UpdatePostRequest(WritingDTO):
    expected_version: PositiveId
    body: StrictStr | None = None
    is_anonymous: StrictBool | None = None
    activity_ids: list[PositiveId] | None = None

    @model_validator(mode="after")
    def reject_explicit_nulls(self):
        for field in self.model_fields_set - {"expected_version"}:
            if getattr(self, field) is None:
                raise ValueError(f"{field} cannot be null")
        return self


class PublishPostRequest(WritingDTO):
    expected_version: PositiveId


class PostViewer(WritingDTO):
    has_liked: bool = False
    can_edit: bool = False
    can_delete: bool = False
    can_hide_comments: bool = False


class PublicPostSummary(WritingDTO):
    id: PositiveId
    excerpt: str
    body_char_count: NonNegativeInt
    is_anonymous: bool
    author: AuthorSummary | None
    activities: list[ActivitySummary]
    published_at: UTCDateTime
    edited_at: UTCDateTime | None
    like_count: NonNegativeInt
    read_count: NonNegativeInt
    comment_count: NonNegativeInt
    viewer: PostViewer

    @model_validator(mode="after")
    def anonymous_is_masked(self):
        if self.is_anonymous and (self.author is not None or self.activities):
            raise ValueError("Anonymous public posts must be masked")
        return self


class PublicPostDetail(PublicPostSummary):
    body: str
    read_threshold_seconds: int


class OwnerPostDetail(WritingDTO):
    id: PositiveId
    body: str
    body_char_count: NonNegativeInt
    status: Literal["DRAFT", "PUBLISHED"]
    is_anonymous: bool
    activity_ids: list[PositiveId]
    activities: list[ActivitySummary]
    created_at: UTCDateTime
    updated_at: UTCDateTime
    published_at: UTCDateTime | None
    edited_at: UTCDateTime | None
    hidden_at: UTCDateTime | None
    hidden_reason: str | None
    version: PositiveId
    like_count: NonNegativeInt
    read_count: NonNegativeInt
    comment_count: NonNegativeInt
    can_publish: bool
    next_post_available_at: UTCDateTime


class WritingProfile(WritingDTO):
    author: AuthorSummary
    published_post_count: NonNegativeInt
    collection_count: NonNegativeInt


class LikeResponse(WritingDTO):
    post_id: PositiveId
    has_liked: bool
    like_count: NonNegativeInt


class ReadResponse(WritingDTO):
    post_id: PositiveId
    counted: bool
    read_count: NonNegativeInt
