"""
Organization Service - Business logic for organization-related operations.
Contains helper functions for organization membership checks and queries.
"""
from datetime import datetime, timezone

from sqlalchemy import func
from sqlalchemy.orm import selectinload
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.exceptions import ConflictError, NotFoundError, ValidationError
from app.models.enums import OrgRole, UserType
from app.models.organization import Organization
from app.models.organization_role import OrganizationRole
from app.models.student import Student
from app.models.user import User
from app.schemas.organization import (
    OrganizationDetailResponse,
    OrganizationInfoResponse,
    OrganizationMemberCreateRequest,
    OrganizationMemberResponse,
    OrganizationMembersResponse,
    OrganizationResponse,
    OrganizationUpdate,
    OrganizationMemberUpdateRequest,
    PresidentInfoResponse,
)


def _to_president_response(role: OrganizationRole) -> PresidentInfoResponse:
    """Map an OrganizationRole (PRESIDENT) to PresidentInfoResponse."""
    assert role.id is not None, "Role ID should not be None for existing role"

    return PresidentInfoResponse(
        role_id=role.id,
        assigned_at=role.assigned_at.isoformat() if role.assigned_at else "",
        is_active=role.is_active,
        student_id=role.student.student_id,
        department=role.student.department,
        year=role.student.year,
        phone=role.student.phone,
        user_id=role.student.user.id,
        name=role.student.user.name,
        email=role.student.user.email,
    )


def _to_member_response(role: OrganizationRole) -> OrganizationMemberResponse:
    """Map an OrganizationRole to a detailed member response payload."""
    assert role.id is not None, "Role ID should not be None for existing role"

    return OrganizationMemberResponse(
        role_id=role.id,
        org_id=role.org_id,
        role=role.role,
        assigned_at=role.assigned_at.isoformat() if role.assigned_at else "",
        is_active=role.is_active,
        student_id=role.student.student_id,
        department=role.student.department,
        year=role.student.year,
        phone=role.student.phone,
        user_id=role.student.user.id,
        name=role.student.user.name,
        email=role.student.user.email,
    )


async def _get_admin_email_by_id(session: AsyncSession, admin_user_id: str | None) -> str | None:
    """Resolve an admin user ID to email for API response payloads."""
    if not admin_user_id:
        return None

    admin_user = await session.get(User, admin_user_id)
    if not admin_user:
        return None

    return admin_user.email


async def to_organization_response(
    session: AsyncSession,
    org: Organization,
) -> OrganizationResponse:
    """Map an Organization model to OrganizationResponse with creator email."""
    assert org.id is not None, "Organization ID should not be None for existing organization"

    created_by_email = await _get_admin_email_by_id(session=session, admin_user_id=org.created_by)

    return OrganizationResponse(
        id=org.id,
        name=org.name,
        description=org.description,
        logo_url=org.logo_url,
        is_active=org.is_active,
        created_by=created_by_email,
    )


async def to_organization_responses(
    session: AsyncSession,
    organizations: list[Organization],
) -> list[OrganizationResponse]:
    """Map a list of Organization models to response payloads with creator emails."""
    if not organizations:
        return []

    creator_ids = {org.created_by for org in organizations if org.created_by}
    creator_email_map: dict[str, str] = {}

    if creator_ids:
        statement = select(User.id, User.email).where(User.id.in_(creator_ids))
        result = await session.exec(statement)
        creator_email_map = {user_id: email for user_id, email in result.all()}

    responses: list[OrganizationResponse] = []
    for org in organizations:
        assert org.id is not None, "Organization ID should not be None for existing organization"
        responses.append(
            OrganizationResponse(
                id=org.id,
                name=org.name,
                description=org.description,
                logo_url=org.logo_url,
                is_active=org.is_active,
                created_by=creator_email_map.get(org.created_by) if org.created_by else None,
            )
        )

    return responses


async def _get_role_with_details(session: AsyncSession, role_id: int) -> OrganizationRole:
    """Fetch an organization role with student+user eager loaded."""
    statement = (
        select(OrganizationRole)
        .options(
            selectinload(OrganizationRole.student)  # pyright: ignore[reportArgumentType]
            .selectinload(Student.user)  # pyright: ignore[reportArgumentType]
        )
        .where(OrganizationRole.id == role_id)
    )
    result = await session.exec(statement)
    role = result.first()

    if not role:
        raise NotFoundError("Organization role not found")

    return role


async def _get_student_from_user_id(session: AsyncSession, student_user_id: str) -> Student:
    """Resolve a student profile from a user_id and validate user type."""
    user = await session.get(User, student_user_id)
    if not user:
        raise NotFoundError("User not found")

    if user.user_type != UserType.STUDENT:
        raise ValidationError("User is not a student")

    statement = select(Student).where(Student.user_id == student_user_id)
    result = await session.exec(statement)
    student = result.first()

    if not student:
        raise NotFoundError("Student profile not found")

    return student


