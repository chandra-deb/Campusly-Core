"""Centralized C6 v3 PermissionService for Org Members, Dynamic Power Grants, and Personal Assistant.

Invariants (`core-org-powers-v3.md` §3):
    - Inactive or `None` users hold zero powers everywhere.
    - Platform `ADMIN` holds all live operational powers + derived `personal_assistant.use`
      across every active organization; `can_manage_members` is True only for orgs where
      `org.created_by == user.id`.
    - Students with an active `OrganizationRole(role=PRESIDENT, is_active=True)` (real or acting)
      in an active organization inherit all live operational powers + `personal_assistant.use`;
      real (`is_acting=False`) takes precedence over acting (`is_acting=True`) and is the sole
      student role with `can_manage_members=True`.
    - Students with an active `OrganizationRole(role=MEMBER, is_active=True)` in an active org
      hold the transitive implication closure of their non-revoked, non-expired rows in
      `organization_power_grants` (`expires_at IS NULL OR expires_at > now`), plus derived
      `personal_assistant.use` iff that effective operational set is non-empty.
    - All serialized `powers` tuples are sorted alphabetically.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Literal, Optional

import sqlalchemy as sa
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.exceptions import AuthorizationError
from app.models.activity import Activity
from app.models.enums import OrgRole, UserType
from app.models.organization import Organization
from app.models.organization_power_grant import OrganizationPowerGrant
from app.models.organization_role import OrganizationRole
from app.models.student import Student
from app.models.user import User
from app.services.power_catalog import (
    ALL_FULL_ORG_POWERS,
    ALL_KNOWN_POWERS_SET,
    ALL_OPERATIONAL_POWERS,
    ALL_OPERATIONAL_POWERS_SET,
    POWER_ACTIVITY_CREATE,
    POWER_ACTIVITY_EDIT,
    POWER_ACTIVITY_PUBLISH,
    POWER_ACTIVITY_READ_INTERNAL,
    POWER_ATTENDANCE_MANAGE,
    POWER_ATTENDANCE_READ_STATS,
    POWER_GROUP_ASSISTANT_MANAGE,
    POWER_GROUP_NOTICE_SEND,
    POWER_PERSONAL_ASSISTANT_USE,
    POWER_REGISTRATION_READ,
    POWER_REGISTRATION_REVIEW,
    POWER_VOLUNTEER_MANAGE,
    compute_effective_org_powers,
    expand_implied_powers,
)

__all__ = [
    "ALL_FULL_ORG_POWERS",
    "ALL_KNOWN_POWERS_SET",
    "ALL_OPERATIONAL_POWERS",
    "ALL_OPERATIONAL_POWERS_SET",
    "AuthorizedOrgContext",
    "POWER_ACTIVITY_CREATE",
    "POWER_ACTIVITY_EDIT",
    "POWER_ACTIVITY_PUBLISH",
    "POWER_ACTIVITY_READ_INTERNAL",
    "POWER_ATTENDANCE_MANAGE",
    "POWER_ATTENDANCE_READ_STATS",
    "POWER_GROUP_ASSISTANT_MANAGE",
    "POWER_GROUP_NOTICE_SEND",
    "POWER_PERSONAL_ASSISTANT_USE",
    "POWER_REGISTRATION_READ",
    "POWER_REGISTRATION_REVIEW",
    "POWER_VOLUNTEER_MANAGE",
    "PermissionService",
]


@dataclass(frozen=True)
class AuthorizedOrgContext:
    """An active organization where the user holds at least one effective operational power."""

    org_id: int
    name: str
    role: Literal["PRESIDENT", "MEMBER", "ADMIN"]
    is_acting: bool
    display_title: Optional[str]
    powers: tuple[str, ...]  # Alphabetically sorted effective powers (incl. personal_assistant.use)
    can_manage_members: bool  # True ONLY for real PRESIDENT (or org-owning ADMIN)
    can_manage_acting_presidents: bool = False  # True ONLY for real student PRESIDENT


class PermissionService:
    """Centralized capability & governance checks (`C6 v3`)."""

    @staticmethod
    async def _resolve_user_org_powers(
        session: AsyncSession,
        user: Optional[User],
        org_id: int,
        *,
        now: Optional[datetime] = None,
    ) -> frozenset[str]:
        """Resolve effective named powers held by `user` for active `org_id`."""
        if user is None or not user.is_active:
            return frozenset()

        if user.user_type == UserType.ADMIN:
            org = await session.get(Organization, org_id)
            if org is None or not org.is_active:
                return frozenset()
            return ALL_KNOWN_POWERS_SET

        role_rows = (
            await session.exec(
                select(OrganizationRole.student_id, OrganizationRole.role)
                .join(Student, Student.id == OrganizationRole.student_id)
                .join(Organization, Organization.id == OrganizationRole.org_id)
                .where(
                    Student.user_id == user.id,
                    OrganizationRole.org_id == org_id,
                    OrganizationRole.is_active == True,  # noqa: E712
                    Organization.is_active == True,  # noqa: E712
                )
            )
        ).all()

        if not role_rows:
            return frozenset()

        student_id = int(role_rows[0][0])
        roles = {r[1] for r in role_rows}
        if OrgRole.PRESIDENT in roles:
            return ALL_KNOWN_POWERS_SET

        if OrgRole.MEMBER not in roles:
            return frozenset()

        now_utc = now or datetime.now(timezone.utc)
        raw_grants = (
            await session.exec(
                select(OrganizationPowerGrant.power).where(
                    OrganizationPowerGrant.org_id == org_id,
                    OrganizationPowerGrant.student_id == student_id,
                    OrganizationPowerGrant.revoked_at.is_(None),
                    sa.or_(
                        OrganizationPowerGrant.expires_at.is_(None),
                        OrganizationPowerGrant.expires_at > now_utc,
                    ),
                )
            )
        ).all()
        effective = expand_implied_powers(raw_grants)
        if not effective:
            return frozenset()
        return effective | {POWER_PERSONAL_ASSISTANT_USE}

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
        if power not in ALL_KNOWN_POWERS_SET:
            raise ValueError(f"Unknown permission power: {power!r}")

        if user is None or not user.is_active:
            return False

        target_org_id: Optional[int] = org_id
        if resource is not None:
            if target_org_id is not None and target_org_id != resource.org_id:
                return False
            target_org_id = resource.org_id

        if power == POWER_PERSONAL_ASSISTANT_USE:
            if target_org_id is not None:
                return bool(await cls._resolve_user_org_powers(session, user, target_org_id))
            if user.user_type == UserType.ADMIN:
                return True
            return bool(await cls.list_authorized_organizations(session, user))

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
        """List active organizations where `user` holds >=1 operational power, ordered by org_id ASC."""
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
                    display_title=None,
                    powers=ALL_FULL_ORG_POWERS,
                    can_manage_members=(org.created_by == user.id),
                    can_manage_acting_presidents=False,
                )
                for org in orgs
                if org.id is not None
            ]

        rows = (
            await session.exec(
                select(
                    Organization.id,
                    Organization.name,
                    OrganizationRole.student_id,
                    OrganizationRole.role,
                    OrganizationRole.is_acting,
                    OrganizationRole.display_title,
                )
                .join(OrganizationRole, OrganizationRole.org_id == Organization.id)
                .join(Student, Student.id == OrganizationRole.student_id)
                .where(
                    Student.user_id == user.id,
                    OrganizationRole.is_active == True,  # noqa: E712
                    OrganizationRole.role.in_([OrgRole.PRESIDENT, OrgRole.MEMBER]),
                    Organization.is_active == True,  # noqa: E712
                )
                .order_by(
                    Organization.id.asc(),
                    OrganizationRole.is_acting.asc(),
                    OrganizationRole.assigned_at.desc().nullslast(),
                    OrganizationRole.id.desc(),
                )
            )
        ).all()

        if not rows:
            return []

        student_id = int(rows[0][2])
        org_names: dict[int, str] = {}
        pres_by_org: dict[int, tuple[bool, Optional[str]]] = {}
        member_by_org: dict[int, Optional[str]] = {}
        ordered_org_ids: list[int] = []
        seen_orgs: set[int] = set()

        for raw_org_id, org_name, _sid, role, is_acting, display_title in rows:
            if raw_org_id is None:
                continue
            oid = int(raw_org_id)
            if oid not in seen_orgs:
                seen_orgs.add(oid)
                ordered_org_ids.append(oid)
                org_names[oid] = org_name

            if role == OrgRole.PRESIDENT:
                # Rows are ordered by is_acting ASC (False before True), then newest first.
                if oid not in pres_by_org:
                    pres_by_org[oid] = (bool(is_acting), display_title)
            elif role == OrgRole.MEMBER:
                if oid not in member_by_org:
                    member_by_org[oid] = display_title

        member_only_org_ids = [
            oid for oid in ordered_org_ids if oid not in pres_by_org and oid in member_by_org
        ]
        grants_by_org: dict[int, list[str]] = defaultdict(list)
        if member_only_org_ids:
            now_utc = datetime.now(timezone.utc)
            grant_rows = (
                await session.exec(
                    select(
                        OrganizationPowerGrant.org_id,
                        OrganizationPowerGrant.power,
                    ).where(
                        OrganizationPowerGrant.student_id == student_id,
                        OrganizationPowerGrant.org_id.in_(member_only_org_ids),
                        OrganizationPowerGrant.revoked_at.is_(None),
                        sa.or_(
                            OrganizationPowerGrant.expires_at.is_(None),
                            OrganizationPowerGrant.expires_at > now_utc,
                        ),
                    )
                )
            ).all()
            for g_org_id, g_power in grant_rows:
                grants_by_org[int(g_org_id)].append(g_power)

        results: list[AuthorizedOrgContext] = []
        for oid in ordered_org_ids:
            if oid in pres_by_org:
                is_acting, display_title = pres_by_org[oid]
                results.append(
                    AuthorizedOrgContext(
                        org_id=oid,
                        name=org_names[oid],
                        role="PRESIDENT",
                        is_acting=is_acting,
                        display_title=display_title,
                        powers=ALL_FULL_ORG_POWERS,
                        can_manage_members=(not is_acting),
                        can_manage_acting_presidents=(not is_acting),
                    )
                )
            elif oid in member_by_org:
                effective = compute_effective_org_powers(grants_by_org.get(oid, ()))
                if not effective:
                    continue
                results.append(
                    AuthorizedOrgContext(
                        org_id=oid,
                        name=org_names[oid],
                        role="MEMBER",
                        is_acting=False,
                        display_title=member_by_org[oid],
                        powers=effective,
                        can_manage_members=False,
                        can_manage_acting_presidents=False,
                    )
                )
        return results

    @staticmethod
    async def can_view_org_team(
        session: AsyncSession,
        user: Optional[User],
        org_id: int,
    ) -> bool:
        """True for active real PRESIDENT, active Acting President, or org-owning ADMIN of active `org_id`."""
        if user is None or not user.is_active:
            return False

        org = await session.get(Organization, org_id)
        if org is None or not org.is_active:
            return False

        if user.user_type == UserType.ADMIN:
            return org.created_by == user.id

        row = (
            await session.exec(
                select(OrganizationRole.id)
                .join(Student, Student.id == OrganizationRole.student_id)
                .where(
                    Student.user_id == user.id,
                    OrganizationRole.org_id == org_id,
                    OrganizationRole.role == OrgRole.PRESIDENT,
                    OrganizationRole.is_active == True,  # noqa: E712
                )
                .limit(1)
            )
        ).first()
        return row is not None

    @staticmethod
    async def is_real_president(
        session: AsyncSession,
        user: Optional[User],
        org_id: int,
    ) -> bool:
        """True ONLY for an active real student PRESIDENT (`is_acting=False`) of active `org_id`.

        Matches `require_real_president_of_org` (`auth.py:395-432`) verbatim — returns False
        for Acting Presidents, Members, and non-student ADMINs.
        """
        if user is None or not user.is_active or user.user_type != UserType.STUDENT:
            return False

        org = await session.get(Organization, org_id)
        if org is None or not org.is_active:
            return False

        row = (
            await session.exec(
                select(OrganizationRole.id)
                .join(Student, Student.id == OrganizationRole.student_id)
                .where(
                    Student.user_id == user.id,
                    OrganizationRole.org_id == org_id,
                    OrganizationRole.role == OrgRole.PRESIDENT,
                    OrganizationRole.is_active == True,  # noqa: E712
                    OrganizationRole.is_acting == False,  # noqa: E712
                )
                .limit(1)
            )
        ).first()
        return row is not None

    @staticmethod
    async def can_manage_org_members(
        session: AsyncSession,
        user: Optional[User],
        org_id: int,
    ) -> bool:
        """True ONLY for active real PRESIDENT (`is_acting=False`) or org-owning ADMIN of active `org_id`."""
        if user is None or not user.is_active:
            return False

        org = await session.get(Organization, org_id)
        if org is None or not org.is_active:
            return False

        if user.user_type == UserType.ADMIN:
            return org.created_by == user.id

        row = (
            await session.exec(
                select(OrganizationRole.id)
                .join(Student, Student.id == OrganizationRole.student_id)
                .where(
                    Student.user_id == user.id,
                    OrganizationRole.org_id == org_id,
                    OrganizationRole.role == OrgRole.PRESIDENT,
                    OrganizationRole.is_active == True,  # noqa: E712
                    OrganizationRole.is_acting == False,  # noqa: E712
                )
                .limit(1)
            )
        ).first()
        return row is not None

