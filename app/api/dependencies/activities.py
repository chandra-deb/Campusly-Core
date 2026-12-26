"""
Activity dependencies for permission checking.
Enforces V3 PermissionService capabilities on aligned organizer routes while
preserving additive-union `reviewer_emails` access and President-only checks on
out-of-scope routes.
"""
from typing import Annotated, Optional, Sequence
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
from app.services.permission_service import (
    POWER_ACTIVITY_CREATE,
    POWER_REGISTRATION_REVIEW,
    PermissionService,
)


def is_activity_reviewer(user: User, activity: Activity) -> bool:
    """Return True iff active `user`'s email matches an entry in `activity.reviewer_emails`."""
    if not user.is_active or not user.email or not activity.reviewer_emails:
        return False
    user_email = user.email.strip().lower()
    return any(
        isinstance(raw, str) and raw.strip().lower() == user_email
        for raw in activity.reviewer_emails
    )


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
        Verify user holds `activity.create` on active `org_id`.
        """
        await PermissionService.require(
            self.session,
            self.user,
            POWER_ACTIVITY_CREATE,
            org_id=org_id,
            message="You do not have permission to create activities for this organization.",
        )

    async def verify_power(
        self,
        activity_id: int,
        power: str,
        *,
        allow_reviewer: bool = False,
        message: Optional[str] = None,
    ) -> Activity:
        """Fetch an activity and require `power` via PermissionService (optionally OR `reviewer_emails`)."""
        return await self.verify_any_power(
            activity_id,
            (power,),
            allow_reviewer=allow_reviewer,
            message=message,
        )

    async def verify_any_power(
        self,
        activity_id: int,
        powers: Sequence[str],
        *,
        allow_reviewer: bool = False,
        message: Optional[str] = None,
    ) -> Activity:
        """Fetch an activity and require at least one power in `powers` (optionally OR `reviewer_emails`)."""
        activity = await self.session.get(Activity, activity_id)
        if not activity:
            raise NotFoundError(f"Activity with id {activity_id} not found")

        for power in powers:
            if await PermissionService.can(
                self.session,
                self.user,
                power,
                resource=activity,
            ):
                return activity

        if allow_reviewer and is_activity_reviewer(self.user, activity):
            return activity

        raise AuthorizationError(
            message or "You do not have permission to perform this action on this activity."
        )

    async def verify_modification_permission(self, activity_id: int) -> Activity:
        """
        Verify user is President of the organization that owns the activity (or Admin).
        Retained for out-of-V3-M1-scope President-only routes (special checks, member invite,
        cancel registration, stamp rules, competition results, team mode).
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

    async def verify_review_permission(self, activity_id: int) -> Activity:
        """
        Verify user holds `registration.review` on the activity OR is listed in `reviewer_emails`.
        """
        return await self.verify_power(
            activity_id,
            POWER_REGISTRATION_REVIEW,
            allow_reviewer=True,
            message="You do not have permission to review applications for this activity.",
        )


async def get_activity_verifier(
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)]
) -> ActivityPermissionVerifier:
    """
    Dependency that returns a permission verifier for the current user.
    """
    return ActivityPermissionVerifier(user=current_user, session=session)
