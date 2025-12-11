"""
Core dependencies for database and Redis connections.
"""
from typing import Annotated, AsyncGenerator
from fastapi import Depends
import redis.asyncio as redis

from app.core.config import settings
from app.core.database import async_session_maker
from sqlalchemy.ext.asyncio import AsyncSession


async def get_session() -> AsyncGenerator[AsyncSession, None]:
    """
    Dependency to get database session.
    """
    async with async_session_maker() as session:
        yield session


async def get_redis() -> redis.Redis:
    """
    Dependency to get Redis client.
    Creates a new connection for each request.
    """
    return redis.from_url(settings.REDIS_URL, decode_responses=True)
