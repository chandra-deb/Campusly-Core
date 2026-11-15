"""Shared allowlisted writing DTOs."""
from datetime import datetime, timezone
from typing import Annotated, Generic, TypeVar

from pydantic import BaseModel, ConfigDict, Field, PlainSerializer, AfterValidator, model_validator


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Timezone-aware timestamp required")
    return value.astimezone(timezone.utc)


UTCDateTime = Annotated[datetime, AfterValidator(_utc), PlainSerializer(
    lambda v: v.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
    return_type=str, when_used="json")]
PositiveId = Annotated[int, Field(strict=True, gt=0)]
NonNegativeInt = Annotated[int, Field(strict=True, ge=0)]
# PostgreSQL INTEGER is signed 32-bit; bound write inputs before they reach SQL.
NonNegativeInt32 = Annotated[int, Field(strict=True, ge=0, le=2**31 - 1)]


class WritingDTO(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=False)


class EmptyRequest(WritingDTO):
    pass


class AuthorSummary(WritingDTO):
    student_id: PositiveId
    name: str


class ActivitySummary(WritingDTO):
    activity_id: PositiveId | None
    title: str
    unavailable: bool

    @model_validator(mode="after")
    def safe_availability(self):
        if self.unavailable:
            if self.activity_id is not None or self.title != "Activity unavailable":
                raise ValueError("Unavailable activity metadata must be masked")
        elif self.activity_id is None:
            raise ValueError("Readable activities require an ID")
        return self

    @classmethod
    def unavailable_activity(cls):
        return cls(activity_id=None, title="Activity unavailable", unavailable=True)


class EligibleActivity(WritingDTO):
    activity_id: PositiveId
    title: str


class WritingLimits(WritingDTO):
    body_min_chars: int = 500
    body_max_chars: int = 10000
    comment_min_chars: int = 50
    comment_max_chars: int = 2000
    max_activity_links: int = 3


class WritingConfig(WritingDTO):
    enabled: bool
    limits: WritingLimits
    read_chars_per_minute: int = 600


class WritingState(WritingDTO):
    server_now: UTCDateTime
    can_publish: bool
    next_post_available_at: UTCDateTime
    limits: WritingLimits


T = TypeVar("T")


class Page(WritingDTO, Generic[T]):
    items: list[T]
    next_cursor: str | None
    has_more: bool


class WritingErrorDetails(WritingDTO):
    code: str
    field: str | None = None
    normalized_length: int | None = None
    min: int | None = None
    max: int | None = None
    server_now: UTCDateTime | None = None
    next_post_available_at: UTCDateTime | None = None
    activity_ids: list[PositiveId] | None = None


class WritingError(WritingDTO):
    error: str
    message: str
    details: WritingErrorDetails
