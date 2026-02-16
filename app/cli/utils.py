"""
Utilities for CLI operations.
Provides database session management and system admin user handling.
"""
import uuid
from typing import AsyncGenerator
from sqlmodel.ext.asyncio.session import AsyncSession
from sqlmodel import select

from app.core.database import async_session_maker
from app.core.security import hash_password
from app.models.user import User
from app.models.enums import UserType


# System admin for CLI operations
SYSTEM_ADMIN_EMAIL = "system@cli.internal"
SYSTEM_ADMIN_NAME = "CLI System Admin"
SYSTEM_ADMIN_PASSWORD = "cli-system-admin-internal-use-only"  # Not used for login


async def get_cli_session() -> AsyncGenerator[AsyncSession, None]:
    """
    Get async database session for CLI operations.
    Same pattern as FastAPI dependency, but for CLI use.
    """
    async with async_session_maker() as session:
        yield session


async def get_or_create_system_admin(session: AsyncSession) -> str:
    """
    Get or create the system admin user for CLI operations.
    
    This user is used for audit trails (created_by, assigned_by fields)
    when operations are performed via CLI instead of API.
    
    Returns:
        str: The user ID of the system admin
    """
    # Try to find existing system admin
    statement = select(User).where(User.email == SYSTEM_ADMIN_EMAIL)
    result = await session.exec(statement)
    user = result.first()
    
    if user:
        return user.id
    
    # Create system admin if not exists
    user = User(
        id=str(uuid.uuid4()),  # Generate UUID for primary key
        email=SYSTEM_ADMIN_EMAIL,
        password_hash=hash_password(SYSTEM_ADMIN_PASSWORD),
        name=SYSTEM_ADMIN_NAME,
        user_type=UserType.ADMIN,
        is_active=True,
    )
    
    session.add(user)
    await session.commit()
    await session.refresh(user)
    
    return user.id
