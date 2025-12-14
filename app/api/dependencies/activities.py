"""
Activity dependencies for permission checking.
Ensures only presidents can create/manage activities for their organizations.
"""
from typing import Annotated
from fastapi import Depends
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.dependencies.core import get_session
from app.api.dependencies.auth import get_current_user
from app.models.user import User
from app.models.student import Student
from app.models.organization_role import OrganizationRole
from app.models.activity import Activity
from app.models.enums import OrgRole, UserType
from app.exceptions import AuthorizationError, NotFoundError


class ActivityPermissionVerifier:
    """
    Helper class to verify activity-related permissions.
    Injected as a dependency.
    """
    def __init__(self, user: User, session: AsyncSession):
        self.user = user
        self.session = session

    async def verify_create_permission(self, org_id: int) -> None:
        """
        Verify user is President of the target organization.
        """
        # 1. Admin Override
        if self.user.user_type == UserType.ADMIN:
            return

        # 2. Must be a student
        # We need to fetch the student profile if not already loaded
        stmt = select(Student).where(Student.user_id == self.user.id)
        result = await self.session.exec(stmt)
        student = result.first()

        if not student:
             raise AuthorizationError("User is not a student")

        # 3. Check Organization Role
        stmt = select(OrganizationRole).where(
            OrganizationRole.student_id == student.id,
            OrganizationRole.org_id == org_id,
            OrganizationRole.role == OrgRole.PRESIDENT,
            OrganizationRole.is_active == True
        )
        result = await self.session.exec(stmt)
        role = result.first()

        if not role:
            raise AuthorizationError(
                "You must be the President of this organization to create activities."
            )

    async def verify_modification_permission(self, activity_id: int) -> Activity:
        """
        Verify user is President of the organization that owns the activity.
        Returns the activity if found and permitted.
        """
        # 1. Fetch Activity
        activity = await self.session.get(Activity, activity_id)
        if not activity:
            raise NotFoundError(f"Activity with id {activity_id} not found")

        # 2. Admin Override
        if self.user.user_type == UserType.ADMIN:
            return activity

        # 3. Must be a student
        stmt = select(Student).where(Student.user_id == self.user.id)
        result = await self.session.exec(stmt)
        student = result.first()

        if not student:
             raise AuthorizationError("User is not a student")

        # 4. Check Organization Role for the activity's org
        stmt = select(OrganizationRole).where(
            OrganizationRole.student_id == student.id,
            OrganizationRole.org_id == activity.org_id,
            OrganizationRole.role == OrgRole.PRESIDENT,
            OrganizationRole.is_active == True
        )
        result = await self.session.exec(stmt)
        role = result.first()

        if not role:
            raise AuthorizationError(
                "You must be the President of the owning organization to manage this activity."
            )
            
        return activity


async def get_activity_verifier(
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)]
) -> ActivityPermissionVerifier:
    """
    Dependency that returns a permission verifier for the current user.
    """
    return ActivityPermissionVerifier(user=current_user, session=session)
