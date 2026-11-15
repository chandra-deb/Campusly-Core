"""Discussion contracts, including privacy-safe tombstones."""
from typing import Literal
from pydantic import StrictStr, model_validator
from app.schemas.writing.common import WritingDTO, PositiveId, NonNegativeInt, UTCDateTime, AuthorSummary


class CreateCommentRequest(WritingDTO):
    body: StrictStr
    parent_id: PositiveId | None = None


class CommentViewer(WritingDTO):
    can_delete: bool = False
    can_hide: bool = False
    can_restore: bool = False


class CommentAuthorProjection(WritingDTO):
    author: AuthorSummary | None
    author_label: Literal["STUDENT", "AUTHOR", "UNAVAILABLE"]
    is_post_author: bool


class CommentResponse(CommentAuthorProjection):
    id: PositiveId
    post_id: PositiveId
    parent_id: PositiveId | None
    body: str | None
    created_at: UTCDateTime
    unavailable: bool
    reply_count: NonNegativeInt
    viewer: CommentViewer

    @model_validator(mode="after")
    def safe_tombstone(self):
        if self.unavailable and (self.body is not None or self.author is not None
                                or self.author_label != "UNAVAILABLE" or self.is_post_author):
            raise ValueError("Unavailable comments must be masked")
        if self.author_label == "AUTHOR" and self.author is not None:
            raise ValueError("Anonymous author replies must be masked")
        return self


class HiddenCommentResponse(CommentResponse):
    author_hidden_at: UTCDateTime


class AuthorHideResponse(WritingDTO):
    comment_id: PositiveId
    author_hidden: bool
    comment_count: NonNegativeInt
