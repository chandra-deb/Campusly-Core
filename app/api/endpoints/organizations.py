"""Organization-level endpoints: power catalog, org members/power grants/audit, and acting presidents.

Authorization:
    - `GET /api/organizations/power-catalog`: any active authenticated user.
    - `GET /members`, `GET /power-audit`, `GET /acting-president`: `require_org_team_viewer`
      (real `PRESIDENT`, `Acting President`, or org-owning `ADMIN`).
    - `POST /members`, `PATCH /members/{student_id}`, `PUT /members/{student_id}/powers`,
      `DELETE /members/{student_id}`: `require_org_team_manager` (real `PRESIDENT` or
      org-owning `ADMIN` only).
    - `PUT/DELETE /acting-president*`: `require_real_president_of_org` (real `PRESIDENT` only).
"""
from datetime import datetime, timezone
from typing import Annotated, Optional

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import noload, selectinload
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.dependencies.auth import (
    get_current_user,
    require_org_team_manager,
    require_org_team_viewer,
    require_real_president_of_org,
)
from app.api.dependencies.core import get_session
from app.exceptions import NotFoundError, ValidationError
from app.models.enums import OrgRole
from app.models.organization import Organization
from app.models.organization_role import OrganizationRole
from app.models.student import Student
from app.models.user import User
from app.schemas.organization import (
    ActingPresidentAssignRequest,
    ActingPresidentDetails,
    ActingPresidentResponse,
    OrgMemberAddRequest,
    OrgMemberDetailResponse,
    OrgMemberListResponse,
    OrgMemberPowersReplaceRequest,
    OrgMemberUpdateRequest,
    OrgPowerAuditResponse,
    PowerCatalogResponse,
)
from app.services import org_member_service

router = APIRouter(prefix="/organizations", tags=["Organizations"])

RealPresidentData = Annotated[
    tuple[Student, OrganizationRole, Organization],
    Depends(require_real_president_of_org),
]
TeamViewerData = Annotated[
    tuple[User, Organization],
    Depends(require_org_team_viewer),
]
TeamManagerData = Annotated[
    tuple[User, Organization],
    Depends(require_org_team_manager),
]


def _active_acting_roles_statement(org_id: int):
    return (
        select(OrganizationRole)
        .options(
            selectinload(OrganizationRole.student)  # pyright: ignore[reportArgumentType]
            .selectinload(Student.user)  # pyright: ignore[reportArgumentType]
        )
        .where(
            OrganizationRole.org_id == org_id,
            OrganizationRole.role == OrgRole.PRESIDENT,
            OrganizationRole.is_acting == True,  # noqa: E712
            OrganizationRole.is_active == True,  # noqa: E712
        )
        .order_by(
            OrganizationRole.assigned_at.asc(),
            OrganizationRole.id.asc(),
        )
    )


async def _active_acting_roles(
    session: AsyncSession,
    org_id: int,
) -> list[OrganizationRole]:
    result = await session.exec(_active_acting_roles_statement(org_id))
    return list(result.all())


async def _acting_president_response(
    session: AsyncSession,
    org_id: int,
) -> ActingPresidentResponse:
    roles = await _active_acting_roles(session, org_id)
    return ActingPresidentResponse(
        org_id=org_id,
        acting_presidents=[
            ActingPresidentDetails(
                student_id=role.student_id,
                university_id=role.student.student_id,
                name=role.student.user.name,
                assigned_by_user_id=role.assigned_by,
                assigned_at=role.assigned_at,
            )
            for role in roles
        ],
    )


# -----------------------------------------------------------------------------
# Power Catalog (registered before /{org_id}/... routes)
# -----------------------------------------------------------------------------


@router.get(
    "/power-catalog",
    response_model=PowerCatalogResponse,
    summary="Get the live operational power catalog and UX presets",
)
async def get_power_catalog(
    _current_user: Annotated[User, Depends(get_current_user)],
) -> PowerCatalogResponse:
    """Return all live V3 operational powers, implication metadata, and presets."""
    return org_member_service.get_power_catalog()


