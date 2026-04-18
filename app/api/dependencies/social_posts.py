"""Dependencies and permission checks for social posts."""

from typing import Annotated, Optional

from fastapi import Depends
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.dependencies.auth import get_current_user
from app.api.dependencies.core import get_session
from app.exceptions import AuthorizationError, NotFoundError
from app.models.activity import Activity
from app.models.activity_registration import ActivityRegistration
from app.models.activity_session import ActivitySession
from app.models.attendance_check import AttendanceCheck
from app.models.attendance_window import AttendanceWindow
from app.models.enums import OrgRole, RegistrationStatus, UserType
from app.models.organization_role import OrganizationRole
from app.models.post import Post
from app.models.post_comment import PostComment
from app.models.student import Student
from app.models.user import User


class SocialPostPermissionVerifier:
    """Permission helper for social module actions."""

    def __init__(self, user: User, session: AsyncSession):
        self.user = user
        self.session = session

    async def _get_student(self) -> Optional[Student]:
        stmt = select(Student).where(Student.user_id == self.user.id)
        result = await self.session.exec(stmt)
        return result.first()

    async def is_president_of_org(self, org_id: int) -> bool:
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

    async def is_member_of_org(self, org_id: int) -> bool:
        if self.user.user_type == UserType.ADMIN:
            return True

        student = await self._get_student()
        if not student or student.id is None:
            return False

        stmt = select(OrganizationRole).where(
            OrganizationRole.student_id == student.id,
            OrganizationRole.org_id == org_id,
            OrganizationRole.is_active == True,
        )
        result = await self.session.exec(stmt)
        return result.first() is not None

    async def verify_org_post_create(self, org_id: int) -> None:
        if self.user.user_type == UserType.ADMIN:
            return

        if not await self.is_president_of_org(org_id):
            raise AuthorizationError(
                "You must be the president of this organization to create official posts."
            )

    async def verify_post_edit_permission(self, post: Post) -> None:
        if self.user.user_type == UserType.ADMIN:
            return

        if post.organization_id is None:
            if post.author_user_id != self.user.id:
                raise AuthorizationError("You can only edit your own blog posts.")
            return

        if await self.is_president_of_org(post.organization_id):
            return

        raise AuthorizationError("Only org presidents can edit official posts for this organization.")

    async def verify_post_read_permission(self, post: Post) -> None:
        if post.status.value == "PUBLISHED":
            return

        # Non-published posts require edit permission.
        await self.verify_post_edit_permission(post)

    async def verify_comment_edit_permission(self, comment: PostComment) -> None:
        if self.user.user_type == UserType.ADMIN:
            return

        if comment.author_user_id != self.user.id:
            raise AuthorizationError("You can only edit or delete your own comments.")

    async def verify_student_can_create_moment(self, activity_id: int) -> Activity:
        activity = await self.session.get(Activity, activity_id)
        if not activity:
            raise NotFoundError(f"Activity with id {activity_id} not found")

        if self.user.user_type == UserType.ADMIN:
            return activity

        student = await self._get_student()
        if not student or student.id is None:
            raise AuthorizationError("Student profile required for MOMENT posts.")

        reg_stmt = select(ActivityRegistration).where(
            ActivityRegistration.student_id == student.id,
            ActivityRegistration.activity_id == activity_id,
            ActivityRegistration.status == RegistrationStatus.REGISTERED,
        )
        reg_result = await self.session.exec(reg_stmt)
        if reg_result.first() is not None:
            return activity

        attendance_stmt = (
            select(AttendanceCheck)
            .join(AttendanceWindow, AttendanceCheck.window_id == AttendanceWindow.id)
            .join(ActivitySession, AttendanceWindow.session_id == ActivitySession.id)
            .where(
                ActivitySession.activity_id == activity_id,
                AttendanceCheck.student_id == student.id,
            )
        )
        attendance_result = await self.session.exec(attendance_stmt)
        if attendance_result.first() is not None:
            return activity

        raise AuthorizationError(
            "You can only create MOMENT posts for activities where you are registered or attended."
        )

    async def verify_student_can_tag_activity(self, activity_id: int, post: Post) -> Activity:
        activity = await self.session.get(Activity, activity_id)
        if not activity:
            raise NotFoundError(f"Activity with id {activity_id} not found")

        if self.user.user_type == UserType.ADMIN:
            return activity

        # Presidents can tag org posts to their own org activities.
        if post.organization_id is not None:
            if activity.org_id == post.organization_id and await self.is_president_of_org(post.organization_id):
                return activity

        student = await self._get_student()
        if not student or student.id is None:
            raise AuthorizationError("Student profile required for activity tagging.")

        reg_stmt = select(ActivityRegistration).where(
            ActivityRegistration.student_id == student.id,
            ActivityRegistration.activity_id == activity_id,
            ActivityRegistration.status == RegistrationStatus.REGISTERED,
        )
        reg_result = await self.session.exec(reg_stmt)
        if reg_result.first() is not None:
            return activity

        attendance_stmt = (
            select(AttendanceCheck)
            .join(AttendanceWindow, AttendanceCheck.window_id == AttendanceWindow.id)
            .join(ActivitySession, AttendanceWindow.session_id == ActivitySession.id)
            .where(
                ActivitySession.activity_id == activity_id,
                AttendanceCheck.student_id == student.id,
            )
        )
        attendance_result = await self.session.exec(attendance_stmt)
        if attendance_result.first() is not None:
            return activity

        raise AuthorizationError(
            "You can only tag activities where you are registered or have attendance records."
        )


async def get_social_post_verifier(
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> SocialPostPermissionVerifier:
    """Provide social permission verifier for current request context."""

    return SocialPostPermissionVerifier(user=current_user, session=session)
