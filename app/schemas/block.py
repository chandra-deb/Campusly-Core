"""
Block schemas - request/response models for organization student blocks.

Naming:
- *Request       -> request bodies
- *Response      -> response bodies
- *InfoResponse  -> detailed responses with joined data
"""
from datetime import datetime
from typing import Optional
from pydantic import BaseModel, Field, field_validator, model_validator


# Upper bounds on list inputs so one request cannot carry an unbounded payload
MAX_STUDENT_IDS = 500
MAX_SOURCE_ACTIVITIES = 20


# ==================== Shared ====================

class BlockedStudentInfoResponse(BaseModel):
    """Basic identity of a student shown in block lists."""
    student_id: int = Field(..., description="Internal student ID")
    university_id: str = Field(..., description="University student ID")
    name: str
    department: str
    year: int


# ==================== Candidates preview ====================

class BlockCandidateInfoResponse(BlockedStudentInfoResponse):
    """A student who registered in one of the selected source activities."""
    registered_activity_ids: list[int] = Field(
        default_factory=list,
        description="Which of the selected activities this student is registered in",
    )
    already_blocked: bool = Field(
        False,
        description="True if the student already has an active block (they will be skipped)",
    )


class BlockCandidatesResponse(BaseModel):
    source_activity_ids: list[int]
    candidates: list[BlockCandidateInfoResponse]
    total: int


# ==================== Create ====================

class BlockCreateRequest(BaseModel):
    """
    Create a block batch.

    Provide `student_ids` and/or `source_activity_ids`. Students of the source
    activities (REGISTERED only) are added, minus `exclude_student_ids`.
    At least one of `expires_at` / `max_activities` is required.
    """
    student_ids: list[int] = Field(
        default_factory=list,
        max_length=MAX_STUDENT_IDS,
        description="Students to block explicitly",
    )
    source_activity_ids: list[int] = Field(
        default_factory=list,
        max_length=MAX_SOURCE_ACTIVITIES,
        description="Block everyone registered in these activities (of this organization)",
    )
    exclude_student_ids: list[int] = Field(
        default_factory=list,
        max_length=MAX_STUDENT_IDS,
        description="Students to leave out of the source-activity list",
    )
    reason: str = Field(
        ...,
        min_length=3,
        max_length=500,
        description="Shown to the blocked student exactly as typed",
    )
    expires_at: Optional[datetime] = Field(None, description="Block ends at this time (UTC if no timezone)")
    max_activities: Optional[int] = Field(
        None,
        ge=1,
        le=50,
        description="Block ends after this many org activities have closed registration",
    )

    @field_validator("reason")
    @classmethod
    def _strip_reason(cls, value: str) -> str:
        value = value.strip()
        if len(value) < 3:
            raise ValueError("Reason must be at least 3 characters")
        return value

    @model_validator(mode="after")
    def _check_rules(self) -> "BlockCreateRequest":
        if not self.student_ids and not self.source_activity_ids:
            raise ValueError("Provide student_ids and/or source_activity_ids")
        if self.expires_at is None and self.max_activities is None:
            raise ValueError("Provide expires_at and/or max_activities")
        return self


class BlockCreateResponse(BaseModel):
    batch_id: int
    blocked: list[BlockedStudentInfoResponse]
    skipped_already_blocked: list[BlockedStudentInfoResponse]


# ==================== List ====================

class ActiveBlockInfoResponse(BlockedStudentInfoResponse):
    block_id: int
    blocked_at: datetime


class BlockBatchInfoResponse(BaseModel):
    batch_id: int
    reason: str
    expires_at: Optional[datetime]
    max_activities: Optional[int]
    activities_served: int = Field(0, description="How many activities have already used a slot")
    source_activity_ids: list[int]
    created_by: Optional[str]
    created_at: datetime
    students: list[ActiveBlockInfoResponse]


class ActiveBlocksResponse(BaseModel):
    batches: list[BlockBatchInfoResponse]
    total_students: int


# ==================== Unblock ====================

class UnblockBatchRequest(BaseModel):
    """Omit `student_ids` to lift the whole batch."""
    student_ids: Optional[list[int]] = Field(
        None,
        min_length=1,
        max_length=MAX_STUDENT_IDS,
        description="Only lift these students (omit = whole batch)",
    )


class UnblockStudentsRequest(BaseModel):
    student_ids: list[int] = Field(..., min_length=1, max_length=MAX_STUDENT_IDS)


class UnblockResponse(BaseModel):
    batch_id: Optional[int] = None
    lifted_student_ids: list[int]
    lifted_count: int