# -----------------------------------------------------------------------------
# Organization Members, Power Grants & Audit
# -----------------------------------------------------------------------------


@router.get(
    "/{org_id}/members",
    response_model=OrgMemberListResponse,
    summary="List organization president, acting presidents, and members with powers",
)
async def list_organization_members(
    org_id: int,
    viewer_data: TeamViewerData,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> OrgMemberListResponse:
    caller, _org = viewer_data
    return await org_member_service.list_org_members(session, org_id, caller)


@router.post(
    "/{org_id}/members",
    response_model=OrgMemberDetailResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Add an organization member with optional cosmetic title and initial powers",
)
async def add_organization_member(
    org_id: int,
    request: OrgMemberAddRequest,
    manager_data: TeamManagerData,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> OrgMemberDetailResponse:
    caller, _org = manager_data
    return await org_member_service.add_org_member(session, org_id, caller, request)


@router.patch(
    "/{org_id}/members/{student_id}",
    response_model=OrgMemberDetailResponse,
    summary="Update an organization member's cosmetic display title",
)
async def update_organization_member(
    org_id: int,
    student_id: int,
    request: OrgMemberUpdateRequest,
    manager_data: TeamManagerData,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> OrgMemberDetailResponse:
    _caller, _org = manager_data
    return await org_member_service.update_org_member(
        session, org_id, student_id, request
    )


@router.put(
    "/{org_id}/members/{student_id}/powers",
    response_model=OrgMemberDetailResponse,
    summary="Atomically replace an organization member's direct operational powers",
)
async def replace_organization_member_powers(
    org_id: int,
    student_id: int,
    request: OrgMemberPowersReplaceRequest,
    manager_data: TeamManagerData,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> OrgMemberDetailResponse:
    caller, _org = manager_data
    return await org_member_service.replace_org_member_powers(
        session, org_id, student_id, caller, request
    )


@router.delete(
    "/{org_id}/members/{student_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Remove an organization member and revoke all active power grants",
)
async def remove_organization_member(
    org_id: int,
    student_id: int,
    manager_data: TeamManagerData,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> Response:
    caller, _org = manager_data
    await org_member_service.remove_org_member(session, org_id, student_id, caller)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/{org_id}/power-audit",
    response_model=OrgPowerAuditResponse,
    summary="List organization power grant and revocation audit history",
)
async def get_organization_power_audit(
    org_id: int,
    viewer_data: TeamViewerData,
    session: Annotated[AsyncSession, Depends(get_session)],
    student_id: Annotated[Optional[int], Query(ge=1)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
) -> OrgPowerAuditResponse:
    _caller, _org = viewer_data
    return await org_member_service.list_org_power_audit(
        session, org_id, student_id=student_id, limit=limit
    )


# -----------------------------------------------------------------------------
# Acting Presidents
# -----------------------------------------------------------------------------


@router.get(
    "/{org_id}/acting-president",
    response_model=ActingPresidentResponse,
    summary="List the organization's acting presidents",
)
async def get_acting_presidents(
    org_id: int,
    viewer_data: TeamViewerData,
    session: Annotated[AsyncSession, Depends(get_session)],
):
    """List active acting presidents (real president, acting president, or org-owning admin)."""
    _caller, _org = viewer_data
    return await _acting_president_response(session, org_id)


@router.put(
    "/{org_id}/acting-president",
    response_model=ActingPresidentResponse,
    summary="Add an acting president for the organization",
)
async def assign_acting_president(
    org_id: int,
    request: ActingPresidentAssignRequest,
    president_data: RealPresidentData,
    session: Annotated[AsyncSession, Depends(get_session)],
):
    """Assign any student as acting president until revoked.

    Only the real president can call this. Serialized per `(org_id, student_id)` via
    transaction advisory lock + `FOR UPDATE` so concurrent double-assigns return idempotent 200
    and races with `DELETE /members` stay consistent.
    """
    president_student, _role, _org = president_data

    target = await session.get(Student, request.student_id)
    if target is None:
        raise NotFoundError("Student not found")
    if target.id == president_student.id:
        raise ValidationError(
            "The organization's president cannot be assigned as acting president"
        )
    assert target.id is not None

    await org_member_service.acquire_org_member_lock(session, org_id, target.id)

    existing = await session.exec(
        select(OrganizationRole)
        .options(noload(OrganizationRole.assigned_by_user))  # pyright: ignore[reportArgumentType]
        .where(
            OrganizationRole.org_id == org_id,
            OrganizationRole.student_id == target.id,
            OrganizationRole.role == OrgRole.PRESIDENT,
            OrganizationRole.is_acting == True,  # noqa: E712
            OrganizationRole.is_active == True,  # noqa: E712
        )
        .with_for_update(of=OrganizationRole)
    )
    if existing.first() is not None:
        return await _acting_president_response(session, org_id)

    now = datetime.now(timezone.utc)
    acting_role = OrganizationRole(
        student_id=target.id,
        org_id=org_id,
        role=OrgRole.PRESIDENT,
        is_acting=True,
        is_active=True,
        assigned_by=president_student.user_id,
        assigned_at=now,
    )
    session.add(acting_role)
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
        existing_after = await session.exec(
            select(OrganizationRole).where(
                OrganizationRole.org_id == org_id,
                OrganizationRole.student_id == target.id,
                OrganizationRole.role == OrgRole.PRESIDENT,
                OrganizationRole.is_acting == True,  # noqa: E712
                OrganizationRole.is_active == True,  # noqa: E712
            )
        )
        if existing_after.first() is None:
            raise

    return await _acting_president_response(session, org_id)


@router.delete(
    "/{org_id}/acting-president/{student_id}",
    response_model=ActingPresidentResponse,
    summary="Revoke one acting president",
)
async def revoke_acting_president_for_student(
    org_id: int,
    student_id: int,
    president_data: RealPresidentData,
    session: Annotated[AsyncSession, Depends(get_session)],
):
    """Revoke one student's active acting-president role (real president only).

    Idempotent: returns the updated list even if the student is not currently
    an active acting president.
    """
    _student, _role, _org = president_data

    await org_member_service.acquire_org_member_lock(session, org_id, student_id)

    now = datetime.now(timezone.utc)
    current = await session.exec(
        select(OrganizationRole)
        .options(noload(OrganizationRole.assigned_by_user))  # pyright: ignore[reportArgumentType]
        .where(
            OrganizationRole.org_id == org_id,
            OrganizationRole.student_id == student_id,
            OrganizationRole.role == OrgRole.PRESIDENT,
            OrganizationRole.is_acting == True,  # noqa: E712
            OrganizationRole.is_active == True,  # noqa: E712
        )
        .with_for_update(of=OrganizationRole)
    )
    for role in current.all():
        role.is_active = False
        role.deactivated_at = now
        session.add(role)

    await session.commit()

    return await _acting_president_response(session, org_id)


@router.delete(
    "/{org_id}/acting-president",
    response_model=ActingPresidentResponse,
    summary="Revoke all acting presidents",
)
async def revoke_all_acting_presidents(
    org_id: int,
    president_data: RealPresidentData,
    session: Annotated[AsyncSession, Depends(get_session)],
):
    """Revoke all active acting presidents (real president only). Idempotent."""
    _student, _role, _org = president_data

    now = datetime.now(timezone.utc)
    current = await session.exec(
        select(OrganizationRole)
        .options(noload(OrganizationRole.assigned_by_user))  # pyright: ignore[reportArgumentType]
        .where(
            OrganizationRole.org_id == org_id,
            OrganizationRole.role == OrgRole.PRESIDENT,
            OrganizationRole.is_acting == True,  # noqa: E712
            OrganizationRole.is_active == True,  # noqa: E712
        )
        .with_for_update(of=OrganizationRole)
    )
    for role in current.all():
        role.is_active = False
        role.deactivated_at = now
        session.add(role)

    await session.commit()

    return await _acting_president_response(session, org_id)
