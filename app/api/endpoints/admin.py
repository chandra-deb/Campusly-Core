from typing import Annotated
from fastapi import APIRouter, Depends, Query, status
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.dependencies.core import get_session
from app.api.dependencies.auth import require_admin, get_org_for_admin, get_current_user
from app.models.user import User
from app.models.organization import Organization
from app.schemas.organization import (
    AdminStatsOverviewResponse,
    OrganizationCreate, 
    OrganizationResponse, 
    OrganizationUpdate,
    OrganizationDetailResponse,
    AssignPresidentRequest, 
    OrganizationRoleResponse,
    PresidentInfoResponse
)
from app.schemas.volunteer import StudentSearchResponse
from app.services import admin_service, organization_service
from app.services.volunteer_service import VolunteerService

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
    new_org = await admin_service.create_organization(
        session=session, 
        org_data=org_data, 
        admin_id=current_user.id
    )
    return await organization_service.to_organization_response(session=session, org=new_org)


@router.get(
    "/students/search",
    response_model=StudentSearchResponse,
    summary="Search students for admin flows (deprecated)",
    deprecated=True,
)
async def admin_search_students(
    q: Annotated[str, Query(min_length=2, description="Search query (name or student ID)")],
    session: Annotated[AsyncSession, Depends(get_session)],
    _: Annotated[User, Depends(get_current_user)],
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
):
    """
    Search students by name or university student ID.

    Deprecated shadow route for `/api/students/search` with the same auth behavior.
    """
    return await VolunteerService.search_students(
        session=session,
        query=q,
        limit=limit,
    )

@router.post(
    "/organizations/{org_id}/president", 
    response_model=OrganizationRoleResponse,
    summary="Assign/Update a president to an organization"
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
        student_id=assignment_data.student_id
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
    organizations = await admin_service.get_all_organizations(session=session, admin_id=admin.id)
    return await organization_service.to_organization_responses(
        session=session,
        organizations=organizations,
    )


@router.get(
    "/stats/overview",
    response_model=AdminStatsOverviewResponse,
    summary="Get admin dashboard overview stats",
)
async def get_admin_stats_overview(
    session: Annotated[AsyncSession, Depends(get_session)],
    admin: Annotated[User, Depends(require_admin)],
):
    """Return KPI counters used by the admin dashboard homepage."""

    return await admin_service.get_admin_stats_overview(
        session=session,
        admin_id=admin.id,
    )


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


@router.get(
    "/organizations/{org_id}",
    response_model=OrganizationDetailResponse,
    summary="Get organization details with members and president"
)
async def get_organization_details(
    org: Annotated[Organization, Depends(get_org_for_admin)],
    session: Annotated[AsyncSession, Depends(get_session)],
    member_skip: int = Query(0, ge=0, description="Number of member rows to skip"),
    member_limit: int = Query(50, ge=1, le=200, description="Maximum number of members to return"),
    include_inactive_members: bool = Query(False, description="Include inactive (soft-deleted) members"),
):
    """
    Get organization details, including president and members.

    Only admins who created the organization can access this endpoint.
    """
    assert org.id is not None, "Organization must have an ID"

    return await organization_service.get_org_detail_by_id(
        session=session,
        org_id=org.id,
        include_inactive_members=include_inactive_members,
        member_skip=member_skip,
        member_limit=member_limit,
    )


@router.patch(
    "/organizations/{org_id}",
    response_model=OrganizationResponse,
    summary="Update an organization"
)
async def update_organization(
    update_data: OrganizationUpdate,
    org: Annotated[Organization, Depends(get_org_for_admin)],
    session: Annotated[AsyncSession, Depends(get_session)],
):
    """
    Update organization details (name, description, logo_url, is_active).

    Only admins who created the organization can access this endpoint.
    """
    return await organization_service.update_organization(
        session=session,
        org=org,
        update_data=update_data,
    )
