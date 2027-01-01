"""FastAPI endpoints for the Core Messaging Adapter (/api/messaging/*).

All routes:
    - Fail closed with 503 ServiceUnavailableError when MESSAGING_ENABLED=False.
    - Authenticate via get_current_user inside a short, immediately-closed DB session
      so zero DB transactions stay open across outbound Engine httpx calls.
    - Empty-body POST/DELETE routes declare no Pydantic body parameter so clients
      sending `Content-Type: application/json` with 0 bytes never trigger 422.
"""
from __future__ import annotations

from typing import Annotated, Literal, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response, status
from fastapi.security import HTTPAuthorizationCredentials
import redis.asyncio as redis

from app.ai.client import AIEngineClient
from app.ai.runtime import get_optional_ai_client
from app.api.dependencies.auth import get_current_user, security
from app.api.dependencies.core import get_redis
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
    ActivityGroupsResponse,
    CreateDmRequest,
    CreateDmResponse,
    CreateGroupRequest,
    CreateGroupResponse,
    CreateInviteRequest,
    DraftReplyRequest,
    DraftReplyResponse,
    EligibleActivitiesResponse,
    EnableAssistantRequest,
    EnableAssistantResponse,
    GroupDetailResponse,
    GroupInviteSummary,
    InvitePreviewResponse,
    LedGroupsResponse,
    LinkActivityRequest,
    LinkedActivitiesResponse,
    MessagingPrincipal,
    MessagingTokenResponse,
    PrincipalsResponse,
    ProxyCreateKnowledgeRequest,
    ProxyResolveConflictRequest,
    ProxyUpdateKnowledgeRequest,
    ProxyUpdateSettingsRequest,
    RedeemInviteResponse,
    ResolveGroupsRequest,
    ResolveGroupsResponse,
    ResolvePrincipalsRequest,
    SetMemberRoleRequest,
    ViewerStatusesResponse,
)
from app.schemas.ai_tools_v2 import (
    CancelScheduledActionRequest,
    PatchScheduledActionRequest,
    PersonalDmOut,
    PersonalDmRequest,
    ProposalDecisionRequest,
    ProposalDetailOut,
    ResumeScheduledActionRequest,
    RunNowScheduledActionRequest,
    ScheduledActionDetailOut,
    ScheduledActionsListOut,
)
from app.services.action_schema_catalog import (
    etag_matches_if_none_match,
    get_action_schema_bytes_and_etag,
)
from app.services.ai_assistant_service import AIAssistantService
from app.services.messaging_service import MessagingService
from app.services.ai_assistant_service import AssistantProxyHTTPError
from app.services.personal_assistant_service import (
    PersonalAssistantService,
    parse_draft_patch_request,
)
from app.services.scheduled_action_service import ScheduledActionService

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
    ai_client: Annotated[Optional[AIEngineClient], Depends(get_optional_ai_client)],
) -> MessagingService:
    return MessagingService(engine_client=engine_client, ai_client=ai_client)


def get_ai_assistant_service(
    engine_client: Annotated[MessagingEngineClient, Depends(get_engine_client)],
    ai_client: Annotated[Optional[AIEngineClient], Depends(get_optional_ai_client)],
) -> AIAssistantService:
    return AIAssistantService(engine_client=engine_client, ai_client=ai_client)


def get_personal_assistant_service(
    engine_client: Annotated[MessagingEngineClient, Depends(get_engine_client)],
    ai_client: Annotated[Optional[AIEngineClient], Depends(get_optional_ai_client)],
    redis_client: Annotated[redis.Redis, Depends(get_redis)],
) -> PersonalAssistantService:
    return PersonalAssistantService(
        engine_client=engine_client,
        ai_client=ai_client,
        redis_client=redis_client,
    )


def get_scheduled_action_service(
    engine_client: Annotated[MessagingEngineClient, Depends(get_engine_client)],
    ai_client: Annotated[Optional[AIEngineClient], Depends(get_optional_ai_client)],
    redis_client: Annotated[redis.Redis, Depends(get_redis)],
) -> ScheduledActionService:
    return ScheduledActionService(
        engine_client=engine_client,
        ai_client=ai_client,
        redis_client=redis_client,
    )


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
        org_id=body.org_id,
        activity_ids=body.activity_ids,
        enable_assistant=body.enable_assistant,
        assistant_mode=body.assistant_mode,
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


