"""Quick script to reset the database schema from models."""
import asyncio
from app.core.database import engine
from app.models import *  # Import all models
from sqlmodel import SQLModel

async def reset_database():
    """Drop all tables and recreate from models."""
    async with engine.begin() as conn:
        # Drop all tables
        await conn.run_sync(SQLModel.metadata.drop_all)
        # Create all tables
        await conn.run_sync(SQLModel.metadata.create_all)
    print("✅ Database schema created successfully!")

if __name__ == "__main__":
    asyncio.run(reset_database())
