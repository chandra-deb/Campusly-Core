"""Organization-level endpoints.

Currently covers the simple org-wide acting-president delegation: the real
president may assign any student as acting president until revoked, and the
acting president receives the president's powers for that organization.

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


async def _active_acting_role(
    session: AsyncSession,
    org_id: int,
) -> OrganizationRole | None:
    result = await session.exec(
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
        .order_by(OrganizationRole.assigned_at.desc(), OrganizationRole.id.desc())
    )
    return result.first()


async def _acting_president_response(
    session: AsyncSession,
    org_id: int,
) -> ActingPresidentResponse:
    role = await _active_acting_role(session, org_id)
    if role is None:
        return ActingPresidentResponse(org_id=org_id, acting_president=None)

    return ActingPresidentResponse(
        org_id=org_id,
        acting_president=ActingPresidentDetails(
            student_id=role.student_id,
            university_id=role.student.student_id,
            name=role.student.user.name,
            assigned_by_user_id=role.assigned_by,
            assigned_at=role.assigned_at,
        ),
    )


@router.get(
    "/{org_id}/acting-president",
    response_model=ActingPresidentResponse,
    summary="Get the organization's acting president",
)
async def get_acting_president(
    org_id: int,
    president_data: PresidentData,
    session: Annotated[AsyncSession, Depends(get_session)],
):
    """Get the current acting president (president or acting president only)."""
    _student, _role, _org = president_data
    return await _acting_president_response(session, org_id)


@router.put(
    "/{org_id}/acting-president",
    response_model=ActingPresidentResponse,
    summary="Assign the organization's acting president",
)
async def assign_acting_president(
    org_id: int,
    request: ActingPresidentAssignRequest,
    president_data: RealPresidentData,
    session: Annotated[AsyncSession, Depends(get_session)],
):
    """Assign any student as acting president until revoked.

    Only the real president can call this. Assigning a new student replaces the
    previous acting president (one active acting president per organization).
    """
    president_student, _role, org = president_data

    target = await session.get(Student, request.student_id)
    if target is None:
        raise NotFoundError("Student not found")
    if target.id == president_student.id:
        raise ValidationError(
            "The organization's president cannot be assigned as acting president"
        )

    now = datetime.now(timezone.utc)
    previous = await session.exec(
        select(OrganizationRole).where(
            OrganizationRole.org_id == org_id,
            OrganizationRole.role == OrgRole.PRESIDENT,
            OrganizationRole.is_acting == True,  # noqa: E712
            OrganizationRole.is_active == True,  # noqa: E712
        )
    )
    for role in previous.all():
        role.is_active = False
        role.deactivated_at = now
        session.add(role)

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
    "/{org_id}/acting-president",
    response_model=ActingPresidentResponse,
    summary="Revoke the organization's acting president",
)
async def revoke_acting_president(
    org_id: int,
    president_data: RealPresidentData,
    session: Annotated[AsyncSession, Depends(get_session)],
):
    """Revoke the current acting president (real president only). Idempotent."""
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
