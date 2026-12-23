"""Root-mounted internal `/ai-tools/v1/*` FastAPI router (`AI -> Core`).

Every route fails closed with 503 when `AI_ENGINE_ENABLED=False`, enforces
`AI -> Core` Ed25519 JWT authentication (`aud: campusly-core-ai-tools-v1`) with
exact per-route scopes, and returns strictly allowlisted JSON responses.
"""
from __future__ import annotations

from typing import Annotated, Callable

from fastapi import APIRouter, Depends, Query, Request, Response, status
from fastapi.responses import JSONResponse

from app.ai.runtime import get_ai_tools_verifier, require_ai_enabled
from app.ai.tokens import AIToolClaims, InvalidAIToken
from app.exceptions import AuthorizationError
from app.messaging.engine_client import MessagingEngineClient
from app.messaging.runtime import get_engine_client, get_messaging_minter
from app.messaging.tokens import MessagingTokenMinter
from app.schemas.ai_tools import (
    ActivitySearchOut,
    AgentCredentialOut,
    GroupContextOut,
    NotifyLeadersRequest,
    PublicActivityOut,
    UserNamesOut,
    UserNamesRequest,
)
from app.services.ai_tools_service import AIToolsService

router = APIRouter(
    prefix="/ai-tools/v1",
    tags=["AI Tools (Internal)"],
    dependencies=[Depends(require_ai_enabled)],
)


class _AIToolAuthError(Exception):
    def __init__(self, status_code: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message


async def ai_tool_auth_exception_handler(_request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, _AIToolAuthError)
    return JSONResponse(
        status_code=exc.status_code,
        content={"error": exc.code, "message": exc.message},
    )


def require_ai_scope(scope: str) -> Callable[..., AIToolClaims]:
    """Verify `Authorization: Bearer <ed25519-jwt>` and require exact `scope`."""

    def dependency(
        request: Request,
        verifier=Depends(get_ai_tools_verifier),
    ) -> AIToolClaims:
        auth_header = request.headers.get("authorization")
        if not auth_header:
            raise _AIToolAuthError(status.HTTP_401_UNAUTHORIZED, "unauthorized", "Missing bearer token")
        scheme, sep, rest = auth_header.partition(" ")
        raw_token = rest.strip()
        if not sep or scheme.lower() != "bearer" or not raw_token:
            raise _AIToolAuthError(status.HTTP_401_UNAUTHORIZED, "unauthorized", "Invalid authorization header")
        try:
            claims = verifier.verify(raw_token)
        except InvalidAIToken:
            raise _AIToolAuthError(status.HTTP_401_UNAUTHORIZED, "unauthorized", "Invalid bearer token") from None

        if scope not in claims.scopes:
            raise _AIToolAuthError(status.HTTP_403_FORBIDDEN, "forbidden", "Insufficient token scope")
        return claims

    return dependency


def get_ai_tools_service(
    engine_client: Annotated[MessagingEngineClient, Depends(get_engine_client)],
    messaging_minter: Annotated[MessagingTokenMinter, Depends(get_messaging_minter)],
) -> AIToolsService:
    return AIToolsService(
        engine_client=engine_client,
        messaging_minter=messaging_minter,
    )


@router.get("/groups/{group_id}", response_model=GroupContextOut)
async def get_group_context(
    group_id: str,
    _claims: Annotated[AIToolClaims, Depends(require_ai_scope("groups:read"))],
    service: Annotated[AIToolsService, Depends(get_ai_tools_service)],
) -> GroupContextOut | JSONResponse:
    ctx = await service.get_group_context(group_id)
    if ctx is None:
        return JSONResponse(
            status_code=status.HTTP_404_NOT_FOUND,
            content={"error": "group_not_found", "message": "Group not found"},
        )
    return ctx


@router.post("/agents/{agent_sub}/credential", response_model=AgentCredentialOut)
async def mint_agent_credential(
    agent_sub: str,
    response: Response,
    _claims: Annotated[AIToolClaims, Depends(require_ai_scope("agents:credential"))],
    service: Annotated[AIToolsService, Depends(get_ai_tools_service)],
) -> AgentCredentialOut | JSONResponse:
    try:
        cred = await service.mint_agent_credential(agent_sub)
    except AuthorizationError as exc:
        return JSONResponse(
            status_code=status.HTTP_403_FORBIDDEN,
            content={"error": "permission_denied", "message": exc.message},
            headers={"Cache-Control": "no-store"},
        )
    if cred is None:
        return JSONResponse(
            status_code=status.HTTP_404_NOT_FOUND,
            content={"error": "agent_not_found", "message": "Agent not registered"},
            headers={"Cache-Control": "no-store"},
        )
    response.headers["Cache-Control"] = "no-store"
    return cred


@router.get("/activities/search", response_model=ActivitySearchOut)
async def search_public_activities(
    _claims: Annotated[AIToolClaims, Depends(require_ai_scope("activities:read"))],
    service: Annotated[AIToolsService, Depends(get_ai_tools_service)],
    q: Annotated[str, Query(max_length=128)] = "",
    limit: Annotated[int, Query(ge=1, le=10)] = 5,
) -> ActivitySearchOut:
    return await service.search_public_activities(query=q, limit=limit)


@router.get("/activities/{activity_id}/public", response_model=PublicActivityOut)
async def get_public_activity(
    activity_id: int,
    _claims: Annotated[AIToolClaims, Depends(require_ai_scope("activities:read"))],
    service: Annotated[AIToolsService, Depends(get_ai_tools_service)],
) -> PublicActivityOut | JSONResponse:
    act = await service.get_public_activity(activity_id)
    if act is None:
        return JSONResponse(
            status_code=status.HTTP_404_NOT_FOUND,
            content={"error": "activity_not_found", "message": "Activity not found"},
        )
    return act


@router.post("/users/names", response_model=UserNamesOut)
async def resolve_user_names(
    body: UserNamesRequest,
    _claims: Annotated[AIToolClaims, Depends(require_ai_scope("users:names"))],
    service: Annotated[AIToolsService, Depends(get_ai_tools_service)],
) -> UserNamesOut:
    return await service.resolve_user_names(body.subs)


@router.post("/groups/{group_id}/notify-leaders", status_code=status.HTTP_204_NO_CONTENT)
async def notify_leaders(
    group_id: str,
    body: NotifyLeadersRequest,
    _claims: Annotated[AIToolClaims, Depends(require_ai_scope("leaders:notify"))],
    service: Annotated[AIToolsService, Depends(get_ai_tools_service)],
) -> Response:
    found = await service.notify_leaders(
        group_id,
        kind=body.kind,
        message_id=body.message_id,
        summary=body.summary,
        idempotency_key=body.idempotency_key,
    )
    if not found:
        return JSONResponse(
            status_code=status.HTTP_404_NOT_FOUND,
            content={"error": "group_not_found", "message": "Group not found"},
        )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
