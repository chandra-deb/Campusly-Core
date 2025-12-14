from typing import Annotated
from fastapi import APIRouter, Depends, status
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.dependencies.core import get_session
from app.api.dependencies.auth import require_admin, get_org_for_admin
from app.models.user import User
from app.models.organization import Organization
from app.schemas.organization import (
    OrganizationCreate, 
    OrganizationResponse, 
    AssignPresidentRequest, 
    OrganizationRoleResponse,
    PresidentInfoResponse
)
from app.services import admin_service

router = APIRouter()

@router.post(
    "/organizations", 
    response_model=OrganizationResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a new organization"
)
async def create_new_org(
    org_data: OrganizationCreate, 
    session: Annotated[AsyncSession, Depends(get_session)],
    current_user: Annotated[User, Depends(require_admin)]
):
    """
    Create a new organization.
    Only admins can perform this action.
    """
    return await admin_service.create_organization(
        session=session, 
        org_data=org_data, 
        admin_id=current_user.id
    )

@router.post(
    "/organizations/{org_id}/president", 
    response_model=OrganizationRoleResponse,
    summary="Assign a president to an organization"
)

async def assign_org_president(
    org: Annotated[Organization, Depends(get_org_for_admin)],
    assignment_data: AssignPresidentRequest,
    session: Annotated[AsyncSession, Depends(get_session)],
):
    """
    Assign a student as the president of an organization.
    Only admins can perform this action.
    """
    return await admin_service.assign_president(
        session=session,
        org=org,
        student_user_id=assignment_data.student_user_id
    )

@router.get(
    "/organizations",
    response_model=list[OrganizationResponse],
    summary="Get all organizations"
)
async def get_organizations(
    session: Annotated[AsyncSession, Depends(get_session)],
    admin: Annotated[User, Depends(require_admin)]
):
    """
    Get a list of all organizations.
    Only admins can perform this action.
    """
    return await admin_service.get_all_organizations(session=session, admin_id=admin.id)


@router.get(
    "/organizations/{org_id}/president",
    response_model=PresidentInfoResponse,
    summary="Get president information for an organization"
)
async def get_org_president(
    org: Annotated[Organization, Depends(get_org_for_admin)],
    session: Annotated[AsyncSession, Depends(get_session)],
):
    """
    Get detailed president information for an organization.
    
    Returns the president's role details, student profile, and user information.
    Only admins who created the organization can access this endpoint.
    """
    assert org.id is not None, "Organization must have an ID"

    return await admin_service.get_president_with_details(
        session=session, org_id=org.id
    )
