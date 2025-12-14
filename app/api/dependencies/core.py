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
    Returns the global Redis connection pool (shared across all requests).
    
    The pool is initialized in app/main.py with max_connections=50.
    This avoids creating new connections per request (which would add ~5ms overhead).
    
    Performance impact: Reusing pooled connections vs creating new ones:
    - With pool: ~0.1ms overhead per request
    - Without pool: ~5-7ms overhead per request (TCP handshake + auth)
    - At 200 req/s: Saves ~1000ms of pure connection overhead
    """
    from app.main import r  # Avoid circular import
    return r