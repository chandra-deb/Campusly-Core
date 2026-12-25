"""
User Service - Business logic for user management.
"""
from collections import defaultdict
from datetime import datetime, timezone

import sqlalchemy as sa
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.exceptions import NotFoundError, ValidationError
from app.models.enums import OrgRole, UserType
from app.models.organization import Organization
from app.models.organization_power_grant import OrganizationPowerGrant
from app.models.organization_role import OrganizationRole
from app.models.student import Student
from app.models.user import User
from app.schemas.user import MeResponse, MeStudentProfile, MeOrganizationRole
from app.services.power_catalog import (
    ALL_FULL_ORG_POWERS,
    compute_effective_org_powers,
)


async def get_user_by_id(user_id: str, session: AsyncSession) -> User:
    """
    Get a user by their ID.
    
    Args:
        user_id: The ID of the user to retrieve
        session: Database session
        
    Returns:
        User object if found
        
    Raises:
        NotFoundError: If user is not found
    """
    result = await session.exec(select(User).where(User.id == user_id))
    user = result.first()
    
    if not user:
        raise NotFoundError(f"User with ID {user_id} not found")
    
    return user


async def get_user_by_email(email: str, session: AsyncSession) -> User:
    """
    Get a user by their email address.
    
    Args:
        email: The email of the user to retrieve
        session: Database session
        
    Returns:
        User object if found
        
    Raises:
        NotFoundError: If user is not found
    """
    result = await session.exec(select(User).where(User.email == email))
    user = result.first()
    
    if not user:
        raise NotFoundError(f"User with email '{email}' not found")
    
    return user


async def update_user_profile(
    user: User,
    session: AsyncSession,
    *,
    new_name: str | None = None,
    new_phone: str | None = None,
    phone_provided: bool = False,
) -> User:
    """
    Update the authenticated user's display name and/or phone number.

    phone_provided distinguishes "leave the phone alone" from "clear the
    phone", which a plain None cannot express.
    """
    changed = False

    if new_name is not None:
        normalized_name = " ".join(new_name.split())

        if len(normalized_name) < 2:
            raise ValidationError("Name must be at least 2 characters long")
        if len(normalized_name) > 100:
            raise ValidationError("Name must be at most 100 characters long")

        if user.name != normalized_name:
            user.name = normalized_name
            session.add(user)
            changed = True

    if phone_provided:
        if user.user_type != UserType.STUDENT:
            raise ValidationError("Only student accounts have a phone number")

        result = await session.exec(
            select(Student).where(Student.user_id == user.id)
        )
        student = result.first()

        if not student:
            raise NotFoundError(f"Student profile for user {user.id} not found")

        normalized_phone = new_phone.strip() if new_phone else None
        if normalized_phone != student.phone:
            student.phone = normalized_phone
            session.add(student)
            changed = True

    if changed:
        await session.commit()
        await session.refresh(user)

    return user


async def update_user_name(
    user: User,
    new_name: str,
    session: AsyncSession,
) -> User:
    """Update a user's display name. Delegates to update_user_profile."""
    return await update_user_profile(user, session, new_name=new_name)


async def get_me_data(user: User, session: AsyncSession) -> MeResponse:
    """
    Get enhanced user profile for /me endpoint.
    
    Includes:
    - Basic user info (id, email, name, user_type, is_active, timestamps)
    - Student profile if STUDENT (student_id, department, year, phone)
    - All active organization roles if student has any
    
    Args:
        user: Authenticated User object
        session: Database session
    
    Returns:
        MeResponse with all user context for Flutter to determine UI
    
    Usage:
        ```python
        @router.get("/me", response_model=MeResponse)
        async def get_me(
            current_user: Annotated[User, Depends(get_current_user)],
            session: Annotated[AsyncSession, Depends(get_session)]
        ):
            return await get_me_data(current_user, session)
        ```
    """
    student_profile: MeStudentProfile | None = None
    organization_roles: list[MeOrganizationRole] = []
    
    if user.user_type == UserType.STUDENT:
        # 1. Get student profile
        result = await session.exec(
            select(Student).where(Student.user_id == user.id)
        )
        student = result.first()
        
        if student:
            student_profile = MeStudentProfile(
                student_id=student.student_id,
                academic_level=student.academic_level,
                department=student.department,
                year=student.year,
                phone=student.phone
            )
            
            # 2. Get all active organization roles in ACTIVE organizations only
            assert student.id is not None, "Student ID should not be None for existing student"

            role_stmt = (
                select(OrganizationRole, Organization.name)
                .join(Organization, Organization.id == OrganizationRole.org_id)
                .where(
                    OrganizationRole.student_id == student.id,
                    OrganizationRole.is_active == True,  # noqa: E712
                    Organization.is_active == True,  # noqa: E712
                )
                .order_by(
                    Organization.id.asc(),
                    OrganizationRole.is_acting.asc(),
                    OrganizationRole.assigned_at.desc().nullslast(),
                    OrganizationRole.id.desc(),
                )
            )
            role_rows = (await session.exec(role_stmt)).all()

            ordered_org_ids: list[int] = []
            seen_org_ids: set[int] = set()
            org_names: dict[int, str] = {}
            pres_by_org: dict[int, OrganizationRole] = {}
            member_by_org: dict[int, OrganizationRole] = {}
            other_by_org: dict[int, OrganizationRole] = {}

            for role, org_name in role_rows:
                oid = int(role.org_id)
                if oid not in seen_org_ids:
                    seen_org_ids.add(oid)
                    ordered_org_ids.append(oid)
                    org_names[oid] = org_name

                if role.role == OrgRole.PRESIDENT:
                    if oid not in pres_by_org:
                        pres_by_org[oid] = role
                elif role.role == OrgRole.MEMBER:
                    if oid not in member_by_org:
                        member_by_org[oid] = role
                else:
                    if oid not in other_by_org:
                        other_by_org[oid] = role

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
                            OrganizationPowerGrant.student_id == student.id,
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

            # Build deduplicated list of active organization roles
            for oid in ordered_org_ids:
                if oid in pres_by_org:
                    role = pres_by_org[oid]
                    organization_roles.append(
                        MeOrganizationRole(
                            org_id=oid,
                            org_name=org_names[oid],
                            role=OrgRole.PRESIDENT,
                            is_active=True,
                            is_acting=bool(role.is_acting),
                            display_title=role.display_title,
                            powers=list(ALL_FULL_ORG_POWERS),
                            can_manage_members=(not role.is_acting),
                        )
                    )
                elif oid in member_by_org:
                    role = member_by_org[oid]
                    organization_roles.append(
                        MeOrganizationRole(
                            org_id=oid,
                            org_name=org_names[oid],
                            role=OrgRole.MEMBER,
                            is_active=True,
                            is_acting=False,
                            display_title=role.display_title,
                            powers=list(
                                compute_effective_org_powers(grants_by_org.get(oid, ()))
                            ),
                            can_manage_members=False,
                        )
                    )
                elif oid in other_by_org:
                    role = other_by_org[oid]
                    organization_roles.append(
                        MeOrganizationRole(
                            org_id=oid,
                            org_name=org_names[oid],
                            role=role.role,
                            is_active=True,
                            is_acting=False,
                            display_title=role.display_title,
                            powers=[],
                            can_manage_members=False,
                        )
                    )
    
    return MeResponse(
        id=user.id,
        email=user.email,
        name=user.name,
        user_type=user.user_type,
        is_active=user.is_active,
        email_verified=user.email_verified,
        created_at=user.created_at,
        last_login=user.last_login,
        student_profile=student_profile,
        organization_roles=organization_roles
    )
