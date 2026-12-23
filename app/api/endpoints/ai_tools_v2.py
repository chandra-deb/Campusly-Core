"""Root-mounted internal `/ai-tools/v2/*` FastAPI router (`AI -> Core`).

Strictly read-only + dry-run validation. Never mounted under `/api`.
Enforces `AI -> Core` Ed25519 JWT authentication (`aud: campusly-core-ai-tools-v1`),
exact per-route scopes, mandatory `X-Campusly-Actor-Id` on user-scoped routes,
`C6` `PermissionService`, and `Cache-Control: no-store`.
"""
from __future__ import annotations

from datetime import date
from typing import Annotated, Optional

from fastapi import APIRouter, Depends, Header, Query, Response, status
from fastapi.responses import JSONResponse

from app.ai.runtime import require_ai_enabled
from app.ai.tokens import AIToolClaims
from app.api.endpoints.ai_tools import _AIToolAuthError, require_ai_scope
from app.exceptions import AuthorizationError, NotFoundError, ValidationError
from app.models.enums import ActivityStatus
from app.schemas.ai_tools_v2 import (
    ActivityAttendanceReportOut,
    OrgActivitiesListOut,
    OrgAttendanceReportOut,
    OrganizerActivityDetailOut,
    OrganizerContextOut,
    StudentSearchOut,
    ValidateProposalInput,
    ValidateProposalOut,
)
from app.services.ai_tools_v2_service import AIToolsV2Service

router = APIRouter(
    prefix="/ai-tools/v2",
    tags=["AI Tools V2 (Internal Read-Only)"],
    dependencies=[Depends(require_ai_enabled)],
)


def get_ai_tools_v2_service() -> AIToolsV2Service:
    return AIToolsV2Service()


def require_actor_id(
    x_campusly_actor_id: Annotated[Optional[str], Header(alias="X-Campusly-Actor-Id")] = None,
) -> str:
    """Require non-blank `X-Campusly-Actor-Id` header (`400 actor_required` if absent)."""
    if not isinstance(x_campusly_actor_id, str) or not x_campusly_actor_id.strip():
        raise _AIToolAuthError(
            status.HTTP_400_BAD_REQUEST,
            "actor_required",
            "Missing required X-Campusly-Actor-Id header",
        )
    return x_campusly_actor_id.strip()


def _error_json(status_code: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={"error": code, "message": message},
        headers={"Cache-Control": "no-store"},
    )


@router.get("/users/{user_id}/context", response_model=OrganizerContextOut)
async def get_user_context(
    user_id: str,
    response: Response,
    _claims: Annotated[AIToolClaims, Depends(require_ai_scope("users:context"))],
    service: Annotated[AIToolsV2Service, Depends(get_ai_tools_v2_service)],
    x_campusly_actor_id: Annotated[Optional[str], Header(alias="X-Campusly-Actor-Id")] = None,
) -> OrganizerContextOut | JSONResponse:
    actor_header = x_campusly_actor_id.strip() if isinstance(x_campusly_actor_id, str) and x_campusly_actor_id.strip() else None
    try:
        ctx = await service.get_user_context(user_id=user_id, actor_id=actor_header)
    except AuthorizationError as exc:
        return _error_json(status.HTTP_403_FORBIDDEN, "permission_denied", exc.message)
    if ctx is None:
        return _error_json(status.HTTP_404_NOT_FOUND, "user_not_found", "User not found")
    response.headers["Cache-Control"] = "no-store"
    return ctx


@router.get("/orgs/{org_id}/activities", response_model=OrgActivitiesListOut)
async def list_org_activities(
    org_id: int,
    response: Response,
    _claims: Annotated[AIToolClaims, Depends(require_ai_scope("activities:manage_read"))],
    actor_id: Annotated[str, Depends(require_actor_id)],
    service: Annotated[AIToolsV2Service, Depends(get_ai_tools_v2_service)],
    q: Annotated[Optional[str], Query(max_length=128)] = None,
    statuses: Annotated[Optional[str], Query()] = None,
    session_date: Annotated[Optional[date], Query()] = None,
    from_date: Annotated[Optional[date], Query()] = None,
    to_date: Annotated[Optional[date], Query()] = None,
    upcoming_only: Annotated[bool, Query()] = False,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
) -> OrgActivitiesListOut | JSONResponse:
    parsed_statuses: Optional[list[ActivityStatus]] = None
    if statuses is not None and statuses.strip():
        parsed_statuses = []
        for raw_part in statuses.split(","):
            tok = raw_part.strip().upper()
            if not tok:
                continue
            try:
                parsed_statuses.append(ActivityStatus(tok))
            except ValueError:
                return _error_json(
                    status.HTTP_422_UNPROCESSABLE_ENTITY,
                    "invalid_status",
                    f"Invalid activity status: {raw_part!r}",
                )

    try:
        out = await service.list_org_activities(
            actor_id=actor_id,
            org_id=org_id,
            q=q,
            statuses=parsed_statuses,
            session_date=session_date,
            from_date=from_date,
            to_date=to_date,
            upcoming_only=upcoming_only,
            limit=limit,
        )
    except AuthorizationError as exc:
        return _error_json(status.HTTP_403_FORBIDDEN, "permission_denied", exc.message)
    response.headers["Cache-Control"] = "no-store"
    return out


