"""
Organization Service - Business logic for organization-related operations.
Contains helper functions for organization membership checks and queries.
"""
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models.organization_role import OrganizationRole


async def check_org_membership(
    session: AsyncSession,
    student_id: int,
    org_id: int
) -> bool:
    """
    Check if a student has any active role in the organization.
    
    This helper is used across the codebase to verify organization membership,
    such as when validating member invite links for priority registration.
    
    Args:
        session: Database session
        student_id: The ID of the student to check
        org_id: The ID of the organization to check membership in
        
    Returns:
        True if student has an active role (PRESIDENT, VICE_PRESIDENT, or MEMBER),
        False otherwise
        
    Example:
        >>> is_member = await check_org_membership(session, student_id=123, org_id=5)
        >>> if is_member:
        ...     # Grant org member privileges
    """
    statement = select(OrganizationRole).where(
        OrganizationRole.student_id == student_id,
        OrganizationRole.org_id == org_id,
        OrganizationRole.is_active == True
    )
    result = await session.exec(statement)
    return result.first() is not None
