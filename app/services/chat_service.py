"""Chat control-plane service for Tencent messaging MVP."""

import logging
from datetime import datetime, timezone

from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.exceptions import NotFoundError, TencentProviderError, ValidationError
from app.models.activity import Activity
from app.models.chat_group_map import ChatGroupMap
from app.models.chat_group_membership_state import ChatGroupMembershipState
from app.models.chat_provider_identity_map import ChatProviderIdentityMap
from app.models.enums import (
    ChatIdentityStatus,
    ChatMembershipStatus,
    ChatProviderType,
    ChatScopeType,
)
from app.models.organization import Organization
from app.models.user import User
from app.schemas.chat import (
    ChatGroupResponse,
    ChatMembershipActionResponse,
    DirectConversationResponse,
    TencentAuthResponse,
)
from app.services.tencent_chat_service import TencentChatService

logger = logging.getLogger(__name__)


class ChatService:
    """Business logic for chat auth, direct conversation bootstrap, and group sync."""

    @staticmethod
    async def _get_identity_map(session: AsyncSession, user_id: str) -> ChatProviderIdentityMap | None:
        stmt = select(ChatProviderIdentityMap).where(
            ChatProviderIdentityMap.cams_user_id == user_id,
            ChatProviderIdentityMap.provider == ChatProviderType.TENCENT,
        )
        result = await session.exec(stmt)
        return result.first()

    @staticmethod
    async def ensure_identity_map(session: AsyncSession, user_id: str) -> ChatProviderIdentityMap:
        identity = await ChatService._get_identity_map(session=session, user_id=user_id)
        if identity:
            return identity

        provider_user_id = TencentChatService.sanitize_user_id(user_id)
        identity = ChatProviderIdentityMap(
            cams_user_id=user_id,
            provider=ChatProviderType.TENCENT,
            provider_user_id=provider_user_id,
            status=ChatIdentityStatus.ACTIVE,
        )
        session.add(identity)
        await session.commit()
        await session.refresh(identity)
        return identity

    @staticmethod
    async def ensure_tencent_profile_synced(
        session: AsyncSession,
        user: User,
    ) -> ChatProviderIdentityMap:
        """Best-effort sync of CAMS user profile into Tencent global profile."""
        identity = await ChatService.ensure_identity_map(session=session, user_id=user.id)

        try:
            await TencentChatService.import_account(
                identity.provider_user_id,
                user.name,
                user.avatar_url,
            )
            await TencentChatService.set_profile(
                identity.provider_user_id,
                user.name,
                user.avatar_url,
            )
        except Exception as exc:
            identity.last_profile_sync_error = str(exc)
            identity.updated_at = datetime.now(timezone.utc)
            session.add(identity)
            await session.commit()
            logger.warning(
                "tencent_profile_sync_failed cams_user_id=%s provider_user_id=%s error=%s",
                user.id,
                identity.provider_user_id,
                exc,
            )
            return identity

        identity.last_profile_synced_at = datetime.now(timezone.utc)
        identity.last_profile_sync_error = None
        identity.updated_at = datetime.now(timezone.utc)
        session.add(identity)
        await session.commit()
        await session.refresh(identity)
        return identity

    @staticmethod
    async def issue_tencent_auth(session: AsyncSession, user: User) -> TencentAuthResponse:
        identity = await ChatService.ensure_tencent_profile_synced(session=session, user=user)

        payload = TencentChatService.get_auth_payload(identity.provider_user_id)
        identity.last_auth_issued_at = datetime.now(timezone.utc)
        identity.updated_at = datetime.now(timezone.utc)

        session.add(identity)
        await session.commit()

        return TencentAuthResponse(**payload)

    @staticmethod
    async def ensure_direct_conversation(
        session: AsyncSession,
        user: User,
        target_user_id: str,
    ) -> DirectConversationResponse:
        """Resolve a Tencent C2C conversation target for MVP direct messaging."""
        if user.id == target_user_id:
            raise ValidationError("Cannot create a direct conversation with yourself")

        target_user = await session.get(User, target_user_id)
        if not target_user or not target_user.is_active:
            raise NotFoundError("Target user not found")

        _ = await ChatService.ensure_tencent_profile_synced(session=session, user=user)
        target_identity = await ChatService.ensure_tencent_profile_synced(session=session, user=target_user)

        return DirectConversationResponse(
            target_user_id=target_user.id,
            target_provider_user_id=target_identity.provider_user_id,
            conversation_id=f"C2C{target_identity.provider_user_id}",
            target_display_name=target_user.name,
            target_avatar_url=target_user.avatar_url,
        )

    @staticmethod
    async def _get_group_map(
        session: AsyncSession,
        scope_type: ChatScopeType,
        scope_id: int,
    ) -> ChatGroupMap | None:
        stmt = select(ChatGroupMap).where(
            ChatGroupMap.scope_type == scope_type,
            ChatGroupMap.scope_id == scope_id,
        )
        result = await session.exec(stmt)
        return result.first()

    @staticmethod
    async def ensure_activity_group(
        session: AsyncSession,
        activity_id: int,
        actor_user_id: str,
        display_name: str | None = None,
    ) -> ChatGroupMap:
        activity = await session.get(Activity, activity_id)
        if not activity:
            raise NotFoundError("Activity not found")

        existing = await ChatService._get_group_map(session, ChatScopeType.ACTIVITY, activity_id)
        if existing:
            return existing

        # Actually create the group in Tencent
        ext_group_id = TencentChatService.ensure_group(ChatScopeType.ACTIVITY, activity_id)
        display = display_name or activity.title
        await TencentChatService.create_group(ext_group_id, display)

        group = ChatGroupMap(
            scope_type=ChatScopeType.ACTIVITY,
            scope_id=activity_id,
            external_chat_group_id=ext_group_id,
            display_name=display,
            is_public=True,
            created_by_user_id=actor_user_id,
        )
        session.add(group)
        await session.commit()
        await session.refresh(group)
        return group

    @staticmethod
    async def ensure_organization_group(
        session: AsyncSession,
        org_id: int,
        actor_user_id: str,
        display_name: str | None = None,
    ) -> ChatGroupMap:
        org = await session.get(Organization, org_id)
        if not org:
            raise NotFoundError("Organization not found")

        existing = await ChatService._get_group_map(session, ChatScopeType.ORGANIZATION, org_id)
        if existing:
            return existing

        # Actually create the group in Tencent
        ext_group_id = TencentChatService.ensure_group(ChatScopeType.ORGANIZATION, org_id)
        display = display_name or org.name
        await TencentChatService.create_group(ext_group_id, display)

        group = ChatGroupMap(
            scope_type=ChatScopeType.ORGANIZATION,
            scope_id=org_id,
            external_chat_group_id=ext_group_id,
            display_name=display,
            is_public=True,
            created_by_user_id=actor_user_id,
        )
        session.add(group)
        await session.commit()
        await session.refresh(group)
        return group

    @staticmethod
    async def list_my_groups(session: AsyncSession, user_id: str) -> list[ChatGroupResponse]:
        stmt = (
            select(ChatGroupMap)
            .join(
                ChatGroupMembershipState,
                ChatGroupMembershipState.chat_group_map_id == ChatGroupMap.id,
            )
            .where(ChatGroupMembershipState.cams_user_id == user_id)
            .where(ChatGroupMembershipState.membership_status == ChatMembershipStatus.JOINED)
        )
        result = await session.exec(stmt)
        groups = result.all()
        return [
            ChatGroupResponse(
                scope_type=item.scope_type,
                scope_id=item.scope_id,
                external_chat_group_id=item.external_chat_group_id,
                display_name=item.display_name,
                is_public=item.is_public,
                created_at=item.created_at,
                updated_at=item.updated_at,
            )
            for item in groups
        ]

    @staticmethod
    async def get_group_by_external_id(session: AsyncSession, external_group_id: str) -> ChatGroupMap:
        stmt = select(ChatGroupMap).where(ChatGroupMap.external_chat_group_id == external_group_id)
        result = await session.exec(stmt)
        group = result.first()
        if not group:
            raise NotFoundError("Chat group not found")
        return group

    @staticmethod
    async def _set_membership_status(
        session: AsyncSession,
        group_map: ChatGroupMap,
        user_id: str,
        membership_status: ChatMembershipStatus,
    ) -> ChatMembershipActionResponse:
        assert group_map.id is not None, "Chat group map must have an ID"

        stmt = select(ChatGroupMembershipState).where(
            ChatGroupMembershipState.chat_group_map_id == group_map.id,
            ChatGroupMembershipState.cams_user_id == user_id,
        )
        result = await session.exec(stmt)
        membership = result.first()

        now = datetime.now(timezone.utc)
        if membership is None:
            membership = ChatGroupMembershipState(
                chat_group_map_id=group_map.id,
                cams_user_id=user_id,
                membership_status=membership_status,
                last_synced_at=now,
                updated_at=now,
            )
        else:
            membership.membership_status = membership_status
            membership.last_synced_at = now
            membership.updated_at = now

        session.add(membership)
        await session.commit()

        return ChatMembershipActionResponse(
            external_chat_group_id=group_map.external_chat_group_id,
            user_id=user_id,
            membership_status=membership.membership_status,
            updated_at=membership.updated_at,
        )

    @staticmethod
    async def join_activity_group(
        session: AsyncSession,
        user: User,
        activity_id: int,
    ) -> ChatMembershipActionResponse:
        group = await ChatService.ensure_activity_group(
            session=session,
            activity_id=activity_id,
            actor_user_id=user.id,
        )
        identity = await ChatService.ensure_tencent_profile_synced(session=session, user=user)
        await TencentChatService.add_group_member(group.external_chat_group_id, identity.provider_user_id)

        return await ChatService._set_membership_status(
            session=session,
            group_map=group,
            user_id=user.id,
            membership_status=ChatMembershipStatus.JOINED,
        )

    @staticmethod
    async def leave_activity_group(
        session: AsyncSession,
        user: User,
        activity_id: int,
    ) -> ChatMembershipActionResponse:
        group = await ChatService.ensure_activity_group(
            session=session,
            activity_id=activity_id,
            actor_user_id=user.id,
        )
        identity = await ChatService.ensure_identity_map(session=session, user_id=user.id)
        try:
            await TencentChatService.remove_group_member(
                group.external_chat_group_id,
                identity.provider_user_id,
            )
        except TencentProviderError as exc:
            if exc.error_code in TencentChatService.MEMBER_ALREADY_ABSENT_ERROR_CODES:
                logger.warning(
                    "tencent_group_member_already_absent cams_user_id=%s provider_user_id=%s group_id=%s error_code=%s error=%s",
                    user.id,
                    identity.provider_user_id,
                    group.external_chat_group_id,
                    exc.error_code,
                    exc,
                )
            else:
                logger.warning(
                    "tencent_group_leave_failed cams_user_id=%s provider_user_id=%s group_id=%s error_code=%s error=%s",
                    user.id,
                    identity.provider_user_id,
                    group.external_chat_group_id,
                    exc.error_code,
                    exc,
                )
                raise
        return await ChatService._set_membership_status(
            session=session,
            group_map=group,
            user_id=user.id,
            membership_status=ChatMembershipStatus.LEFT,
        )

    @staticmethod
    async def mute_member(
        session: AsyncSession,
        group_map: ChatGroupMap,
        target_user_id: str,
    ) -> ChatMembershipActionResponse:
        target = await session.get(User, target_user_id)
        if not target:
            raise NotFoundError("Target user not found")

        identity = await ChatService.ensure_identity_map(session=session, user_id=target_user_id)
        await TencentChatService.mute_member(group_map.external_chat_group_id, identity.provider_user_id)

        return await ChatService._set_membership_status(
            session=session,
            group_map=group_map,
            user_id=target_user_id,
            membership_status=ChatMembershipStatus.MUTED,
        )

    @staticmethod
    async def remove_member(
        session: AsyncSession,
        group_map: ChatGroupMap,
        target_user_id: str,
    ) -> ChatMembershipActionResponse:
        target = await session.get(User, target_user_id)
        if not target:
            raise NotFoundError("Target user not found")

        identity = await ChatService.ensure_identity_map(session=session, user_id=target_user_id)
        await TencentChatService.remove_member(group_map.external_chat_group_id, identity.provider_user_id)

        return await ChatService._set_membership_status(
            session=session,
            group_map=group_map,
            user_id=target_user_id,
            membership_status=ChatMembershipStatus.KICKED,
        )

    @staticmethod
    async def delete_activity_group(
        session: AsyncSession,
        activity_id: int,
    ) -> bool:
        """Delete activity-scoped chat group mapping and membership snapshots."""
        group = await ChatService._get_group_map(session, ChatScopeType.ACTIVITY, activity_id)
        if not group:
            raise NotFoundError("Activity chat group not found")

        try:
            await TencentChatService.destroy_group(group.external_chat_group_id)
        except TencentProviderError as exc:
            if exc.error_code in TencentChatService.GROUP_ALREADY_DELETED_ERROR_CODES:
                logger.warning(
                    "tencent_group_already_deleted group_id=%s error_code=%s error=%s",
                    group.external_chat_group_id,
                    exc.error_code,
                    exc,
                )
            else:
                logger.warning(
                    "tencent_group_delete_failed group_id=%s error_code=%s error=%s",
                    group.external_chat_group_id,
                    exc.error_code,
                    exc,
                )
                raise

        await session.delete(group)
        await session.commit()
        return True
