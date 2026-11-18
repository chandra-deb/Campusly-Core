"""Read-only tools over ActivityService and the current-activity resolver."""

from datetime import datetime, timezone
from typing import Optional

from pydantic import BaseModel, Field

from app.ai.context import AIRequestContext
from app.ai.tools.base import ToolResult
from app.ai.tools.registry import register
from app.models.activity import Activity
from app.models.enums import ActivityStatus
from app.schemas.activity import ActivityResponse, ActivitySessionResponse
from app.services.activity_service import ActivityService
from app.services.current_activity_service import CurrentActivityService


class ListActivitiesInput(BaseModel):
    skip: int = Field(default=0, ge=0)
    limit: int = Field(default=20, ge=1, le=100)
    status: Optional[ActivityStatus] = None
    # org_id is always injected from ctx, never accepted from the model.


@register
class ListActivities:
    name = "list_activities"
    description = (
        "List this organization's activities. Optionally filter by status. "
        "Organization scope is fixed by the verified request context."
    )
    input_schema = ListActivitiesInput
    required_roles = frozenset({"PRESIDENT"})

    async def run(self, args: BaseModel, ctx: AIRequestContext) -> ToolResult:
        activities = await ActivityService.list_activities(
            ctx.session,
            skip=args.skip,  # type: ignore[attr-defined]
            limit=args.limit,  # type: ignore[attr-defined]
            status=args.status,  # type: ignore[attr-defined]
            org_id=ctx.active_org_id,
        )
        return ToolResult(
            data={
                "activities": [
                    ActivityResponse.model_validate(a).model_dump(mode="json")
                    for a in activities
                ]
            }
        )


class GetActivityInput(BaseModel):
    activity_id: int


@register
class GetActivity:
    name = "get_activity"
    description = "Get one activity belonging to this organization by its ID."
    input_schema = GetActivityInput
    required_roles = frozenset({"PRESIDENT"})

    async def run(self, args: BaseModel, ctx: AIRequestContext) -> ToolResult:
        activity = await ctx.session.get(
            Activity, args.activity_id  # type: ignore[attr-defined]
        )
        if activity is None or activity.org_id != ctx.active_org_id:
            return ToolResult(
                error="Activity not found in this organization", expected=True
            )
        return ToolResult(data=ActivityResponse.model_validate(activity).model_dump(mode="json"))


class GetCurrentActivityInput(BaseModel):
    activity_id: Optional[int] = None  # explicit override; default = resolve by time


@register
class GetCurrentActivity:
    name = "get_current_activity"
    description = (
        "Read-only: show which activity and session are currently happening or "
        "next upcoming, inferred from start/end times (status is not used)."
    )
    input_schema = GetCurrentActivityInput
    required_roles = frozenset({"PRESIDENT"})

    async def run(self, args: BaseModel, ctx: AIRequestContext) -> ToolResult:
        activity, session = await CurrentActivityService.resolve_for_org(
            ctx.session,
            org_id=ctx.active_org_id,
            activity_id=args.activity_id,  # type: ignore[attr-defined]
            now=datetime.now(timezone.utc),
        )
        if activity is None:
            return ToolResult(error="No current or upcoming activity found.", expected=True)
        return ToolResult(
            data={
                "activity": ActivityResponse.model_validate(activity).model_dump(mode="json"),
                "session": (
                    ActivitySessionResponse.model_validate(session).model_dump(mode="json")
                    if session is not None
                    else None
                ),
            }
        )
