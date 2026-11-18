"""Read-only registration reporting for the current/organization activity."""

from datetime import datetime, timezone
from typing import Optional

from pydantic import BaseModel
from sqlmodel import func, select

from app.ai.context import AIRequestContext
from app.ai.tools.base import ToolResult
from app.ai.tools.registry import register
from app.models.activity_registration import ActivityRegistration
from app.services.current_activity_service import CurrentActivityService


class GetRegistrationSummaryInput(BaseModel):
    activity_id: Optional[int] = None  # default = resolved current activity


@register
class GetRegistrationSummary:
    name = "get_registration_summary"
    description = (
        "Summarize registration counts by status for the current/upcoming "
        "activity of this organization."
    )
    input_schema = GetRegistrationSummaryInput
    required_roles = frozenset({"PRESIDENT"})

    async def run(self, args: BaseModel, ctx: AIRequestContext) -> ToolResult:
        activity, _session = await CurrentActivityService.resolve_for_org(
            ctx.session,
            org_id=ctx.active_org_id,
            activity_id=args.activity_id,  # type: ignore[attr-defined]
            now=datetime.now(timezone.utc),
        )
        if activity is None:
            return ToolResult(
                error="No current or upcoming activity found; specify activity_id.",
                expected=True,
            )

        result = await ctx.session.exec(
            select(ActivityRegistration.status, func.count(ActivityRegistration.id))
            .where(ActivityRegistration.activity_id == activity.id)
            .group_by(ActivityRegistration.status)
        )
        by_status = {
            getattr(status, "value", status): count for status, count in result.all()
        }
        return ToolResult(
            data={
                "activity_id": activity.id,
                "activity_title": activity.title,
                "total": sum(by_status.values()),
                "by_status": by_status,
            }
        )
