"""Venue management for check-in geofences."""

from typing import Annotated

from fastapi import APIRouter, Depends, status
from sqlalchemy import or_
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.dependencies.activities import ActivityPermissionVerifier, get_activity_verifier
from app.api.dependencies.auth import get_current_user
from app.api.dependencies.core import get_session
from app.exceptions import NotFoundError
from app.models.enums import OrgRole, UserType
from app.models.organization_role import OrganizationRole
from app.models.student import Student
from app.models.user import User
from app.models.venue import Venue
from app.schemas.venue import VenueCreateRequest, VenueResponse, VenueUpdateRequest

router = APIRouter()


@router.get("", response_model=list[VenueResponse])
async def list_venues(
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
):
    """Campus venues plus venues owned by organizations the caller presides over."""
    if current_user.user_type == UserType.ADMIN:
        stmt = select(Venue).where(Venue.is_active == True)  # noqa: E712
    else:
        student = (await session.exec(select(Student).where(Student.user_id == current_user.id))).first()
        org_ids: list[int] = []
        if student:
            roles = await session.exec(
                select(OrganizationRole.org_id).where(
                    OrganizationRole.student_id == student.id,
                    OrganizationRole.role == OrgRole.PRESIDENT,
                    OrganizationRole.is_active == True,  # noqa: E712
                )
            )
            org_ids = list(roles.all())
        stmt = select(Venue).where(
            Venue.is_active == True,  # noqa: E712
            or_(Venue.org_id.is_(None), Venue.org_id.in_(org_ids)),
        )
    result = await session.exec(stmt)
    return result.all()


@router.post("", response_model=VenueResponse, status_code=status.HTTP_201_CREATED)
async def create_venue(
    request: VenueCreateRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    verifier: Annotated[ActivityPermissionVerifier, Depends(get_activity_verifier)],
    session: Annotated[AsyncSession, Depends(get_session)],
):
    """Create a WGS-84 venue. Presidents create org venues; admins may create campus venues."""
    await verifier.verify_venue_create_permission(request.org_id)

    venue = Venue(
        name=request.name,
        latitude=request.latitude,
        longitude=request.longitude,
        default_radius_m=request.default_radius_m,
        org_id=request.org_id,
        created_by=current_user.id,
        updated_by=current_user.id,
    )
    session.add(venue)
    await session.commit()
    await session.refresh(venue)
    return venue


@router.patch("/{venue_id}", response_model=VenueResponse)
async def update_venue(
    venue_id: int,
    request: VenueUpdateRequest,
    verifier: Annotated[ActivityPermissionVerifier, Depends(get_activity_verifier)],
    session: Annotated[AsyncSession, Depends(get_session)],
):
    """Update a venue's name, coordinates, or default radius."""
    venue = await session.get(Venue, venue_id)
    if not venue or not venue.is_active:
        raise NotFoundError(f"Venue {venue_id} not found")
    await verifier.verify_venue_modification_permission(venue)

    if request.name is not None:
        venue.name = request.name
    if request.latitude is not None:
        venue.latitude = request.latitude
    if request.longitude is not None:
        venue.longitude = request.longitude
    if request.default_radius_m is not None:
        venue.default_radius_m = request.default_radius_m

    session.add(venue)
    await session.commit()
    await session.refresh(venue)
    return venue


@router.delete("/{venue_id}", status_code=status.HTTP_200_OK)
async def deactivate_venue(
    venue_id: int,
    verifier: Annotated[ActivityPermissionVerifier, Depends(get_activity_verifier)],
    session: Annotated[AsyncSession, Depends(get_session)],
):
    """Deactivate a venue. Sessions keep the coordinates copied at setup time."""
    venue = await session.get(Venue, venue_id)
    if not venue or not venue.is_active:
        raise NotFoundError(f"Venue {venue_id} not found")
    await verifier.verify_venue_modification_permission(venue)

    venue.is_active = False
    session.add(venue)
    await session.commit()
    return {"message": "Venue deactivated"}
