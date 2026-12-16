from sqlmodel.ext.asyncio.session import AsyncSession
from sqlmodel import select

from app.models import organization
from app.models.enums import UserType, OrgRole
from app.models.organization import Organization
from app.models.organization_role import OrganizationRole
from app.models.student import Student
from app.schemas.organization import OrganizationCreate, PresidentInfoResponse
from app.services.user_service import get_user_by_id
from app.exceptions import ConflictError, ValidationError, NotFoundError

async def create_organization(
    session: AsyncSession, org_data: OrganizationCreate, admin_id: str
) -> Organization:
    # Check if organization with same name exists
    statement = select(Organization).where(Organization.name == org_data.name)
    result = await session.exec(statement)
    existing_org = result.first()

    if existing_org:
        raise ConflictError("Organization with this name already exists")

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
    session: AsyncSession, org: Organization, student_user_id: str
) -> OrganizationRole:

    # 1. Verify Organization is active
    if not org.is_active:
        raise ValidationError("Organization is inactive")
    
    # 2. Get the User and verify they are a student
    user = await get_user_by_id(user_id=student_user_id, session=session)
    if user.user_type != UserType.STUDENT:
        raise ValidationError("User is not a student")

    # 3. Get the Student profile
    statement = select(Student).where(Student.user_id == user.id)
    result = await session.exec(statement)
    student = result.first()

    if not student:
        raise NotFoundError("Student profile not found")

    # Ensure the student record has an id assigned by the database
    if student.id is None:
        raise RuntimeError("Student record is missing id")

    # 4. Check if student already has a role in this org
    statement = select(OrganizationRole).where(
        OrganizationRole.student_id == student.id,
        OrganizationRole.org_id == org.id,
    )
    result = await session.exec(statement)
    existing_role = result.first()

    # The admin who owns the org is assigning the role
    admin_id = org.created_by

    if existing_role:
        # Update existing role to PRESIDENT
        existing_role.role = OrgRole.PRESIDENT
        existing_role.assigned_by = admin_id
        existing_role.is_active = True
        existing_role.is_acting = False
        existing_role.deactivated_at = None
        session.add(existing_role)
        await session.commit()
        await session.refresh(existing_role)
        return existing_role
    # Ensure the organization record has an id assigned by the database
    # Even though it never gonna happens...but who knows 
    # As of now I am just adding this check for safety
    if org.id is None:
        raise RuntimeError("Organization record is missing id")

    # 5. Create new role
    new_role = OrganizationRole(
        student_id=student.id,
        org_id=org.id,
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

async def get_organization_president(
    session: AsyncSession, org_id: int
) -> OrganizationRole | None:
    """
    Get the president role for an organization (without eager loading).
    
    Args:
        session: Database session
        org_id: Organization ID
    
    Returns:
        OrganizationRole if president exists, None otherwise
    """
    statement = select(OrganizationRole).where(
        OrganizationRole.org_id == org_id,
        OrganizationRole.role == OrgRole.PRESIDENT,
        OrganizationRole.is_active == True,
        OrganizationRole.is_acting == False,
    )
    result = await session.exec(statement)
    return result.first()


async def get_president_with_details(
    session: AsyncSession, org_id: int
) -> PresidentInfoResponse:
    """
    Get detailed president information including student and user data.
    
    Uses eager loading to fetch the student → user relationship in a single query.
    
    Args:
        session: Database session
        org_id: Organization ID
    
    Returns:
        PresidentInfoResponse with president details
    
    Raises:
        NotFoundError: If no president is assigned to this organization
    """
    from sqlalchemy.orm import selectinload
    
    statement = (
        select(OrganizationRole)
        .options(
            selectinload(OrganizationRole.student) # pyright: ignore[reportArgumentType]
            .selectinload(Student.user) # pyright: ignore[reportArgumentType]
        )
        .where(
            OrganizationRole.org_id == org_id,
            OrganizationRole.role == OrgRole.PRESIDENT,
            OrganizationRole.is_active == True,
            OrganizationRole.is_acting == False,
        )
    )
    result = await session.exec(statement)
    role = result.first()
    
    if not role:
        raise NotFoundError("No president assigned to this organization")
    
    # role.id is guaranteed to exist since we queried from DB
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

