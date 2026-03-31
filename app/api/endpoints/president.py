"""President endpoints for organization member management."""

from typing import Annotated

from fastapi import APIRouter, Depends, Query, status
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.dependencies.auth import require_president_of_org
from app.api.dependencies.core import get_session
from app.models.organization import Organization
from app.models.organization_role import OrganizationRole
from app.models.student import Student
from app.schemas.organization import (
    OrganizationMemberCreateRequest,
    OrganizationMemberResponse,
    OrganizationMemberUpdateRequest,
    OrganizationMembersResponse,
)
from app.services import organization_service


router = APIRouter()


@router.get(
    "/organizations/{org_id}/members",
    response_model=OrganizationMembersResponse,
    summary="List members in my organization",
)
async def list_org_members(
    president_data: Annotated[
        tuple[Student, OrganizationRole, Organization],
        Depends(require_president_of_org),
    ],
    session: Annotated[AsyncSession, Depends(get_session)],
    skip: int = Query(0, ge=0, description="Number of rows to skip"),
    limit: int = Query(50, ge=1, le=200, description="Maximum rows to return"),
    include_inactive: bool = Query(False, description="Include soft-deleted members"),
):
    """List non-president organization members for the president's own organization."""
    _, _, org = president_data
    assert org.id is not None, "Organization must have an ID"

    return await organization_service.list_organization_members(
        session=session,
        org_id=org.id,
        include_inactive=include_inactive,
        skip=skip,
        limit=limit,
    )


@router.post(
    "/organizations/{org_id}/members",
    response_model=OrganizationMemberResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Add a member to my organization",
)
async def add_org_member(
    request: OrganizationMemberCreateRequest,
    president_data: Annotated[
        tuple[Student, OrganizationRole, Organization],
        Depends(require_president_of_org),
    ],
    session: Annotated[AsyncSession, Depends(get_session)],
):
    """Add a member instantly to the president's own organization."""
    student, _, org = president_data
    assert org.id is not None, "Organization must have an ID"

    return await organization_service.add_member_to_organization(
        session=session,
        org_id=org.id,
        request=request,
        assigned_by_user_id=student.user_id,
    )


# @router.patch(
#     "/organizations/{org_id}/members/{student_id}",
#     response_model=OrganizationMemberResponse,
#     summary="Update a member role in my organization",
# )
# async def update_org_member(
#     org_id: int,
#     student_id: int,
#     request: OrganizationMemberUpdateRequest,
#     president_data: Annotated[
#         tuple[Student, OrganizationRole, Organization],
#         Depends(require_president_of_org),
#     ],
#     session: Annotated[AsyncSession, Depends(get_session)],
# ):
#     """Update role for a member in the president's organization."""
#     student, _, org = president_data
#     assert org.id is not None, "Organization must have an ID"
#     assert student.id is not None, "Student must have an ID"
#     assert org_id == org.id, "Path org_id and dependency org_id should match"

#     return await organization_service.update_member_role(
#         session=session,
#         org_id=org.id,
#         target_student_id=student_id,
#         request=request,
#         updated_by_user_id=student.user_id,
#         acting_student_id=student.id,
#     )


@router.delete(
    "/organizations/{org_id}/members/{student_id}",
    response_model=OrganizationMemberResponse,
    summary="Soft-delete a member in my organization",
)
async def deactivate_org_member(
    org_id: int,
    student_id: int,
    president_data: Annotated[
        tuple[Student, OrganizationRole, Organization],
        Depends(require_president_of_org),
    ],
    session: Annotated[AsyncSession, Depends(get_session)],
):
    """Soft-delete a member role in the president's organization."""
    student, _, org = president_data
    assert org.id is not None, "Organization must have an ID"
    assert student.id is not None, "Student must have an ID"
    assert org_id == org.id, "Path org_id and dependency org_id should match"

    return await organization_service.deactivate_member(
        session=session,
        org_id=org.id,
        target_student_id=student_id,
        removed_by_user_id=student.user_id,
        acting_student_id=student.id,
    )
