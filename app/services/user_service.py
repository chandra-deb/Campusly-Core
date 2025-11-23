"""
User Service - Business logic for user management.
"""
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession
from fastapi import HTTPException, status
from app.exceptions import NotFoundError
from app.models.user import User

async def get_user_by_id(user_id: str, session: AsyncSession) -> User:
    """
    Get a user by their ID.
    
    Args:
        user_id: The ID of the user to retrieve
        session: Database session
        
    Returns:
        User object if found
        
    Raises:
        HTTPException: If user is not found
    """
    result = await session.exec(select(User).where(User.id == user_id))
    user = result.first()
    
    if not user:
        raise NotFoundError(f"User with ID {user_id} not found")
    
    return user
