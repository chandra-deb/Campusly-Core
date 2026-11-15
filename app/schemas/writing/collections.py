"""Collection contracts."""
from pydantic import StrictStr, model_validator
from app.schemas.writing.common import WritingDTO, AuthorSummary, PositiveId, NonNegativeInt, NonNegativeInt32, UTCDateTime


class CreateCollectionRequest(WritingDTO):
    name: StrictStr
    description: StrictStr = ""


class UpdateCollectionRequest(WritingDTO):
    name: StrictStr | None = None
    description: StrictStr | None = None

    @model_validator(mode="after")
    def reject_explicit_nulls(self):
        if any(getattr(self, f) is None for f in self.model_fields_set):
            raise ValueError("Collection fields cannot be null")
        return self


class CollectionResponse(WritingDTO):
    id: PositiveId
    name: str
    description: str
    author: AuthorSummary
    visible_post_count: NonNegativeInt
    created_at: UTCDateTime
    updated_at: UTCDateTime


class CollectionMembershipRequest(WritingDTO):
    position: NonNegativeInt32 | None = None


class CollectionMembershipResponse(CollectionMembershipRequest):
    collection_id: PositiveId
    post_id: PositiveId