# ------------------------------------------------------------------
# Group Assistant Enablement, Linked Activities & Private Viewer Statuses
# ------------------------------------------------------------------


@router.get("/assistant/eligible-activities", response_model=EligibleActivitiesResponse)
async def list_eligible_activities(
    current_user: Annotated[User, Depends(get_messaging_current_user)],
    service: Annotated[AIAssistantService, Depends(get_ai_assistant_service)],
) -> EligibleActivitiesResponse:
    """List activities the caller can link to a group or enable the assistant for."""
    return await service.list_eligible_activities(caller=current_user)


@router.get("/assistant/led-groups", response_model=LedGroupsResponse)
async def list_assistant_led_groups(
    response: Response,
    current_user: Annotated[User, Depends(get_messaging_current_user)],
    service: Annotated[AIAssistantService, Depends(get_ai_assistant_service)],
) -> LedGroupsResponse:
    """List active assistant-enabled groups the authenticated caller manages."""
    response.headers["Cache-Control"] = "no-store"
    groups = await service.list_led_groups(caller=current_user)
    return LedGroupsResponse(groups=groups)


@router.post("/assistant/draft-reply", response_model=DraftReplyResponse)
async def draft_assistant_reply(
    body: DraftReplyRequest,
    response: Response,
    current_user: Annotated[User, Depends(get_messaging_current_user)],
    service: Annotated[AIAssistantService, Depends(get_ai_assistant_service)],
) -> DraftReplyResponse:
    """Draft a DM reply grounded in activities and knowledge from groups the caller leads."""
    response.headers["Cache-Control"] = "no-store"
    return await service.draft_reply(caller=current_user, request=body)


# ------------------------------------------------------------------
# V2 Personal Assistant DM & Proposal Approval Routes
# ------------------------------------------------------------------


@router.post("/assistant/personal-dm", response_model=PersonalDmOut)
async def open_personal_assistant_dm(
    response: Response,
    current_user: Annotated[User, Depends(get_messaging_current_user)],
    service: Annotated[PersonalAssistantService, Depends(get_personal_assistant_service)],
    body: Optional[PersonalDmRequest] = None,
) -> PersonalDmOut:
    """Check C6 eligibility and lazily provision the caller's private Personal Assistant DM."""
    _ = body
    response.headers["Cache-Control"] = "no-store"
    return await service.open_personal_dm(caller=current_user)


@router.get("/assistant/action-schema")
async def get_personal_assistant_action_schema(
    request: Request,
    current_user: Annotated[User, Depends(get_messaging_current_user)],
    service: Annotated[PersonalAssistantService, Depends(get_personal_assistant_service)],
) -> Response:
    """Return versioned canonical `V2Action` JSON schemas + `ui_hints` with ETag caching."""
    await service.ensure_assistant_access(caller=current_user)
    raw_bytes, etag = get_action_schema_bytes_and_etag()
    headers = {
        "ETag": etag,
        "Cache-Control": "private, max-age=3600",
    }
    if etag_matches_if_none_match(request.headers.get("if-none-match"), etag):
        return Response(status_code=304, headers=headers)
    return Response(content=raw_bytes, media_type="application/json", headers=headers)


@router.get("/assistant/proposals/{proposal_id}", response_model=ProposalDetailOut)
async def get_personal_assistant_proposal(
    proposal_id: str,
    response: Response,
    current_user: Annotated[User, Depends(get_messaging_current_user)],
    service: Annotated[PersonalAssistantService, Depends(get_personal_assistant_service)],
    revision: Optional[int] = Query(default=None, ge=1),
) -> ProposalDetailOut:
    """Hydrate live state for a Personal Assistant proposal with Core receipt overlay."""
    response.headers["Cache-Control"] = "no-store"
    return await service.get_proposal(
        caller=current_user,
        proposal_id=proposal_id,
        revision=revision,
    )


