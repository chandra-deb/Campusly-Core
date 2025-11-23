"""
Database connection and session management.
Uses SQLModel with async SQLAlchemy.
Supports both SQLite (development) and PostgreSQL (production).
"""
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.ext.asyncio.session import async_sessionmaker
from sqlmodel import SQLModel
from sqlmodel.ext.asyncio.session import AsyncSession
from app.core.config import settings
from typing import AsyncGenerator


# Create async engine
# SQLite-specific settings for development
connect_args = {}
if "sqlite" in settings.DATABASE_URL:
    # SQLite needs check_same_thread=False for async operations
    connect_args = {"check_same_thread": False}

engine = create_async_engine(
    settings.DATABASE_URL,
    echo=settings.DEBUG,  # Log SQL queries in debug mode
    future=True,
    connect_args=connect_args
)

# Create async session factory
async_session_maker = async_sessionmaker(
    engine,
    class_=AsyncSession,
    expire_on_commit=False
)


async def get_session() -> AsyncGenerator[AsyncSession, None]:
    """
    Dependency to get database session.
    Usage in endpoints: session: AsyncSession = Depends(get_session)
    """
    async with async_session_maker() as session:
        yield session


async def init_db() -> None:
    """
    Initialize database tables.
    Called on application startup.
    
    This imports all models to ensure SQLModel knows about them,
    then creates all tables in the database.
    """
    async with engine.begin() as conn:
        # Import all models to register them with SQLModel
        # This ensures all tables are created
        from app import models  # Imports all models via __init__.py
        
        # Create all tables
        await conn.run_sync(SQLModel.metadata.create_all)


async def close_db() -> None:
    """
    Close database connections.
    Called on application shutdown.
    """
    await engine.dispose()
