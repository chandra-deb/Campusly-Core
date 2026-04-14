"""Chat permission dependencies for moderator actions."""

from datetime import datetime, timezone
from typing import Annotated

from fastapi import Depends
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.dependencies.auth import get_current_user
from app.api.dependencies.core import get_session
from app.exceptions import AuthorizationError, NotFoundError, ValidationError
from app.models.activity import Activity
from app.models.chat_group_map import ChatGroupMap
from app.models.enums import ChatScopeType, OrgRole, UserType
from app.models.organization_role import OrganizationRole
from app.models.student import Student
from app.models.user import User


class ChatPermissionVerifier:
    """Permission helper for chat moderator endpoints."""

    def __init__(self, user: User, session: AsyncSession):
        self.user = user
        self.session = session

    async def _get_student(self) -> Student | None:
        stmt = select(Student).where(Student.user_id == self.user.id)
        result = await self.session.exec(stmt)
        return result.first()

    async def _is_president_of_org(self, org_id: int) -> bool:
        if self.user.user_type == UserType.ADMIN:
            return True

        student = await self._get_student()
        if not student or student.id is None:
            return False

        stmt = select(OrganizationRole).where(
            OrganizationRole.student_id == student.id,
            OrganizationRole.org_id == org_id,
            OrganizationRole.role == OrgRole.PRESIDENT,
            OrganizationRole.is_active == True,
        )
        result = await self.session.exec(stmt)
        return result.first() is not None

    async def verify_can_moderate_group(self, group_map: ChatGroupMap) -> None:
        if self.user.user_type == UserType.ADMIN:
            return

        if group_map.scope_type == ChatScopeType.ORGANIZATION:
            if await self._is_president_of_org(group_map.scope_id):
                return
            raise AuthorizationError("Only organization presidents/admins can moderate this group")

        if group_map.scope_type == ChatScopeType.ACTIVITY:
            # For activity groups, only admins can moderate in MVP to avoid cross-lookup complexity.
            raise AuthorizationError("Only admins can moderate activity groups in MVP")

        raise AuthorizationError("You do not have permission to moderate this group")

    async def verify_can_delete_activity_group(self, activity_id: int) -> None:
        """Allow admins or owning-org presidents to delete group after activity end."""
        activity = await self.session.get(Activity, activity_id)
        if not activity:
            raise NotFoundError("Activity not found")

        now = datetime.now(timezone.utc)
        if activity.end_date is None or activity.end_date > now:
            raise ValidationError("Activity group can be deleted only after the activity ends")

        if self.user.user_type == UserType.ADMIN:
            return

        if await self._is_president_of_org(activity.org_id):
            return

        raise AuthorizationError("Only owning-organization president or admin can delete this activity group")


async def get_chat_permission_verifier(
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> ChatPermissionVerifier:
    """Provide chat permission verifier for request context."""

    return ChatPermissionVerifier(user=current_user, session=session)