@router.patch("/assistant/proposals/{proposal_id}/draft", response_model=ProposalDetailOut)
async def patch_personal_assistant_proposal_draft(
    proposal_id: str,
    request: Request,
    response: Response,
    current_user: Annotated[User, Depends(get_messaging_current_user)],
    service: Annotated[PersonalAssistantService, Depends(get_personal_assistant_service)],
) -> ProposalDetailOut:
    """Persist direct organizer edits (or baseline reset) as an append-only pointerless revision."""
    response.headers["Cache-Control"] = "no-store"
    try:
        raw_body = await request.json()
    except Exception:
        raise AssistantProxyHTTPError(
            422,
            "validation_failed",
            "Request body must be valid JSON",
            extra={
                "errors": [
                    {
                        "action_index": 0,
                        "field": None,
                        "field_path": "body",
                        "code": "json_invalid",
                        "message": "Request body must be valid JSON",
                    }
                ]
            },
        ) from None
    parsed = parse_draft_patch_request(raw_body)
    return await service.patch_proposal_draft(
        caller=current_user,
        proposal_id=proposal_id,
        request=parsed,
    )


@router.post("/assistant/proposals/{proposal_id}/decisions", response_model=ProposalDetailOut)
async def decide_personal_assistant_proposal(
    proposal_id: str,
    body: ProposalDecisionRequest,
    response: Response,
    current_user: Annotated[User, Depends(get_messaging_current_user)],
    service: Annotated[PersonalAssistantService, Depends(get_personal_assistant_service)],
) -> ProposalDetailOut:
    """Approve or cancel a Personal Assistant proposal with C6/C7/C10 atomic execution."""
    response.headers["Cache-Control"] = "no-store"
    return await service.decide_proposal(
        caller=current_user,
        proposal_id=proposal_id,
        request=body,
    )


# ------------------------------------------------------------------
# V3 Slice 1 Composable Scheduled Actions H5 REST Routes
# ------------------------------------------------------------------


@router.get("/assistant/scheduled-actions", response_model=ScheduledActionsListOut)
async def list_scheduled_actions(
    response: Response,
    current_user: Annotated[User, Depends(get_messaging_current_user)],
    service: Annotated[ScheduledActionService, Depends(get_scheduled_action_service)],
    org_id: Optional[int] = Query(default=None, ge=1),
    status_filter: Optional[str] = Query(default=None, alias="status"),
    activity_id: Optional[int] = Query(default=None, ge=1),
    limit: int = Query(default=50, ge=1, le=50),
) -> ScheduledActionsListOut:
    """List the caller's scheduled actions with hydrated titles and campus-local labels."""
    response.headers["Cache-Control"] = "no-store"
    return await service.list_for_h5(
        caller=current_user,
        org_id=org_id,
        status_filter=status_filter,
        activity_id=activity_id,
        limit=limit,
    )


@router.get(
    "/assistant/scheduled-actions/{scheduled_action_id}",
    response_model=ScheduledActionDetailOut,
)
async def get_scheduled_action(
    scheduled_action_id: str,
    response: Response,
    current_user: Annotated[User, Depends(get_messaging_current_user)],
    service: Annotated[ScheduledActionService, Depends(get_scheduled_action_service)],
) -> ScheduledActionDetailOut:
    """Get a single owner-scoped scheduled action and its audit event trail."""
    response.headers["Cache-Control"] = "no-store"
    return await service.get_for_h5(
        caller=current_user,
        scheduled_action_id=scheduled_action_id,
    )


@router.patch(
    "/assistant/scheduled-actions/{scheduled_action_id}",
    response_model=ScheduledActionDetailOut,
)
async def patch_scheduled_action(
    scheduled_action_id: str,
    body: PatchScheduledActionRequest,
    response: Response,
    current_user: Annotated[User, Depends(get_messaging_current_user)],
    service: Annotated[ScheduledActionService, Depends(get_scheduled_action_service)],
) -> ScheduledActionDetailOut:
    """Reschedule or edit notice text for a waiting_parent/pending scheduled action."""
    response.headers["Cache-Control"] = "no-store"
    return await service.patch_for_h5(
        caller=current_user,
        scheduled_action_id=scheduled_action_id,
        request=body,
    )


