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

# 🚀 PERFORMANCE: Explicit connection pool configuration for high concurrency
engine = create_async_engine(
    settings.DATABASE_URL,
    # echo=settings.DEBUG,  # Log SQL queries in debug mode
    future=True,
    connect_args=connect_args,
    
    # Connection pool settings
    pool_size=20,           # 20 persistent connections per worker
    max_overflow=30,        # Up to 30 extra connections during traffic spikes
    pool_timeout=30,        # Wait 30 seconds for a connection before timing out
    pool_recycle=3600,      # Recycle connections after 1 hour (prevents stale connections)
    pool_pre_ping=True,     # Health check before using connection (prevents "connection lost" errors)
    
    # Total capacity per worker: 50 connections (20 + 30)
    # With 4 workers: 200 connections total (fits within PostgreSQL 100-200 connection limit)
)

# Create async session factory
async_session_maker = async_sessionmaker(
    engine,
    class_=AsyncSession,
    expire_on_commit=False
)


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
