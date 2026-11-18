"""Create unpublished activity drafts via ActivityService."""

from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field, ValidationError as PydanticValidationError

from app.ai.context import AIRequestContext
from app.ai.tools.base import ToolResult
from app.ai.tools.registry import register
from app.models.enums import AcademicLevel, ActivityType, PlatformType
from app.schemas.activity import ActivityCreateRequest, ActivityResponse
from app.services.activity_service import ActivityService


class CreateActivityDraftInput(BaseModel):
    """Fields the model may fill. ``org_id`` is injected from ctx, never here."""

    title: str = Field(..., min_length=3, max_length=255)
    type: ActivityType
    description: Optional[str] = None
    category: Optional[str] = Field(None, max_length=100)
    max_participants: Optional[int] = Field(None, gt=0)
    has_waitlist: bool = False
    waitlist_max: Optional[int] = Field(None, gt=0)
    requires_approval: bool = False
    questionnaire_schema: dict = Field(default_factory=dict)
    reviewer_emails: list[str] = Field(default_factory=list)
    registration_open: Optional[datetime] = None
    registration_close: Optional[datetime] = None
    start_date: Optional[datetime] = None
    end_date: Optional[datetime] = None
    priority_departments: list[str] = Field(default_factory=list)
    priority_academic_levels: list[AcademicLevel] = Field(default_factory=list)
    required_platform_for_competition: Optional[PlatformType] = None


@register
class CreateActivityDraft:
    name = "create_activity_draft"
    description = (
        "Create an unpublished DRAFT activity for the president's organization. "
        "Publishing is a separate user action and is never done by this tool."
    )
    input_schema = CreateActivityDraftInput
    required_roles = frozenset({"PRESIDENT"})

    async def run(self, args: BaseModel, ctx: AIRequestContext) -> ToolResult:
        try:
            request = ActivityCreateRequest(
                **args.model_dump(),
                org_id=ctx.active_org_id,
            )
        except PydanticValidationError as exc:
            return ToolResult(error=f"Invalid activity fields: {exc}", expected=True)

        draft = await ActivityService.create_activity(
            session=ctx.session,
            request=request,
            created_by_user_id=ctx.user_id,
        )
        return ToolResult(
            data=ActivityResponse.model_validate(draft).model_dump(mode="json")
        )
