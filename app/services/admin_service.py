from fastapi import HTTPException, status
from sqlmodel.ext.asyncio.session import AsyncSession
from sqlmodel import select

from app.models import organization
from app.models.enums import UserType, OrgRole
from app.models.organization import Organization
from app.models.organization_role import OrganizationRole
from app.models.student import Student
from app.schemas.organization import OrganizationCreate
from app.services.user_service import get_user_by_id

async def check_admin_ownership(
    session: AsyncSession, org_id: int, admin_id: str
) -> Organization:
    org: Organization | None = await session.get(Organization, org_id)
    if org is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Organization not found",
        )
    if org.created_by != admin_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have permission to manage this organization.",
        )
    return org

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


async def assign_president(
    session: AsyncSession, org_id: int, student_user_id: str, admin_id: str
) -> OrganizationRole:

    # 3. Verify Organization exists and admin ownership
    org = await check_admin_ownership(session, org_id, admin_id)

    if not org.is_active:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Organization is inactive",
        )
    
    # 1. Get the User and verify they are a student
    user = await get_user_by_id(user_id=student_user_id, session=session)
    if user.user_type != UserType.STUDENT:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="User is not a student",
        )

    # 2. Get the Student profile
    statement = select(Student).where(Student.user_id == user.id)
    result = await session.exec(statement)
    student = result.first()

    if not student:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Student profile not found",
        )

    # Ensure the student record has an id assigned by the database so static type checkers
    # and downstream code can safely treat it as int.
    if student.id is None:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Student record is missing id",
        )



    # 4. Check if student already has a role in this org
    statement = select(OrganizationRole).where(
        OrganizationRole.student_id == student.id,
        OrganizationRole.org_id == org_id,
    )
    result = await session.exec(statement)
    existing_role = result.first()

    if existing_role:
        # Update existing role to PRESIDENT
        existing_role.role = OrgRole.PRESIDENT
        existing_role.assigned_by = admin_id
        existing_role.is_active = True
        session.add(existing_role)
        await session.commit()
        await session.refresh(existing_role)
        return existing_role

    # 5. Create new role
    new_role = OrganizationRole(
        student_id=student.id,
        org_id=org_id,
        role=OrgRole.PRESIDENT,
        assigned_by=admin_id,
    )

    session.add(new_role)
    await session.commit()
    await session.refresh(new_role)

    return new_role


async def get_all_organizations(session: AsyncSession, admin_id: str) -> list[Organization]:
    statement = select(Organization).where(Organization.created_by == admin_id)
    result = await session.exec(statement)
    return list(result.all())