@router.post(
    "/assistant/scheduled-actions/{scheduled_action_id}/resume",
    response_model=ScheduledActionDetailOut,
)
async def resume_scheduled_action(
    scheduled_action_id: str,
    body: ResumeScheduledActionRequest,
    response: Response,
    current_user: Annotated[User, Depends(get_messaging_current_user)],
    service: Annotated[ScheduledActionService, Depends(get_scheduled_action_service)],
) -> ScheduledActionDetailOut:
    """Resume a paused_stale scheduled action after refreshing versions/facts and optional edits."""
    response.headers["Cache-Control"] = "no-store"
    return await service.resume_for_h5(
        caller=current_user,
        scheduled_action_id=scheduled_action_id,
        request=body,
    )


@router.post(
    "/assistant/scheduled-actions/{scheduled_action_id}/cancel",
    response_model=ScheduledActionDetailOut,
)
async def cancel_scheduled_action(
    scheduled_action_id: str,
    body: CancelScheduledActionRequest,
    response: Response,
    current_user: Annotated[User, Depends(get_messaging_current_user)],
    service: Annotated[ScheduledActionService, Depends(get_scheduled_action_service)],
) -> ScheduledActionDetailOut:
    """Cancel a scheduled action and atomically cascade-cancel any waiting children."""
    response.headers["Cache-Control"] = "no-store"
    return await service.cancel_for_h5(
        caller=current_user,
        scheduled_action_id=scheduled_action_id,
        expected_edit_rev=body.expected_edit_rev,
    )


@router.post(
    "/assistant/scheduled-actions/{scheduled_action_id}/run-now",
    response_model=ScheduledActionDetailOut,
    status_code=status.HTTP_202_ACCEPTED,
)
async def run_scheduled_action_now(
    scheduled_action_id: str,
    body: RunNowScheduledActionRequest,
    response: Response,
    current_user: Annotated[User, Depends(get_messaging_current_user)],
    service: Annotated[ScheduledActionService, Depends(get_scheduled_action_service)],
) -> ScheduledActionDetailOut:
    """Enqueue an immediate asynchronous execution (202 Accepted) for a pending scheduled action."""
    response.headers["Cache-Control"] = "no-store"
    return await service.run_now_for_h5(
        caller=current_user,
        scheduled_action_id=scheduled_action_id,
        expected_edit_rev=body.expected_edit_rev,
    )


@router.get("/activities/{activity_id}/groups", response_model=ActivityGroupsResponse)
async def list_activity_groups(
    activity_id: int,
    current_user: Annotated[User, Depends(get_messaging_current_user)],
    service: Annotated[AIAssistantService, Depends(get_ai_assistant_service)],
) -> ActivityGroupsResponse:
    """List active groups covering `activity_id` where the caller is a current member."""
    return await service.list_activity_groups(caller=current_user, activity_id=activity_id)


@router.post("/groups/{conversation_id}/assistant/enable", response_model=EnableAssistantResponse)
async def enable_group_assistant(
    conversation_id: str,
    body: EnableAssistantRequest,
    current_user: Annotated[User, Depends(get_messaging_current_user)],
    service: Annotated[AIAssistantService, Depends(get_ai_assistant_service)],
) -> EnableAssistantResponse:
    """Enable the org AI assistant on an existing group (manager + org president or activity creator)."""
    return await service.enable_assistant(
        caller=current_user,
        conversation_id=conversation_id,
        org_id=body.org_id,
        activity_ids=body.activity_ids,
        mode=body.mode,
    )


@router.post("/groups/{conversation_id}/activities", response_model=LinkedActivitiesResponse)
async def link_group_activity(
    conversation_id: str,
    body: LinkActivityRequest,
    current_user: Annotated[User, Depends(get_messaging_current_user)],
    service: Annotated[AIAssistantService, Depends(get_ai_assistant_service)],
) -> LinkedActivitiesResponse:
    """Link a same-org activity to a group (manager + org president or activity creator)."""
    return await service.link_activity(
        caller=current_user,
        conversation_id=conversation_id,
        activity_id=body.activity_id,
    )


