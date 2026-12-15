"""FastAPI endpoints for the Core Messaging Adapter (/api/messaging/*).

All routes:
    - Fail closed with 503 ServiceUnavailableError when MESSAGING_ENABLED=False.
    - Authenticate via get_current_user inside a short, immediately-closed DB session
      so zero DB transactions stay open across outbound Engine httpx calls.
    - Empty-body POST/DELETE routes declare no Pydantic body parameter so clients
      sending `Content-Type: application/json` with 0 bytes never trigger 422.
"""
from __future__ import annotations

from typing import Annotated, Optional

from fastapi import APIRouter, Depends, Query, Response, status
from fastapi.security import HTTPAuthorizationCredentials

from app.api.dependencies.auth import get_current_user, security
from app.core import database as core_database
from app.core.config import settings
from app.messaging.engine_client import MessagingEngineClient
from app.messaging.runtime import (
    get_engine_client,
    get_messaging_minter,
    require_messaging_enabled,
)
from app.messaging.tokens import MessagingTokenMinter
from app.models.user import User
from app.schemas.messaging import (
    CreateDmRequest,
    CreateDmResponse,
    CreateGroupRequest,
    CreateGroupResponse,
    CreateInviteRequest,
    GroupDetailResponse,
    GroupInviteSummary,
    InvitePreviewResponse,
    MessagingPrincipal,
    MessagingTokenResponse,
    PrincipalsResponse,
    RedeemInviteResponse,
    ResolveGroupsRequest,
    ResolveGroupsResponse,
    ResolvePrincipalsRequest,
    SetMemberRoleRequest,
)
from app.services.messaging_service import MessagingService

router = APIRouter(
    prefix="/messaging",
    tags=["Messaging"],
    dependencies=[Depends(require_messaging_enabled)],
)


async def get_messaging_current_user(
    credentials: Annotated[HTTPAuthorizationCredentials, Depends(security)],
) -> User:
    """Verify active CAMS user via get_current_user in a short self-closing DB session."""
    async with core_database.async_session_maker() as session:
        user = await get_current_user(credentials=credentials, session=session)
        session.expunge(user)
        return user


def get_messaging_service(
    engine_client: Annotated[MessagingEngineClient, Depends(get_engine_client)],
) -> MessagingService:
    return MessagingService(engine_client=engine_client)


@router.post("/token", response_model=MessagingTokenResponse)
async def mint_messaging_token(
    response: Response,
    current_user: Annotated[User, Depends(get_messaging_current_user)],
    minter: Annotated[MessagingTokenMinter, Depends(get_messaging_minter)],
) -> MessagingTokenResponse:
    """Mint a short-lived Ed25519 human credential for the standalone Messaging Engine."""
    response.headers["Cache-Control"] = "no-store"
    minted = minter.mint_human_token(user_id=current_user.id)
    return MessagingTokenResponse(
        token=minted.token,
        token_type="messaging+jwt",
        expires_in=minted.expires_in,
        expires_at=minted.expires_at,
        app_id=minter.app_id,
        issuer=minter.issuer,
        principal=MessagingPrincipal(kind="human", sub=current_user.id),
        http_base_url=settings.MESSAGING_PUBLIC_HTTP_URL,
        ws_url=settings.MESSAGING_PUBLIC_WS_URL,
    )


@router.post("/dms", response_model=CreateDmResponse)
async def create_or_get_dm(
    body: CreateDmRequest,
    current_user: Annotated[User, Depends(get_messaging_current_user)],
    service: Annotated[MessagingService, Depends(get_messaging_service)],
) -> CreateDmResponse:
    """Provision or resolve a canonical direct message conversation with an active peer."""
    return await service.create_or_get_dm(
        caller=current_user,
        peer_user_id=body.peer_user_id,
    )


@router.post("/groups", response_model=CreateGroupResponse, status_code=status.HTTP_201_CREATED)
async def create_group(
    body: CreateGroupRequest,
    response: Response,
    current_user: Annotated[User, Depends(get_messaging_current_user)],
    service: Annotated[MessagingService, Depends(get_messaging_service)],
) -> CreateGroupResponse:
    """Create a private managed messaging group with crash-safe idempotent provisioning."""
    group, created = await service.create_group(
        caller=current_user,
        name=body.name,
        description=body.description,
        client_key=body.client_key,
    )
    response.status_code = status.HTTP_201_CREATED if created else status.HTTP_200_OK
    return group


