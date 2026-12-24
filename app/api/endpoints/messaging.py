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

from fastapi import APIRouter, Depends, File, Form, Query, Response, UploadFile, status
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials
import redis.asyncio as redis

from app.ai.client import AIEngineClient
from app.ai.runtime import get_optional_ai_client
from app.ai.speech import (
    TranscriptionProvider,
    TranscriptionRateLimitError,
    TranscriptionRejectedError,
    TranscriptionUnavailableError,
    check_stt_rate_limit,
    get_stt_provider,
    normalize_language,
    normalize_prompt,
    read_bounded_upload,
    sniff_audio_format,
)
from app.api.dependencies.auth import get_current_user, security
from app.api.dependencies.core import get_redis
from app.api.exception_handlers import create_exception_response
from app.core import database as core_database
from app.core.config import settings
from app.exceptions import CAMSException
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
    TranscribeResponse,
    ViewerStatusesResponse,
)
from app.schemas.ai_tools_v2 import (
    PersonalDmOut,
    PersonalDmRequest,
    ProposalDecisionRequest,
    ProposalDetailOut,
)
from app.services.ai_assistant_service import AIAssistantService
from app.services.messaging_service import MessagingService
from app.services.personal_assistant_service import PersonalAssistantService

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


def _transcribe_error(
    status_code: int,
    error_type: str,
    message: str,
    *,
    retry_after: Optional[int] = None,
) -> JSONResponse:
    exc: Exception = (
        CAMSException(message, details={"retry_after": retry_after})
        if retry_after is not None
        else Exception(message)
    )
    resp = create_exception_response(status_code, error_type, exc)
    resp.headers["Cache-Control"] = "no-store"
    if retry_after is not None:
        resp.headers["Retry-After"] = str(retry_after)
    return resp


@router.post("/transcribe", response_model=TranscribeResponse)
async def transcribe_voice_input(
    response: Response,
    current_user: Annotated[User, Depends(get_messaging_current_user)],
    stt_provider: Annotated[Optional[TranscriptionProvider], Depends(get_stt_provider)],
    file: Optional[UploadFile] = File(None),
    model: str = Form("whisper-large-v3-turbo"),  # accepted for client compatibility; ignored
    response_format: str = Form("text"),  # accepted for client compatibility; forced to text
    language: Optional[str] = Form(None),
    prompt: Optional[str] = Form(None),
) -> TranscribeResponse | JSONResponse:
    """Stateless speech-to-text endpoint for messaging voice input.

    Authenticates the active CAMS user in a short self-closing DB session,
    validates magic bytes and size bounds, enforces a per-user rate limit, and
    forwards audio to the server-configured STT provider without persisting bytes.
    """
    _ = model, response_format
    response.headers["Cache-Control"] = "no-store"

    if stt_provider is None:
        return _transcribe_error(
            503,
            "Transcription Unavailable",
            "Voice transcription is not configured.",
        )

    if file is None:
        return _transcribe_error(
            400,
            "Validation Error",
            "Audio file is missing or empty",
        )

    try:
        normalized_language = normalize_language(language)
    except ValueError:
        await file.close()
        return _transcribe_error(
            400,
            "Validation Error",
            "Unsupported language code",
        )

    allowed, retry_after = check_stt_rate_limit(
        str(current_user.id),
        limit=settings.STT_RATE_LIMIT_PER_MINUTE,
    )
    if not allowed:
        await file.close()
        return _transcribe_error(
            429,
            "Rate Limited",
            "Too many voice transcription requests; please try again shortly",
            retry_after=retry_after,
        )

    data, exceeded = await read_bounded_upload(file, settings.STT_MAX_AUDIO_BYTES)
    if exceeded:
        return _transcribe_error(
            413,
            "Payload Too Large",
            "Audio file too large",
        )
    if not data:
        return _transcribe_error(
            400,
            "Validation Error",
            "Audio file is missing or empty",
        )

    sniffed = sniff_audio_format(data)
    if sniffed is None:
        return _transcribe_error(
            400,
            "Validation Error",
            "Unsupported audio type",
        )
    content_type, canonical_filename = sniffed
    normalized_prompt = normalize_prompt(prompt)

    try:
        transcript = await stt_provider.transcribe(
            audio=data,
            filename=canonical_filename,
            content_type=content_type,
            language=normalized_language,
            prompt=normalized_prompt,
        )
    except TranscriptionRateLimitError as exc:
        return _transcribe_error(
            429,
            "Rate Limited",
            str(exc),
            retry_after=exc.retry_after,
        )
    except TranscriptionUnavailableError as exc:
        return _transcribe_error(502, "Transcription Service Unavailable", str(exc))
    except TranscriptionRejectedError as exc:
        return _transcribe_error(400, "Transcription Failed", str(exc))

    return TranscribeResponse(transcript=transcript.strip())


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
