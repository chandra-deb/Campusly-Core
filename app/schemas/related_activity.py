"""
Related-activity schemas - request/response models for activity grouping.

Responses are navigation summaries only. They intentionally exclude
registrations, questionnaires, reviewer lists, and other sensitive settings.

Naming:
- *Request       -> request bodies
- *Response      -> response bodies
- *InfoResponse  -> summary rows
"""
from datetime import datetime
from typing import Optional
from pydantic import BaseModel, Field

from app.models.enums import ActivityStatus


# ==================== Shared ====================

class RelatedActivityInfoResponse(BaseModel):
    """Navigation summary of one related activity."""
    id: int
    title: str
    status: ActivityStatus
    start_date: Optional[datetime] = None
    end_date: Optional[datetime] = None


# ==================== List ====================

class RelatedActivitiesResponse(BaseModel):
    """Other members of the activity's group (the current activity is excluded)."""
    activity_id: int
    group_id: Optional[int] = Field(
        None, description="Null when the activity is standalone"
    )
    total: int = Field(..., description="Count before pagination")
    related_activities: list[RelatedActivityInfoResponse]


# ==================== Link candidates ====================

class LinkCandidateInfoResponse(RelatedActivityInfoResponse):
    """An activity eligible to be linked with the source activity."""
    group_id: Optional[int] = Field(
        None,
        description="Candidate's existing group. If set and the source is ungrouped, "
        "linking makes the source join that whole group.",
    )


class LinkCandidatesResponse(BaseModel):
    activity_id: int
    group_id: Optional[int] = Field(None, description="Source activity's group")
    total: int = Field(..., description="Count before pagination")
    candidates: list[LinkCandidateInfoResponse]


# ==================== Link ====================

class RelatedActivityLinkRequest(BaseModel):
    related_activity_id: int = Field(..., gt=0, description="Activity to link with")


class RelatedActivityLinkResponse(BaseModel):
    activity_id: int = Field(..., description="Source activity ID")
    related_activity_id: int = Field(..., description="Selected activity ID")
    group_id: int = Field(..., description="Resulting shared group ID")
