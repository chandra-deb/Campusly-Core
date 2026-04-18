"""Chat control-plane endpoints for Tencent messaging MVP."""

from typing import Annotated

from fastapi import APIRouter, Depends, status
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.dependencies.auth import get_current_user
from app.api.dependencies.chat import ChatPermissionVerifier, get_chat_permission_verifier
from app.api.dependencies.core import get_session
from app.models.user import User
from app.schemas.chat import (
    ChatGroupDeleteResponse,
    ChatGroupListResponse,
    ChatGroupResponse,
    ChatMembershipActionResponse,
    DirectConversationResponse,
    TencentAuthResponse,
)
from app.services.chat_service import ChatService


router = APIRouter(prefix="/chat", tags=["Chat"])


@router.post(
    "/tencent-auth",
    response_model=TencentAuthResponse,
    summary="Issue Tencent login credential",
)
async def issue_tencent_auth(
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> TencentAuthResponse:
    """Return Tencent SDK auth payload for current CAMS user."""

    return await ChatService.issue_tencent_auth(session=session, user=current_user)


@router.get(
    "/groups/my",
    response_model=ChatGroupListResponse,
    summary="List my chat groups",
)
async def list_my_groups(
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> ChatGroupListResponse:
    """List groups where current user has joined status in control-plane."""

    items = await ChatService.list_my_groups(session=session, user_id=current_user.id)
    return ChatGroupListResponse(items=items)


@router.post(
    "/direct-conversations/{target_user_id}/ensure",
    response_model=DirectConversationResponse,
    summary="Create or fetch direct conversation bootstrap payload",
)
async def ensure_direct_conversation(
    target_user_id: str,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> DirectConversationResponse:
    """Resolve the Tencent C2C conversation target for one-to-one messaging."""

    return await ChatService.ensure_direct_conversation(
        session=session,
        user=current_user,
        target_user_id=target_user_id,
    )


@router.post(
    "/groups/activities/{activity_id}/ensure",
    response_model=ChatGroupResponse,
    summary="Create or fetch activity group",
)
async def ensure_activity_group(
    activity_id: int,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> ChatGroupResponse:
    """Idempotently create/fetch activity chat group mapping."""

    group = await ChatService.ensure_activity_group(
        session=session,
        activity_id=activity_id,
        actor_user_id=current_user.id,
    )
    return ChatGroupResponse(
        scope_type=group.scope_type,
        scope_id=group.scope_id,
        external_chat_group_id=group.external_chat_group_id,
        display_name=group.display_name,
        is_public=group.is_public,
        created_at=group.created_at,
        updated_at=group.updated_at,
    )


@router.delete(
    "/groups/activities/{activity_id}",
    response_model=ChatGroupDeleteResponse,
    summary="Delete activity group",
)
async def delete_activity_group(
    activity_id: int,
    current_user: Annotated[User, Depends(get_current_user)],
    verifier: Annotated[ChatPermissionVerifier, Depends(get_chat_permission_verifier)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> ChatGroupDeleteResponse:
    """Delete an activity chat group after activity end (president/admin only)."""

    _ = current_user
    await verifier.verify_can_delete_activity_group(activity_id)
    await ChatService.delete_activity_group(session=session, activity_id=activity_id)
    return ChatGroupDeleteResponse(deleted=True, message="Activity chat group deleted")


@router.post(
    "/groups/activities/{activity_id}/join",
    response_model=ChatMembershipActionResponse,
    summary="Join activity group",
)
async def join_activity_group(
    activity_id: int,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> ChatMembershipActionResponse:
    """Idempotently join activity group from CAMS control-plane."""

    return await ChatService.join_activity_group(
        session=session,
        user=current_user,
        activity_id=activity_id,
    )


@router.post(
    "/groups/activities/{activity_id}/leave",
    response_model=ChatMembershipActionResponse,
    summary="Leave activity group",
)
async def leave_activity_group(
    activity_id: int,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> ChatMembershipActionResponse:
    """Leave activity group from CAMS control-plane."""

    return await ChatService.leave_activity_group(
        session=session,
        user=current_user,
        activity_id=activity_id,
    )


@router.post(
    "/groups/organizations/{org_id}/ensure",
    response_model=ChatGroupResponse,
    summary="Create or fetch organization group",
)
async def ensure_organization_group(
    org_id: int,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> ChatGroupResponse:
    """Idempotently create/fetch organization chat group mapping."""

    group = await ChatService.ensure_organization_group(
        session=session,
        org_id=org_id,
        actor_user_id=current_user.id,
    )
    return ChatGroupResponse(
        scope_type=group.scope_type,
        scope_id=group.scope_id,
        external_chat_group_id=group.external_chat_group_id,
        display_name=group.display_name,
        is_public=group.is_public,
        created_at=group.created_at,
        updated_at=group.updated_at,
    )


@router.post(
    "/groups/{group_id}/members/{user_id}/mute",
    response_model=ChatMembershipActionResponse,
    status_code=status.HTTP_200_OK,
    summary="Mute member in group",
)
async def mute_group_member(
    group_id: str,
    user_id: str,
    current_user: Annotated[User, Depends(get_current_user)],
    verifier: Annotated[ChatPermissionVerifier, Depends(get_chat_permission_verifier)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> ChatMembershipActionResponse:
    """Mute a group member (admin/president scope rules apply)."""

    _ = current_user
    group = await ChatService.get_group_by_external_id(session=session, external_group_id=group_id)
    await verifier.verify_can_moderate_group(group)
    return await ChatService.mute_member(session=session, group_map=group, target_user_id=user_id)


@router.post(
    "/groups/{group_id}/members/{user_id}/remove",
    response_model=ChatMembershipActionResponse,
    status_code=status.HTTP_200_OK,
    summary="Remove member from group",
)
async def remove_group_member(
    group_id: str,
    user_id: str,
    current_user: Annotated[User, Depends(get_current_user)],
    verifier: Annotated[ChatPermissionVerifier, Depends(get_chat_permission_verifier)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> ChatMembershipActionResponse:
    """Remove a group member (admin/president scope rules apply)."""

    _ = current_user
    group = await ChatService.get_group_by_external_id(session=session, external_group_id=group_id)
    await verifier.verify_can_moderate_group(group)
    return await ChatService.remove_member(session=session, group_map=group, target_user_id=user_id)
