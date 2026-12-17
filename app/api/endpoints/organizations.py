"""Organization-level endpoints.

Currently covers org-wide acting-president delegation: the real president may
assign any student as acting president until revoked, and each acting president
receives the president's powers for that organization. Multiple acting
presidents may be active for the same organization at once.

Delegation is stored as an active ``OrganizationRole`` with
``role=PRESIDENT`` and ``is_acting=True``, so existing president authorization
checks apply to acting presidents automatically.
"""
from datetime import datetime, timezone
from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.orm import selectinload
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.dependencies.auth import (
    require_president_of_org,
    require_real_president_of_org,
)
from app.api.dependencies.core import get_session
from app.exceptions import NotFoundError, ValidationError
from app.models.enums import OrgRole
from app.models.organization import Organization
from app.models.organization_role import OrganizationRole
from app.models.student import Student
from app.schemas.organization import (
    ActingPresidentAssignRequest,
    ActingPresidentDetails,
    ActingPresidentResponse,
)

router = APIRouter(prefix="/organizations", tags=["Organizations"])

RealPresidentData = Annotated[
    tuple[Student, OrganizationRole, Organization],
    Depends(require_real_president_of_org),
]
PresidentData = Annotated[
    tuple[Student, OrganizationRole, Organization],
    Depends(require_president_of_org),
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


@router.get(
    "/{org_id}/acting-president",
    response_model=ActingPresidentResponse,
    summary="List the organization's acting presidents",
)
async def get_acting_presidents(
    org_id: int,
    president_data: PresidentData,
    session: Annotated[AsyncSession, Depends(get_session)],
):
    """List active acting presidents (president or acting president only)."""
    _student, _role, _org = president_data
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

    Only the real president can call this. Assigning a student adds them
    alongside any existing acting presidents; assigning an already active
    acting president is idempotent.
    """
    president_student, _role, org = president_data

    target = await session.get(Student, request.student_id)
    if target is None:
        raise NotFoundError("Student not found")
    if target.id == president_student.id:
        raise ValidationError(
            "The organization's president cannot be assigned as acting president"
        )

    existing = await session.exec(
        select(OrganizationRole).where(
            OrganizationRole.org_id == org_id,
            OrganizationRole.student_id == target.id,
            OrganizationRole.role == OrgRole.PRESIDENT,
            OrganizationRole.is_acting == True,  # noqa: E712
            OrganizationRole.is_active == True,  # noqa: E712
        )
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
    await session.commit()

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

    now = datetime.now(timezone.utc)
    current = await session.exec(
        select(OrganizationRole).where(
            OrganizationRole.org_id == org_id,
            OrganizationRole.student_id == student_id,
            OrganizationRole.role == OrgRole.PRESIDENT,
            OrganizationRole.is_acting == True,  # noqa: E712
            OrganizationRole.is_active == True,  # noqa: E712
        )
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
        select(OrganizationRole).where(
            OrganizationRole.org_id == org_id,
            OrganizationRole.role == OrgRole.PRESIDENT,
            OrganizationRole.is_acting == True,  # noqa: E712
            OrganizationRole.is_active == True,  # noqa: E712
        )
    )
    for role in current.all():
        role.is_active = False
        role.deactivated_at = now
        session.add(role)

    await session.commit()

    return await _acting_president_response(session, org_id)
