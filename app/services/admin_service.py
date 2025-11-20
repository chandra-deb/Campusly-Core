from fastapi import HTTPException, status
from sqlmodel.ext.asyncio.session import AsyncSession
from sqlmodel import select

from app.models.enums import UserType
from app.models.organization import Organization
from app.schemas.organization import OrganizationCreate
from app.services.user_service import get_user_by_id





async def create_organization(
    session: AsyncSession, org_data: OrganizationCreate, admin_id: str
) -> Organization:
    # Check if organization with same name exists
    statement = select(Organization).where(Organization.name == org_data.name)
    result = await session.exec(statement)
    existing_org = result.first()

    if existing_org:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Organization with this name already exists",
        )

    # Create new organization
    new_org = Organization(
        name=org_data.name,
        description=org_data.description,
        created_by=admin_id,
    )

    session.add(new_org)
    await session.commit()
    await session.refresh(new_org)

    return new_org