@router.get("/activities/{activity_id}", response_model=OrganizerActivityDetailOut)
async def get_organizer_activity_detail(
    activity_id: int,
    response: Response,
    _claims: Annotated[AIToolClaims, Depends(require_ai_scope("activities:manage_read"))],
    actor_id: Annotated[str, Depends(require_actor_id)],
    service: Annotated[AIToolsV2Service, Depends(get_ai_tools_v2_service)],
) -> OrganizerActivityDetailOut | JSONResponse:
    try:
        out = await service.get_organizer_activity_detail(
            actor_id=actor_id,
            activity_id=activity_id,
        )
    except AuthorizationError as exc:
        return _error_json(status.HTTP_403_FORBIDDEN, "permission_denied", exc.message)
    if out is None:
        return _error_json(
            status.HTTP_404_NOT_FOUND, "activity_not_found", "Activity not found"
        )
    response.headers["Cache-Control"] = "no-store"
    return out


@router.get(
    "/activities/{activity_id}/attendance-report",
    response_model=ActivityAttendanceReportOut,
)
async def get_activity_attendance_report(
    activity_id: int,
    response: Response,
    _claims: Annotated[AIToolClaims, Depends(require_ai_scope("attendance:read"))],
    actor_id: Annotated[str, Depends(require_actor_id)],
    service: Annotated[AIToolsV2Service, Depends(get_ai_tools_v2_service)],
    session_id: Annotated[Optional[int], Query(ge=1)] = None,
    session_date: Annotated[Optional[date], Query()] = None,
    include_unscanned_window_id: Annotated[Optional[int], Query(ge=1)] = None,
) -> ActivityAttendanceReportOut | JSONResponse:
    try:
        out = await service.get_activity_attendance_report(
            actor_id=actor_id,
            activity_id=activity_id,
            session_id=session_id,
            session_date=session_date,
            include_unscanned_window_id=include_unscanned_window_id,
        )
    except AuthorizationError as exc:
        return _error_json(status.HTTP_403_FORBIDDEN, "permission_denied", exc.message)
    except NotFoundError as exc:
        return _error_json(status.HTTP_404_NOT_FOUND, "not_found", exc.message)
    response.headers["Cache-Control"] = "no-store"
    return out


@router.get(
    "/orgs/{org_id}/attendance-report",
    response_model=OrgAttendanceReportOut,
)
async def get_org_attendance_report(
    org_id: int,
    response: Response,
    _claims: Annotated[AIToolClaims, Depends(require_ai_scope("attendance:read"))],
    actor_id: Annotated[str, Depends(require_actor_id)],
    service: Annotated[AIToolsV2Service, Depends(get_ai_tools_v2_service)],
    session_date: Annotated[Optional[date], Query()] = None,
    activity_ids: Annotated[Optional[str], Query()] = None,
) -> OrgAttendanceReportOut | JSONResponse:
    parsed_aids: Optional[list[int]] = None
    if activity_ids is not None and activity_ids.strip():
        parsed_aids = []
        for raw_part in activity_ids.split(","):
            tok = raw_part.strip()
            if not tok:
                continue
            try:
                val = int(tok)
                if val < 1:
                    raise ValueError
            except ValueError:
                return _error_json(
                    status.HTTP_422_UNPROCESSABLE_ENTITY,
                    "invalid_activity_ids",
                    f"Invalid activity_id: {raw_part!r}",
                )
            parsed_aids.append(val)
        if len(dict.fromkeys(parsed_aids)) > 10:
            return _error_json(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                "too_many_activity_ids",
                "At most 10 activity_ids may be queried at once",
            )

    if session_date is None and not parsed_aids:
        return _error_json(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "filter_required",
            "At least one of session_date or activity_ids is required",
        )

    try:
        out = await service.get_org_attendance_report(
            actor_id=actor_id,
            org_id=org_id,
            session_date=session_date,
            activity_ids=parsed_aids,
        )
    except AuthorizationError as exc:
        return _error_json(status.HTTP_403_FORBIDDEN, "permission_denied", exc.message)
    except ValidationError as exc:
        return _error_json(
            status.HTTP_422_UNPROCESSABLE_ENTITY, "validation_failed", exc.message
        )
    response.headers["Cache-Control"] = "no-store"
    return out


@router.get("/students/search", response_model=StudentSearchOut)
async def search_students(
    response: Response,
    _claims: Annotated[AIToolClaims, Depends(require_ai_scope("students:search"))],
    actor_id: Annotated[str, Depends(require_actor_id)],
    service: Annotated[AIToolsV2Service, Depends(get_ai_tools_v2_service)],
    q: Annotated[str, Query(min_length=2, max_length=100)],
    limit: Annotated[int, Query(ge=1, le=20)] = 10,
) -> StudentSearchOut | JSONResponse:
    try:
        out = await service.search_students(
            actor_id=actor_id,
            query=q,
            limit=limit,
        )
    except AuthorizationError as exc:
        return _error_json(status.HTTP_403_FORBIDDEN, "permission_denied", exc.message)
    except ValidationError as exc:
        return _error_json(
            status.HTTP_422_UNPROCESSABLE_ENTITY, "validation_failed", exc.message
        )
    response.headers["Cache-Control"] = "no-store"
    return out


@router.post("/proposals/validate", response_model=ValidateProposalOut)
async def validate_proposal(
    body: ValidateProposalInput,
    response: Response,
    _claims: Annotated[AIToolClaims, Depends(require_ai_scope("proposals:validate"))],
    actor_id: Annotated[str, Depends(require_actor_id)],
    service: Annotated[AIToolsV2Service, Depends(get_ai_tools_v2_service)],
) -> ValidateProposalOut | JSONResponse:
    try:
        out = await service.validate_proposal(
            actor_id=actor_id,
            request=body,
        )
    except AuthorizationError as exc:
        return _error_json(status.HTTP_403_FORBIDDEN, "permission_denied", exc.message)
    response.headers["Cache-Control"] = "no-store"
    return out
