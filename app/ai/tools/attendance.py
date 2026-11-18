"""Create attendance windows through AttendanceService guardrails."""

from datetime import datetime, timezone
from typing import Optional

from pydantic import BaseModel

from app.ai.context import AIRequestContext
from app.ai.tools.base import ToolResult
from app.ai.tools.registry import register
from app.schemas.attendance import (
    AttendanceWindowCreateRequest,
    AttendanceWindowResponse,
)
from app.services.attendance_service import AttendanceService
from app.services.current_activity_service import CurrentActivityService


class CreateAttendanceWindowInput(AttendanceWindowCreateRequest):
    # Inherit the real request schema so its live/scheduled consistency
    # validator runs during registry validation.
    activity_id: Optional[int] = None  # default = resolved current activity


@register
class CreateAttendanceWindow:
    name = "create_attendance_window"
    description = (
        "Create a QR attendance window for the current/upcoming activity and "
        "session. Omit activity_id to resolve them from start/end times."
    )
    input_schema = CreateAttendanceWindowInput
    required_roles = frozenset({"PRESIDENT"})

    async def run(self, args: BaseModel, ctx: AIRequestContext) -> ToolResult:
        activity, session = await CurrentActivityService.resolve_for_org(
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
        if session is None:
            return ToolResult(
                error="No current or upcoming session found for this activity.",
                expected=True,
            )

        request = AttendanceWindowCreateRequest(
            **args.model_dump(exclude={"activity_id"})
        )
        window = await AttendanceService.create_window(
            session=ctx.session,
            session_id=session.id,  # type: ignore[arg-type]
            request=request,
        )
        return ToolResult(
            data=AttendanceWindowResponse.model_validate(window).model_dump(mode="json")
        )
