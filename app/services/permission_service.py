"""Centralized C6 PermissionService for V2 Personal Assistant and organizer routes.

Invariants:
    - V2 grants all 8 named organizer powers exclusively to platform `ADMIN` users and
      students holding an active `OrganizationRole(role=PRESIDENT, is_active=True)`
      (both `is_acting=False` and `is_acting=True`) in an active organization.
    - `VICE_PRESIDENT` and `MEMBER` hold zero V2 powers.
    - Designed so V3 delegated org-member grants extend only `_resolve_user_org_powers`
      and `list_authorized_organizations` inside this service.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Optional

from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.exceptions import AuthorizationError
from app.models.activity import Activity
from app.models.enums import OrgRole, UserType
from app.models.organization import Organization
from app.models.organization_role import OrganizationRole
from app.models.student import Student
from app.models.user import User

POWER_PERSONAL_ASSISTANT_USE = "personal_assistant.use"
POWER_ACTIVITY_READ_INTERNAL = "activity.read_internal"
POWER_ACTIVITY_CREATE = "activity.create"
POWER_ACTIVITY_EDIT = "activity.edit"
POWER_ACTIVITY_PUBLISH = "activity.publish"
POWER_ATTENDANCE_READ_STATS = "attendance.read_stats"
POWER_ATTENDANCE_MANAGE = "attendance.manage"
POWER_VOLUNTEER_MANAGE = "volunteer.manage"

ALL_V2_POWERS: tuple[str, ...] = (
    POWER_PERSONAL_ASSISTANT_USE,
    POWER_ACTIVITY_READ_INTERNAL,
    POWER_ACTIVITY_CREATE,
    POWER_ACTIVITY_EDIT,
    POWER_ACTIVITY_PUBLISH,
    POWER_ATTENDANCE_READ_STATS,
    POWER_ATTENDANCE_MANAGE,
    POWER_VOLUNTEER_MANAGE,
)
_ALL_V2_POWERS_SET: frozenset[str] = frozenset(ALL_V2_POWERS)


@dataclass(frozen=True)
class AuthorizedOrgContext:
    """An active organization the user is authorized to manage in V2."""

    org_id: int
    name: str
    role: Literal["PRESIDENT", "ADMIN"]
    is_acting: bool
    powers: tuple[str, ...] = ALL_V2_POWERS


class PermissionService:
    """Centralized capability checks (`C6`) for organizer operations."""

    @staticmethod
    async def _resolve_user_org_powers(
        session: AsyncSession,
        user: User,
        org_id: int,
    ) -> frozenset[str]:
        """Resolve named powers held by `user` for `org_id`.

        V3 extension point: union delegated per-member grants here without modifying callers.
        """
        if not user.is_active:
            return frozenset()

        if user.user_type == UserType.ADMIN:
            org = await session.get(Organization, org_id)
            if org is None or not org.is_active:
                return frozenset()
            return _ALL_V2_POWERS_SET

        stmt = (
            select(OrganizationRole.id)
            .join(Student, Student.id == OrganizationRole.student_id)
            .join(Organization, Organization.id == OrganizationRole.org_id)
            .where(
                Student.user_id == user.id,
                OrganizationRole.org_id == org_id,
                OrganizationRole.role == OrgRole.PRESIDENT,
                OrganizationRole.is_active == True,  # noqa: E712
                Organization.is_active == True,  # noqa: E712
            )
            .limit(1)
        )
        has_president_role = (await session.exec(stmt)).first() is not None
        if has_president_role:
            return _ALL_V2_POWERS_SET
        return frozenset()

    @classmethod
    async def can(
        cls,
        session: AsyncSession,
        user: Optional[User],
        power: str,
        *,
        org_id: Optional[int] = None,
        resource: Optional[Activity] = None,
    ) -> bool:
        """Return True iff `user` currently holds `power` (scoped to `org_id`/`resource`)."""
        if power not in _ALL_V2_POWERS_SET:
            raise ValueError(f"Unknown V2 permission power: {power!r}")

        if user is None or not user.is_active:
            return False

        if power == POWER_PERSONAL_ASSISTANT_USE:
            if user.user_type == UserType.ADMIN:
                return True
            stmt = (
                select(OrganizationRole.id)
                .join(Student, Student.id == OrganizationRole.student_id)
                .join(Organization, Organization.id == OrganizationRole.org_id)
                .where(
                    Student.user_id == user.id,
                    OrganizationRole.role == OrgRole.PRESIDENT,
                    OrganizationRole.is_active == True,  # noqa: E712
                    Organization.is_active == True,  # noqa: E712
                )
                .limit(1)
            )
            return (await session.exec(stmt)).first() is not None

        target_org_id: Optional[int] = org_id
        if resource is not None:
            if target_org_id is not None and target_org_id != resource.org_id:
                return False
            target_org_id = resource.org_id

        if target_org_id is None:
            return False

        powers = await cls._resolve_user_org_powers(session, user, target_org_id)
        return power in powers

    @classmethod
    async def require(
        cls,
        session: AsyncSession,
        user: Optional[User],
        power: str,
        *,
        org_id: Optional[int] = None,
        resource: Optional[Activity] = None,
        message: Optional[str] = None,
    ) -> None:
        """Verify `can(...)` or raise `AuthorizationError`."""
        allowed = await cls.can(
            session,
            user,
            power,
            org_id=org_id,
            resource=resource,
        )
        if not allowed:
            raise AuthorizationError(
                message or f"Missing required organizer permission: {power}"
            )

    @classmethod
    async def list_authorized_organizations(
        cls,
        session: AsyncSession,
        user: Optional[User],
    ) -> list[AuthorizedOrgContext]:
        """List active organizations where `user` holds V2 organizer powers, ordered by org_id ASC."""
        if user is None or not user.is_active:
            return []

        if user.user_type == UserType.ADMIN:
            orgs = (
                await session.exec(
                    select(Organization)
                    .where(Organization.is_active == True)  # noqa: E712
                    .order_by(Organization.id.asc())
                )
            ).all()
            return [
                AuthorizedOrgContext(
                    org_id=int(org.id),
                    name=org.name,
                    role="ADMIN",
                    is_acting=False,
                    powers=ALL_V2_POWERS,
                )
                for org in orgs
                if org.id is not None
            ]

        rows = (
            await session.exec(
                select(Organization.id, Organization.name, OrganizationRole.is_acting)
                .join(OrganizationRole, OrganizationRole.org_id == Organization.id)
                .join(Student, Student.id == OrganizationRole.student_id)
                .where(
                    Student.user_id == user.id,
                    OrganizationRole.role == OrgRole.PRESIDENT,
                    OrganizationRole.is_active == True,  # noqa: E712
                    Organization.is_active == True,  # noqa: E712
                )
                .order_by(Organization.id.asc(), OrganizationRole.is_acting.asc())
            )
        ).all()

        results: list[AuthorizedOrgContext] = []
        seen_org_ids: set[int] = set()
        for raw_org_id, org_name, is_acting in rows:
            if raw_org_id is None:
                continue
            oid = int(raw_org_id)
            if oid in seen_org_ids:
                continue
            seen_org_ids.add(oid)
            results.append(
                AuthorizedOrgContext(
                    org_id=oid,
                    name=org_name,
                    role="PRESIDENT",
                    is_acting=bool(is_acting),
                    powers=ALL_V2_POWERS,
                )
            )
        return results