async def get_org_info_by_id(
    session: AsyncSession,
    org_id: int,
) -> OrganizationInfoResponse:
    """Get basic organization info by ID."""
    statement = select(Organization).where(Organization.id == org_id)
    result = await session.exec(statement)
    org = result.first()

    if not org:
        raise NotFoundError(f"Organization with id {org_id} not found")

    return OrganizationInfoResponse.model_validate(org)


async def update_organization(
    session: AsyncSession,
    org: Organization,
    update_data: OrganizationUpdate,
) -> OrganizationResponse:
    """Update organization fields with uniqueness validation for name."""
    update_payload = update_data.model_dump(exclude_unset=True)

    if "name" in update_payload:
        candidate_name = update_payload["name"]
        if candidate_name is None:
            raise ValidationError("Organization name cannot be null")

        normalized_name = candidate_name.strip()
        if not normalized_name:
            raise ValidationError("Organization name cannot be empty")
        if len(normalized_name) < 3:
            raise ValidationError("Organization name must be at least 3 characters long")

        update_payload["name"] = normalized_name

    if "name" in update_payload and org.id is not None:
        existing_statement = select(Organization).where(
            Organization.name == update_payload["name"],
            Organization.id != org.id,
        )
        existing_result = await session.exec(existing_statement)
        if existing_result.first():
            raise ConflictError("Organization with this name already exists")

    for field_name, field_value in update_payload.items():
        setattr(org, field_name, field_value)

    session.add(org)
    await session.commit()
    await session.refresh(org)

    return await to_organization_response(session=session, org=org)


async def get_president_for_org(
    session: AsyncSession,
    org_id: int,
) -> PresidentInfoResponse | None:
    """Get president details for an organization, if one is assigned."""
    statement = (
        select(OrganizationRole)
        .options(
            selectinload(OrganizationRole.student)  # pyright: ignore[reportArgumentType]
            .selectinload(Student.user)  # pyright: ignore[reportArgumentType]
        )
        .where(
            OrganizationRole.org_id == org_id,
            OrganizationRole.role == OrgRole.PRESIDENT,
            OrganizationRole.is_active == True,
        )
    )
    result = await session.exec(statement)
    role = result.first()

    if not role:
        return None

    return _to_president_response(role)


async def list_organization_members(
    session: AsyncSession,
    org_id: int,
    *,
    include_inactive: bool = False,
    skip: int = 0,
    limit: int = 50,
) -> OrganizationMembersResponse:
    """List organization members except PRESIDENT role, with pagination."""
    conditions = [
        OrganizationRole.org_id == org_id,
        OrganizationRole.role != OrgRole.PRESIDENT,
    ]
    if not include_inactive:
        conditions.append(OrganizationRole.is_active == True)

    count_statement = select(func.count()).select_from(OrganizationRole).where(*conditions)
    count_result = await session.exec(count_statement)
    total = int(count_result.one() or 0)

    members_statement = (
        select(OrganizationRole)
        .options(
            selectinload(OrganizationRole.student)  # pyright: ignore[reportArgumentType]
            .selectinload(Student.user)  # pyright: ignore[reportArgumentType]
        )
        .where(*conditions)
        .order_by(OrganizationRole.assigned_at.desc())
        .offset(skip)
        .limit(limit)
    )
    members_result = await session.exec(members_statement)
    roles = list(members_result.all())

    return OrganizationMembersResponse(
        members=[_to_member_response(role) for role in roles],
        total=total,
        skip=skip,
        limit=limit,
    )


async def get_org_detail_by_id(
    session: AsyncSession,
    org_id: int,
    *,
    include_inactive_members: bool = False,
    member_skip: int = 0,
    member_limit: int = 50,
) -> OrganizationDetailResponse:
    """Get organization details with president and member list."""
    org = await session.get(Organization, org_id)
    if not org:
        raise NotFoundError(f"Organization with id {org_id} not found")

    president = await get_president_for_org(session=session, org_id=org_id)
    members_page = await list_organization_members(
        session=session,
        org_id=org_id,
        include_inactive=include_inactive_members,
        skip=member_skip,
        limit=member_limit,
    )
    created_by_email = await _get_admin_email_by_id(session=session, admin_user_id=org.created_by)

    return OrganizationDetailResponse(
        id=org.id,
        name=org.name,
        description=org.description,
        logo_url=org.logo_url,
        is_active=org.is_active,
        created_by=created_by_email,
        president=president,
        members=members_page.members,
        total_members=members_page.total,
    )