@router.post("/groups/resolve", response_model=ResolveGroupsResponse)
async def resolve_groups(
    body: ResolveGroupsRequest,
    current_user: Annotated[User, Depends(get_messaging_current_user)],
    service: Annotated[MessagingService, Depends(get_messaging_service)],
) -> ResolveGroupsResponse:
    """Resolve group metadata for conversations where the caller is a current member."""
    return await service.resolve_groups(
        caller=current_user,
        conversation_ids=body.conversation_ids,
    )


@router.get("/groups/{conversation_id}", response_model=GroupDetailResponse)
async def get_group_detail(
    conversation_id: str,
    current_user: Annotated[User, Depends(get_messaging_current_user)],
    service: Annotated[MessagingService, Depends(get_messaging_service)],
) -> GroupDetailResponse:
    """Get group details and (for managers of active groups only) the active invite."""
    return await service.get_group_detail(
        caller=current_user,
        conversation_id=conversation_id,
    )


@router.delete("/groups/{conversation_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_group(
    conversation_id: str,
    current_user: Annotated[User, Depends(get_messaging_current_user)],
    service: Annotated[MessagingService, Depends(get_messaging_service)],
) -> Response:
    """Permanently delete a group via Core-routed service authorization (managers only)."""
    await service.delete_group(
        caller=current_user,
        conversation_id=conversation_id,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/groups/{conversation_id}/members/role", status_code=status.HTTP_204_NO_CONTENT)
async def set_group_member_role(
    conversation_id: str,
    body: SetMemberRoleRequest,
    current_user: Annotated[User, Depends(get_messaging_current_user)],
    service: Annotated[MessagingService, Depends(get_messaging_service)],
) -> Response:
    """Promote or demote a group member (managers only)."""
    await service.set_member_role(
        caller=current_user,
        conversation_id=conversation_id,
        target_user_id=body.user_id,
        role=body.role,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/groups/{conversation_id}/invites", response_model=GroupInviteSummary)
async def create_or_rotate_group_invite(
    conversation_id: str,
    current_user: Annotated[User, Depends(get_messaging_current_user)],
    service: Annotated[MessagingService, Depends(get_messaging_service)],
    body: Optional[CreateInviteRequest] = None,
) -> GroupInviteSummary:
    """Create or rotate the single active short invite code for a group (managers only)."""
    max_uses = body.max_uses if body is not None else None
    return await service.create_or_rotate_invite(
        caller=current_user,
        conversation_id=conversation_id,
        max_uses=max_uses,
    )


@router.post("/groups/{conversation_id}/invites/revoke", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_group_invite(
    conversation_id: str,
    current_user: Annotated[User, Depends(get_messaging_current_user)],
    service: Annotated[MessagingService, Depends(get_messaging_service)],
) -> Response:
    """Idempotently revoke the active invite code for a group (managers only)."""
    await service.revoke_invite(
        caller=current_user,
        conversation_id=conversation_id,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/invites/{code}", response_model=InvitePreviewResponse)
async def preview_invite(
    code: str,
    current_user: Annotated[User, Depends(get_messaging_current_user)],
    service: Annotated[MessagingService, Depends(get_messaging_service)],
) -> InvitePreviewResponse:
    """Authenticated preview of a short group invite code."""
    return await service.preview_invite(
        caller=current_user,
        raw_code=code,
    )


@router.post("/invites/{code}/redeem", response_model=RedeemInviteResponse)
async def redeem_invite(
    code: str,
    current_user: Annotated[User, Depends(get_messaging_current_user)],
    service: Annotated[MessagingService, Depends(get_messaging_service)],
) -> RedeemInviteResponse:
    """Redeem a short group invite code with concurrency-safe leased capacity accounting."""
    return await service.redeem_invite(
        caller=current_user,
        raw_code=code,
    )


@router.post("/principals/resolve", response_model=PrincipalsResponse)
async def resolve_principals(
    body: ResolvePrincipalsRequest,
    current_user: Annotated[User, Depends(get_messaging_current_user)],
    service: Annotated[MessagingService, Depends(get_messaging_service)],
) -> PrincipalsResponse:
    """Resolve up to 100 active user profiles with deterministic primary organization."""
    _ = current_user
    return await service.resolve_principals(ids=body.ids)


@router.get("/principals/search", response_model=PrincipalsResponse)
async def search_principals(
    current_user: Annotated[User, Depends(get_messaging_current_user)],
    service: Annotated[MessagingService, Depends(get_messaging_service)],
    q: Annotated[str, Query(description="Display name substring/prefix query (1..64 trimmed chars)")],
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    exclude_self: Annotated[bool, Query()] = True,
) -> PrincipalsResponse:
    """Search active users by display name only (prefix matches ranked ahead of substrings)."""
    return await service.search_principals(
        caller_id=current_user.id,
        query=q,
        limit=limit,
        exclude_self=exclude_self,
    )