@router.delete(
    "/groups/{conversation_id}/activities/{activity_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def unlink_group_activity(
    conversation_id: str,
    activity_id: int,
    current_user: Annotated[User, Depends(get_messaging_current_user)],
    service: Annotated[AIAssistantService, Depends(get_ai_assistant_service)],
) -> Response:
    """Idempotently unlink an activity from a group (manager + org president or activity creator)."""
    await service.unlink_activity(
        caller=current_user,
        conversation_id=conversation_id,
        activity_id=activity_id,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/groups/{conversation_id}/viewer-statuses", response_model=ViewerStatusesResponse)
async def get_group_viewer_statuses(
    conversation_id: str,
    response: Response,
    current_user: Annotated[User, Depends(get_messaging_current_user)],
    service: Annotated[AIAssistantService, Depends(get_ai_assistant_service)],
) -> ViewerStatusesResponse:
    """Return ONLY the authenticated viewer's private status per linked visible activity."""
    response.headers["Cache-Control"] = "no-store"
    return await service.get_viewer_statuses(
        caller=current_user,
        conversation_id=conversation_id,
    )


# ------------------------------------------------------------------
# Frozen M2 Leader Panel & Settings Proxy Routes (9 Endpoints)
# ------------------------------------------------------------------


def _proxy_response(result) -> Response:
    if result.status_code == status.HTTP_204_NO_CONTENT:
        return Response(status_code=status.HTTP_204_NO_CONTENT)
    return Response(
        content=result.body,
        status_code=result.status_code,
        media_type=result.content_type,
    )


@router.get("/groups/{conversation_id}/assistant/settings")
async def proxy_get_assistant_settings(
    conversation_id: str,
    current_user: Annotated[User, Depends(get_messaging_current_user)],
    service: Annotated[AIAssistantService, Depends(get_ai_assistant_service)],
) -> Response:
    result = await service.proxy_assistant_request(
        caller=current_user,
        conversation_id=conversation_id,
        method="GET",
        subpath="/settings",
        scope="groups:read",
        require_manager=False,
    )
    return _proxy_response(result)


@router.patch("/groups/{conversation_id}/assistant/settings")
async def proxy_update_assistant_settings(
    conversation_id: str,
    body: ProxyUpdateSettingsRequest,
    current_user: Annotated[User, Depends(get_messaging_current_user)],
    service: Annotated[AIAssistantService, Depends(get_ai_assistant_service)],
) -> Response:
    result = await service.proxy_assistant_request(
        caller=current_user,
        conversation_id=conversation_id,
        method="PATCH",
        subpath="/settings",
        scope="groups:write",
        require_manager=True,
        include_actor=True,
        json_body=body.model_dump(mode="json", exclude_unset=True),
    )
    return _proxy_response(result)


@router.get("/groups/{conversation_id}/assistant/knowledge")
async def proxy_list_assistant_knowledge(
    conversation_id: str,
    current_user: Annotated[User, Depends(get_messaging_current_user)],
    service: Annotated[AIAssistantService, Depends(get_ai_assistant_service)],
    source_message_id: Optional[UUID] = Query(default=None),
    activity_id: Optional[int] = Query(default=None, ge=1),
    status_filter: Optional[Literal["answer", "pending"]] = Query(default=None, alias="status"),
    limit: int = Query(default=100, ge=1, le=200),
    cursor: Optional[int] = Query(default=None, ge=1),
) -> Response:
    params: dict[str, object] = {"limit": limit}
    if source_message_id is not None:
        params["source_message_id"] = str(source_message_id)
    if activity_id is not None:
        params["activity_id"] = activity_id
    if status_filter is not None:
        params["status"] = status_filter
    if cursor is not None:
        params["cursor"] = cursor
    result = await service.proxy_assistant_request(
        caller=current_user,
        conversation_id=conversation_id,
        method="GET",
        subpath="/knowledge",
        scope="knowledge:read",
        require_manager=True,
        params=params,
    )
    return _proxy_response(result)


@router.post("/groups/{conversation_id}/assistant/knowledge")
async def proxy_create_assistant_knowledge(
    conversation_id: str,
    body: ProxyCreateKnowledgeRequest,
    current_user: Annotated[User, Depends(get_messaging_current_user)],
    service: Annotated[AIAssistantService, Depends(get_ai_assistant_service)],
) -> Response:
    result = await service.proxy_assistant_request(
        caller=current_user,
        conversation_id=conversation_id,
        method="POST",
        subpath="/knowledge",
        scope="knowledge:write",
        require_manager=True,
        include_actor=True,
        json_body=body.model_dump(mode="json"),
    )
    return _proxy_response(result)


@router.patch("/groups/{conversation_id}/assistant/knowledge/{item_id}")
async def proxy_update_assistant_knowledge(
    conversation_id: str,
    item_id: int,
    body: ProxyUpdateKnowledgeRequest,
    current_user: Annotated[User, Depends(get_messaging_current_user)],
    service: Annotated[AIAssistantService, Depends(get_ai_assistant_service)],
) -> Response:
    result = await service.proxy_assistant_request(
        caller=current_user,
        conversation_id=conversation_id,
        method="PATCH",
        subpath=f"/knowledge/{item_id}",
        scope="knowledge:write",
        require_manager=True,
        include_actor=True,
        json_body=body.model_dump(mode="json", exclude_unset=True),
    )
    return _proxy_response(result)


@router.delete("/groups/{conversation_id}/assistant/knowledge/{item_id}")
async def proxy_delete_assistant_knowledge(
    conversation_id: str,
    item_id: int,
    current_user: Annotated[User, Depends(get_messaging_current_user)],
    service: Annotated[AIAssistantService, Depends(get_ai_assistant_service)],
) -> Response:
    result = await service.proxy_assistant_request(
        caller=current_user,
        conversation_id=conversation_id,
        method="DELETE",
        subpath=f"/knowledge/{item_id}",
        scope="knowledge:write",
        require_manager=True,
        include_actor=True,
        empty_body=True,
    )
    return _proxy_response(result)


@router.get("/groups/{conversation_id}/assistant/escalations")
async def proxy_list_assistant_escalations(
    conversation_id: str,
    current_user: Annotated[User, Depends(get_messaging_current_user)],
    service: Annotated[AIAssistantService, Depends(get_ai_assistant_service)],
    status_filter: Literal["open", "closed", "all"] = Query(default="open", alias="status"),
    limit: int = Query(default=100, ge=1, le=200),
) -> Response:
    result = await service.proxy_assistant_request(
        caller=current_user,
        conversation_id=conversation_id,
        method="GET",
        subpath="/escalations",
        scope="escalations:read",
        require_manager=True,
        params={"status": status_filter, "limit": limit},
    )
    return _proxy_response(result)


@router.post("/groups/{conversation_id}/assistant/escalations/{escalation_id}/dismiss")
async def proxy_dismiss_assistant_escalation(
    conversation_id: str,
    escalation_id: int,
    current_user: Annotated[User, Depends(get_messaging_current_user)],
    service: Annotated[AIAssistantService, Depends(get_ai_assistant_service)],
) -> Response:
    result = await service.proxy_assistant_request(
        caller=current_user,
        conversation_id=conversation_id,
        method="POST",
        subpath=f"/escalations/{escalation_id}/dismiss",
        scope="escalations:write",
        require_manager=True,
        include_actor=True,
        empty_body=True,
    )
    return _proxy_response(result)


@router.post("/groups/{conversation_id}/assistant/conflicts/{conflict_id}/resolve")
async def proxy_resolve_assistant_conflict(
    conversation_id: str,
    conflict_id: int,
    body: ProxyResolveConflictRequest,
    current_user: Annotated[User, Depends(get_messaging_current_user)],
    service: Annotated[AIAssistantService, Depends(get_ai_assistant_service)],
) -> Response:
    result = await service.proxy_assistant_request(
        caller=current_user,
        conversation_id=conversation_id,
        method="POST",
        subpath=f"/conflicts/{conflict_id}/resolve",
        scope="escalations:write",
        require_manager=True,
        include_actor=True,
        json_body=body.model_dump(mode="json"),
    )
    return _proxy_response(result)