async def add_member_to_organization(
    session: AsyncSession,
    org_id: int,
    request: OrganizationMemberCreateRequest,
    assigned_by_user_id: str,
) -> OrganizationMemberResponse:
    """Add a member instantly or reactivate a previously deactivated member role."""
    student = await _get_student_from_user_id(session=session, student_user_id=request.student_user_id)
    assert student.id is not None, "Student ID should not be None for existing student"

    existing_statement = (
        select(OrganizationRole)
        .where(
            OrganizationRole.student_id == student.id,
            OrganizationRole.org_id == org_id,
        )
        .order_by(OrganizationRole.id.desc())
    )
    existing_result = await session.exec(existing_statement)
    existing_role = existing_result.first()

    if existing_role:
        if existing_role.role == OrgRole.PRESIDENT and existing_role.is_active:
            raise ConflictError("Student is already the active president of this organization")

        if existing_role.is_active:
            raise ConflictError("Student already has an active role in this organization")

        existing_role.role = request.role
        existing_role.is_active = True
        existing_role.deactivated_at = None
        existing_role.assigned_by = assigned_by_user_id
        existing_role.assigned_at = datetime.now(timezone.utc)

        session.add(existing_role)
        await session.commit()
        await session.refresh(existing_role)

        assert existing_role.id is not None, "Role ID should not be None after update"
        refreshed_role = await _get_role_with_details(session=session, role_id=existing_role.id)
        return _to_member_response(refreshed_role)

    new_role = OrganizationRole(
        student_id=student.id,
        org_id=org_id,
        role=request.role,
        assigned_by=assigned_by_user_id,
        is_active=True,
    )
    session.add(new_role)
    await session.commit()
    await session.refresh(new_role)

    assert new_role.id is not None, "Role ID should not be None after create"
    refreshed_role = await _get_role_with_details(session=session, role_id=new_role.id)
    return _to_member_response(refreshed_role)


async def update_member_role(
    session: AsyncSession,
    org_id: int,
    target_student_id: int,
    request: OrganizationMemberUpdateRequest,
    updated_by_user_id: str,
    acting_student_id: int,
) -> OrganizationMemberResponse:
    """Update role for an active non-president member in an organization."""
    if target_student_id == acting_student_id:
        raise ValidationError("Presidents cannot modify their own membership role")

    statement = select(OrganizationRole).where(
        OrganizationRole.student_id == target_student_id,
        OrganizationRole.org_id == org_id,
        OrganizationRole.is_active == True,
        OrganizationRole.role != OrgRole.PRESIDENT,
    )
    result = await session.exec(statement)
    role = result.first()

    if not role:
        president_statement = select(OrganizationRole).where(
            OrganizationRole.student_id == target_student_id,
            OrganizationRole.org_id == org_id,
            OrganizationRole.is_active == True,
            OrganizationRole.role == OrgRole.PRESIDENT,
        )
        president_result = await session.exec(president_statement)
        if president_result.first():
            raise ValidationError("President role can only be managed by admin endpoints")

        raise NotFoundError("Active organization member not found")

    role.role = request.role
    role.assigned_by = updated_by_user_id
    role.assigned_at = datetime.now(timezone.utc)
    session.add(role)
    await session.commit()
    await session.refresh(role)

    assert role.id is not None, "Role ID should not be None after update"
    refreshed_role = await _get_role_with_details(session=session, role_id=role.id)
    return _to_member_response(refreshed_role)


async def deactivate_member(
    session: AsyncSession,
    org_id: int,
    target_student_id: int,
    removed_by_user_id: str,
    acting_student_id: int,
) -> OrganizationMemberResponse:
    """Soft-delete an active non-president member role."""
    if target_student_id == acting_student_id:
        raise ValidationError("Presidents cannot remove themselves")

    statement = select(OrganizationRole).where(
        OrganizationRole.student_id == target_student_id,
        OrganizationRole.org_id == org_id,
        OrganizationRole.is_active == True,
        OrganizationRole.role != OrgRole.PRESIDENT,
    )
    result = await session.exec(statement)
    role = result.first()

    if not role:
        president_statement = select(OrganizationRole).where(
            OrganizationRole.student_id == target_student_id,
            OrganizationRole.org_id == org_id,
            OrganizationRole.is_active == True,
            OrganizationRole.role == OrgRole.PRESIDENT,
        )
        president_result = await session.exec(president_statement)
        if president_result.first():
            raise ValidationError("President role can only be managed by admin endpoints")

        raise NotFoundError("Active organization member not found")

    role.is_active = False
    role.deactivated_at = datetime.now(timezone.utc)
    role.assigned_by = removed_by_user_id
    session.add(role)
    await session.commit()
    await session.refresh(role)

    assert role.id is not None, "Role ID should not be None after deactivation"
    refreshed_role = await _get_role_with_details(session=session, role_id=role.id)
    return _to_member_response(refreshed_role)


async def check_org_membership(
    session: AsyncSession,
    student_id: int,
    org_id: int
) -> bool:
    """
    Check if a student has any active role in the organization.
    
    This helper is used across the codebase to verify organization membership,
    such as when validating member invite links for priority registration.
    
    Args:
        session: Database session
        student_id: The ID of the student to check
        org_id: The ID of the organization to check membership in
        
    Returns:
        True if student has an active role (PRESIDENT, VICE_PRESIDENT, or MEMBER),
        False otherwise
        
    Example:
        >>> is_member = await check_org_membership(session, student_id=123, org_id=5)
        >>> if is_member:
        ...     # Grant org member privileges
    """
    statement = select(OrganizationRole).where(
        OrganizationRole.student_id == student_id,
        OrganizationRole.org_id == org_id,
        OrganizationRole.is_active == True
    )
    result = await session.exec(statement)
    return result.first() is not None
